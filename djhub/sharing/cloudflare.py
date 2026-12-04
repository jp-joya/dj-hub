"""API REST de Cloudflare para Sharing. Todo lo que depende de Cloudflare vive aquí (URL base, enlace
prellenado del token, nombres de permisos), para que un cambio de Cloudflare se arregle en un solo lugar.

Flujo del asistente: `Cloudflare(token).verify()` -> `accounts()` -> `create_bucket()` ->
`create_bucket_token()` -> `s3_creds()` -> `R2Storage(endpoint(cuenta), *creds, bucket)`.
"""
from __future__ import annotations

import json
import time
from urllib.parse import quote
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

API = "https://api.cloudflare.com/client/v4"
R2_ACTIVAR_URL = "https://dash.cloudflare.com/?to=/:account/r2/overview"
TOKENS_URL = "https://dash.cloudflare.com/profile/api-tokens"

# Enlace prellenado de «Crear token». VERIFICAR con la cuenta real: las claves de permiso no están documentadas;
# estas son la mejor suposición (account_settings read, workers_r2 edit, api_tokens edit).
TOKEN_PERMISSION_KEYS = [
    {"key": "account_settings", "type": "read"},
    {"key": "workers_r2", "type": "edit"},
    {"key": "api_tokens", "type": "edit"},
]
# Si el enlace no sirve, el asistente muestra esta lista para marcar a mano.
PERMISOS_LEGIBLES = [
    "Cuenta · Account Settings · Lectura (Read)",
    "Cuenta · Workers R2 Storage · Edición (Edit)",
    "Usuario · API Tokens · Edición (Edit)",
]
NOMBRE_TOKEN_DEFECTO = "DJ hub"

# Nombres de los grupos de permisos que se resuelven a su id en tiempo de ejecución.
PERMISO_LEER = "Workers R2 Storage Bucket Item Read"
PERMISO_ESCRIBIR = "Workers R2 Storage Bucket Item Write"


def token_url(nombre: str = NOMBRE_TOKEN_DEFECTO) -> str:
    claves = quote(json.dumps(TOKEN_PERMISSION_KEYS, separators=(",", ":")), safe="")
    return f"{TOKENS_URL}?permissionGroupKeys={claves}&accountId=*&zoneId=all&name={quote(nombre)}"


def endpoint(cuenta: str) -> str:
    return f"https://{cuenta}.r2.cloudflarestorage.com"


def s3_creds(token_id: str, token_value: str) -> tuple[str, str]:
    """Credenciales S3 de R2: Access Key ID = id del token, Secret = SHA-256 de su valor."""
    import hashlib
    return token_id, hashlib.sha256(token_value.encode("utf-8")).hexdigest()


def recurso_bucket(cuenta: str, bucket: str, jurisdiccion: str = "default") -> str:
    return f"com.cloudflare.edge.r2.bucket.{cuenta}_{jurisdiccion}_{bucket}"


class CloudflareError(RuntimeError):
    def __init__(self, mensaje, codigo=None, status=None):
        super().__init__(mensaje)
        self.codigo, self.status = codigo, status


class R2NoActivado(CloudflareError):
    """La cuenta no tiene R2 activado (o falta el método de pago)."""

    def __init__(self):
        super().__init__("Activa R2 en tu cuenta de Cloudflare (pide un método de pago, pero el plan gratis alcanza)",
                         10042, 403)
        self.url = R2_ACTIVAR_URL


def http_transport(method: str, url: str, headers: dict, body: bytes | None, timeout: float = 30):
    """Transporte real: -> (status, json). En pruebas se inyecta otro con la misma firma."""
    req = Request(url, data=body, headers=headers, method=method)
    try:
        with urlopen(req, timeout=timeout) as r:
            status, data = r.status, r.read()
    except HTTPError as e:
        status, data = e.code, e.read()
    except (URLError, OSError) as e:
        raise CloudflareError(f"Sin conexión con Cloudflare: {e}", "red") from e
    try:
        return status, json.loads(data.decode("utf-8")) if data else {}
    except ValueError:
        return status, {}


class Cloudflare:
    def __init__(self, token: str, transport=None):
        self.token = token.strip()
        self.transport = transport or http_transport
        self.tipo = "usuario"          # o "cuenta": cambia dónde se crean y borran los tokens
        self.cuenta: str | None = None

    # -------------------------------------------------------------- base
    def _req(self, method: str, path: str, body=None):
        headers = {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json",
                   "User-Agent": "djhub"}
        data = json.dumps(body).encode("utf-8") if body is not None else None
        status, js = self.transport(method, API + path, headers, data)
        if status >= 400 or js.get("success") is False:
            errs = js.get("errors") or []
            codigo = errs[0].get("code") if errs else None
            msg = errs[0].get("message") if errs else f"Cloudflare respondió {status}"
            raise CloudflareError(msg, codigo, status)
        return js.get("result")

    def _tokens_base(self) -> str:
        if self.tipo == "cuenta" and self.cuenta:
            return f"/accounts/{self.cuenta}/tokens"
        return "/user/tokens"

    # ---------------------------------------------------------- verificar
    def verify(self) -> dict:
        """Comprueba el token. Prueba como token de usuario y, si no, como token de cuenta.
        -> {"id", "status", "tipo"}. Lanza CloudflareError si no sirve."""
        try:
            r = self._req("GET", "/user/tokens/verify") or {}
            self.tipo = "usuario"
            return {"id": r.get("id"), "status": r.get("status", "active"), "tipo": "usuario"}
        except CloudflareError as e:
            if e.codigo == "red":                  # sin internet: no es un token malo
                raise
            primero = e
        try:
            for a in self.accounts():
                try:
                    r = self._req("GET", f"/accounts/{a['id']}/tokens/verify") or {}
                except CloudflareError:
                    continue
                self.tipo, self.cuenta = "cuenta", a["id"]
                return {"id": r.get("id"), "status": r.get("status", "active"), "tipo": "cuenta"}
        except CloudflareError as e:
            if e.codigo == "red":
                raise
        raise CloudflareError("El token no es válido o no tiene permiso para ver tu cuenta", primero.codigo,
                              primero.status)

    def accounts(self) -> list[dict]:
        return [{"id": a["id"], "name": a.get("name", "")} for a in (self._req("GET", "/accounts") or [])]

    # -------------------------------------------------------------- bucket
    def create_bucket(self, cuenta: str, nombre: str):
        try:
            return self._req("POST", f"/accounts/{cuenta}/r2/buckets", {"name": nombre})
        except CloudflareError as e:
            if e.codigo == 10042 or e.status == 403:
                raise R2NoActivado() from e
            raise

    # -------------------------------------------------------------- tokens
    def permission_groups(self) -> list[dict]:
        return self._req("GET", self._tokens_base() + "/permission_groups") or []

    def permission_id(self, nombre: str) -> str:
        for g in self.permission_groups():
            if g.get("name") == nombre:
                return g["id"]
        raise CloudflareError(f"Cloudflare no tiene el permiso «{nombre}»: revisa el token o la cuenta")

    def create_bucket_token(self, cuenta: str, bucket: str, escribir: bool, nombre: str) -> dict:
        """Token limitado a un bucket: lectura o lectura y escritura. -> {"id", "value"}"""
        pid = self.permission_id(PERMISO_ESCRIBIR if escribir else PERMISO_LEER)
        body = {"name": nombre,
                "policies": [{"effect": "allow", "resources": {recurso_bucket(cuenta, bucket): "*"},
                              "permission_groups": [{"id": pid}]}]}
        r = self._req("POST", self._tokens_base(), body) or {}
        return {"id": r["id"], "value": r["value"]}

    def delete_token(self, token_id: str):
        self._req("DELETE", f"{self._tokens_base()}/{token_id}")


def esperar_listo(probar, intentos: int = 10, espera: float = 3.0, sleep=time.sleep):
    """Un token recién creado tarda unos segundos en funcionar: reintenta `probar()` hasta que no falle."""
    ultimo = None
    for i in range(intentos):
        try:
            return probar()
        except Exception as e:                     # noqa: BLE001 (cualquier error de la nube cuenta como «aún no»)
            ultimo = e
            if i < intentos - 1:
                sleep(espera)
    raise ultimo
