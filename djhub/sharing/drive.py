"""Google Drive como almacenamiento de Sharing (API REST v3 con la biblioteca estándar, sin dependencias nuevas).

- OAuth 2.0 de escritorio: navegador del sistema + servidor local en 127.0.0.1, con PKCE (S256) y `state`.
- `DriveClient`: renueva el token solo, reintenta ante 429/5xx y límites, sube de forma reanudable y baja por trozos.
- `DriveStorage`: la interfaz `Storage` sobre una carpeta raíz de Drive (las claves con '/' son carpetas anidadas).

Todo el transporte pasa por `transport(method, url, headers, body) -> (status, headers, body_bytes)`: en las pruebas
se inyecta uno falso. El `client_id` y el `client_secret` vienen de la config (`sharing.drive.*`), nunca del código.
El refresh token se guarda en `credenciales` de la conexión (cifrado con DPAPI, ver `credenciales_drive`).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import http.server
import json
import secrets as _secrets
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from djhub.config import reemplazar as _reemplazar
from djhub.sharing import secrets as sec
from djhub.sharing.storage import AccesoDenegado, Storage, StorageError

SCOPE = "https://www.googleapis.com/auth/drive"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/drive/v3"
API_SUBIDA = "https://www.googleapis.com/upload/drive/v3"
MIME_CARPETA = "application/vnd.google-apps.folder"

TROZO = 16 << 20                 # múltiplo de 256 KiB, como pide la subida reanudable
MULTIPART_MAX = 5_000_000        # límite de 5 MB de Drive para subida en una sola petición (multipart / media)
SEND_SLICE = 512 << 10           # avance en vivo al enviar por socket
RECV_SLICE = 1 << 20             # streaming de 1 MiB al descargar
MULTIPLO = 256 << 10
MAX_INTENTOS = 5
_REINTENTABLES = {429, 500, 502, 503, 504}
_LIMITES = {"rateLimitExceeded", "userRateLimitExceeded", "sharingRateLimitExceeded", "dailyLimitExceeded",
            "backendError"}
_SSL_CTX = ssl.create_default_context()
_TLS = threading.local()


class NoEncontrado(StorageError):
    """Drive responde 404 (no existe o ya no hay acceso)."""


class SesionCaducada(AccesoDenegado):
    """Google ya no acepta el refresh token (en modo de prueba caduca a los 7 días): hay que iniciar sesión de nuevo."""


# ------------------------------------------------------------------ transporte
def _cerrar_conn(conns: dict, key: tuple):
    c = conns.pop(key, None)
    if c is not None:
        try:
            c.close()
        except Exception:                                              # noqa: BLE001
            pass


def _http_request(method, url, headers, body, *, on_send=None, stream_to=None, on_recv=None, stream_ok=(200, 206)):
    """Transporte real con HTTP keep-alive por hilo (`http.client`). Reintenta una vez si el socket reutilizado cayó."""
    if body is not None and not isinstance(body, (bytes, bytearray, memoryview)):
        body = b"".join(body)
    u = urllib.parse.urlsplit(url)
    host = u.hostname
    port = u.port or (443 if u.scheme == "https" else 80)
    target = (u.path or "/") + (f"?{u.query}" if u.query else "")
    key = (u.scheme, host, port)
    conns = getattr(_TLS, "conns", None)
    if conns is None:
        conns = _TLS.conns = {}
    ya_reportados = 0
    for intento in range(2):
        reusada = key in conns
        conn = conns.get(key)
        if conn is None:
            conn = (http.client.HTTPSConnection(host, port, timeout=60, context=_SSL_CTX)
                    if u.scheme == "https" else http.client.HTTPConnection(host, port, timeout=60))
            conns[key] = conn
        hdrs = dict(headers or {})
        if not any(k.lower() == "connection" for k in hdrs):
            hdrs["Connection"] = "keep-alive"
        try:
            recibidos = 0
            if body is not None and on_send is not None and len(body) > 0:
                conn.putrequest(method, target)
                has_cl = False
                for k, v in hdrs.items():
                    if k.lower() == "content-length":
                        has_cl = True
                    conn.putheader(k, v)
                if not has_cl:
                    conn.putheader("Content-Length", str(len(body)))
                conn.endheaders()
                mv = memoryview(body)
                enviados = 0
                for i in range(0, len(mv), SEND_SLICE):
                    pedazo = mv[i:i + SEND_SLICE]
                    conn.send(pedazo)
                    enviados += len(pedazo)
                    if enviados > ya_reportados:
                        on_send(enviados - ya_reportados)
                        ya_reportados = enviados
            else:
                conn.request(method, target, body=body, headers=hdrs)
            resp = conn.getresponse()
            rh = {k.lower(): v for k, v in resp.getheaders()}
            if stream_to is not None and resp.status in stream_ok:
                while True:
                    pedazo = resp.read(RECV_SLICE)
                    if not pedazo:
                        break
                    stream_to.write(pedazo)
                    recibidos += len(pedazo)
                    if on_recv:
                        on_recv(len(pedazo))
                data = b""
            else:
                data = resp.read()
            if resp.will_close or rh.get("connection", "").lower() == "close":
                _cerrar_conn(conns, key)
            return resp.status, rh, data
        except (http.client.HTTPException, OSError) as e:
            _cerrar_conn(conns, key)
            if reusada and intento == 0 and recibidos == 0:
                continue
            raise OSError(str(e)) from e


def transport_urllib(method, url, headers, body):
    """Transporte real. -> (status, headers en minúsculas, body)."""
    return _http_request(method, url, headers, body)


_REAL_TRANSPORT = transport_urllib


def _minus(h) -> dict:
    return {str(k).lower(): v for k, v in (h or {}).items()}


def _retry_after(rh: dict) -> float | None:
    """Segundos de espera indicados por la cabecera `Retry-After` (si es numérica y válida)."""
    v = rh.get("retry-after")
    if v is None:
        return None
    try:
        s = float(str(v).strip())
    except ValueError:
        return None
    return min(max(s, 0.5), 60.0) if s > 0 else None


class _HashWriter:
    """Envuelve un archivo abierto para calcular SHA-256 al vuelo mientras se escriben los bytes."""

    def __init__(self, f):
        self.f = f
        self.h = hashlib.sha256()

    def write(self, b):
        n = self.f.write(b)
        self.h.update(b)
        return n

    def reiniciar(self):
        self.f.seek(0)
        self.f.truncate()
        self.h = hashlib.sha256()


def _json(b: bytes):
    try:
        return json.loads(b.decode("utf-8")) if b else {}
    except ValueError:
        return {}


def _razon(b: bytes) -> str:
    err = (_json(b).get("error") or {})
    if isinstance(err, dict):
        errs = err.get("errors") or []
        if errs:
            return str(errs[0].get("reason", ""))
        return str(err.get("status", ""))
    return ""


# ----------------------------------------------------------------------- OAuth
def generar_pkce() -> tuple[str, str]:
    """-> (code_verifier, code_challenge S256)."""
    verifier = base64.urlsafe_b64encode(_secrets.token_bytes(48)).decode().rstrip("=")
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return verifier, challenge


def generar_state() -> str:
    return _secrets.token_urlsafe(24)


def auth_url(client_id: str, redirect_uri: str, state: str, challenge: str) -> str:
    q = {"client_id": client_id, "redirect_uri": redirect_uri, "response_type": "code", "scope": SCOPE,
         "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
         "access_type": "offline", "prompt": "consent"}
    return AUTH_URL + "?" + urllib.parse.urlencode(q)


_PAGINA = ("<!doctype html><html lang='es'><meta charset='utf-8'><title>DJ hub</title>"
           "<body style='font-family:sans-serif;text-align:center;margin-top:4em'><h2>{}</h2></body></html>")


class _Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).items()}
        if "code" not in q and "error" not in q:
            self.send_response(404)
            self.end_headers()
            return
        esperado = getattr(self.server, "state", "")
        if not hmac.compare_digest(q.get("state", ""), esperado or "\0"):
            q = {"error": "state"}
        self.server.resultado = q
        ok = "code" in q
        cuerpo = _PAGINA.format("Ya puedes volver a DJ hub" if ok else "No se pudo iniciar sesión").encode()
        self.send_response(200 if ok else 400)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)


class Receptor(http.server.HTTPServer):
    resultado = None
    state = ""

    @property
    def puerto(self) -> int:
        return self.server_address[1]

    @property
    def redirect_uri(self) -> str:
        return f"http://127.0.0.1:{self.puerto}/"


def crear_receptor() -> Receptor:
    """Servidor local en un puerto libre de 127.0.0.1; su `redirect_uri` va en `auth_url`."""
    return Receptor(("127.0.0.1", 0), _Handler)


def esperar_codigo(receptor: Receptor, state: str, timeout: float = 180) -> str:
    """Espera la redirección de Google y devuelve el `code`. Rechaza un `state` distinto, un error o el timeout."""
    receptor.state = state
    receptor.timeout = 0.5
    fin = time.monotonic() + timeout
    try:
        while receptor.resultado is None and time.monotonic() < fin:
            receptor.handle_request()
    finally:
        receptor.server_close()
    r = receptor.resultado
    if r is None:
        raise StorageError("Se agotó el tiempo para iniciar sesión con Google")
    if r.get("error") == "state":
        raise StorageError("Respuesta de inicio de sesión no válida")
    if "code" not in r:
        raise StorageError("Se canceló el inicio de sesión con Google")
    return r["code"]


def _post_token(transport, datos: dict) -> dict:
    body = urllib.parse.urlencode(datos).encode()
    try:
        st, _h, rb = transport("POST", TOKEN_URL, {"Content-Type": "application/x-www-form-urlencoded"}, body)
    except OSError as e:
        raise StorageError("Sin conexión con Google") from e
    j = _json(rb)
    if st == 200 and j.get("access_token"):
        return j
    if j.get("error") == "invalid_grant" or st in (400, 401):
        raise SesionCaducada("La sesión con Google caducó: vuelve a iniciar sesión")
    raise StorageError(f"Google no respondió como se esperaba ({st})")


def intercambiar_codigo(client_id, client_secret, code, verifier, redirect_uri, transport=None) -> dict:
    """-> {access_token, refresh_token, expires_in}."""
    j = _post_token(transport or transport_urllib, {
        "client_id": client_id, "client_secret": client_secret, "code": code, "code_verifier": verifier,
        "redirect_uri": redirect_uri, "grant_type": "authorization_code"})
    if not j.get("refresh_token"):
        raise StorageError("Google no entregó permiso de acceso duradero: vuelve a iniciar sesión")
    return j


def renovar_token(client_id, client_secret, refresh_token, transport=None) -> dict:
    """-> {access_token, expires_in}."""
    return _post_token(transport or transport_urllib, {
        "client_id": client_id, "client_secret": client_secret, "refresh_token": refresh_token,
        "grant_type": "refresh_token"})


def credenciales_drive(refresh_token: str, **extra) -> str:
    """Texto para `conn["credenciales"]`: el refresh token cifrado con DPAPI (mismo mecanismo que R2)."""
    return sec.protect_json({"refresh_token": refresh_token, **extra})


# ---------------------------------------------------------------------- cliente
def _q(s: str) -> str:
    return s.replace("\\", "\\\\").replace("'", "\\'")


class DriveClient:
    def __init__(self, client_id, client_secret, refresh_token, transport=None, al_renovar=None,
                 sleep=time.sleep, clock=time.time, trozo=TROZO):
        if trozo % MULTIPLO:
            raise ValueError("El trozo de subida debe ser múltiplo de 256 KiB")
        self._id, self._secret, self._refresh = client_id, client_secret, refresh_token
        self._transport = transport or transport_urllib
        self._al_renovar = al_renovar
        self._sleep, self._clock, self._trozo = sleep, clock, trozo
        self._tok, self._exp = None, 0.0
        self._tok_lock = threading.Lock()
        self.limites = 0
        self.ultimo_limite = 0.0

    # --- token
    def _token(self) -> str:
        with self._tok_lock:
            if not self._tok or self._clock() >= self._exp - 60:
                j = renovar_token(self._id, self._secret, self._refresh, self._transport)
                self._tok = j["access_token"]
                self._exp = self._clock() + float(j.get("expires_in", 3600))
                if j.get("refresh_token") and j["refresh_token"] != self._refresh:
                    self._refresh = j["refresh_token"]
                    if self._al_renovar:
                        self._al_renovar(self._refresh)
            return self._tok

    # --- solicitudes
    def _error(self, st, rb):
        razon = _razon(rb)
        if st == 404:
            e = NoEncontrado("No existe en Google Drive o ya no tienes acceso")
        elif st == 403 and razon in ("storageQuotaExceeded",):
            e = StorageError("Tu Google Drive no tiene espacio libre")
        elif st in (401, 403):
            e = AccesoDenegado("Sin permiso en Google Drive: el acceso fue revocado o no alcanza")
        else:
            e = StorageError(f"Google Drive respondió con un error ({st})")
        e.status = st
        return e

    def _solicitar(self, method, url, headers=None, body=None, ok=(200, 201, 204, 206),
                   on_send=None, stream_to=None, on_recv=None, stream_ok=(200, 206)):
        renovado = False
        intento = 0
        while True:
            tok = self._token()
            h = dict(headers or {})
            h["Authorization"] = "Bearer " + tok
            try:
                if self._transport is _REAL_TRANSPORT:
                    st, rh, rb = _http_request(method, url, h, body, on_send=on_send, stream_to=stream_to,
                                               on_recv=on_recv, stream_ok=stream_ok)
                else:
                    st, rh, rb = self._transport(method, url, h, body)
            except OSError as e:
                if stream_to is not None or intento >= MAX_INTENTOS - 1:
                    raise StorageError("Sin conexión con Google Drive") from e
                self._sleep(min(2 ** intento, 30))
                intento += 1
                continue
            if st in ok:
                return st, _minus(rh), rb
            if st == 401 and not renovado:
                renovado = True
                with self._tok_lock:
                    if self._tok == tok:
                        self._tok = None
                continue
            if st in _REINTENTABLES or (st == 403 and _razon(rb) in _LIMITES):
                if st == 429 or (st == 403 and _razon(rb) in _LIMITES):
                    with self._tok_lock:
                        self.limites += 1
                        self.ultimo_limite = self._clock()
                if intento >= MAX_INTENTOS - 1:
                    raise StorageError("Google Drive pide esperar (límite de uso o de subida diaria): "
                                       "prueba de nuevo más tarde")
                espera = _retry_after(_minus(rh)) or min(2 ** intento, 30)
                self._sleep(espera)
                intento += 1
                continue
            raise self._error(st, rb)

    def _api(self, method, ruta, params=None, cuerpo=None, ok=(200, 201, 204)):
        url = API + ruta + ("?" + urllib.parse.urlencode(params) if params else "")
        headers, body = {}, None
        if cuerpo is not None:
            headers["Content-Type"] = "application/json; charset=UTF-8"
            body = json.dumps(cuerpo).encode()
        return _json(self._solicitar(method, url, headers, body, ok)[2])

    # --- operaciones
    def about(self) -> dict:
        j = self._api("GET", "/about", {"fields": "user(emailAddress,displayName),storageQuota"})
        u, c = j.get("user") or {}, j.get("storageQuota") or {}
        num = lambda v: int(v) if v not in (None, "") else None
        return {"correo": u.get("emailAddress", ""), "nombre": u.get("displayName", ""),
                "usado": num(c.get("usage")), "limite": num(c.get("limit"))}

    def obtener(self, file_id: str) -> dict:
        """Metadatos de un archivo o carpeta. Sin acceso -> NoEncontrado o AccesoDenegado."""
        return self._api("GET", f"/files/{urllib.parse.quote(file_id)}",
                         {"fields": "id,name,mimeType,trashed,ownedByMe"})

    def listar(self, padre: str):
        """Todo lo que hay directamente en la carpeta (archivos y carpetas), el más reciente primero."""
        yield from self._buscar_q(f"'{_q(padre)}' in parents and trashed = false")

    def buscar(self, nombre: str, padre: str, carpeta: bool | None = None) -> list[dict]:
        q = f"name = '{_q(nombre)}' and '{_q(padre)}' in parents and trashed = false"
        if carpeta is True:
            q += f" and mimeType = '{MIME_CARPETA}'"
        elif carpeta is False:
            q += f" and mimeType != '{MIME_CARPETA}'"
        return list(self._buscar_q(q))

    def _buscar_q(self, q):
        token = None
        while True:
            p = {"q": q, "pageSize": 1000, "orderBy": "modifiedTime desc",
                 "fields": "nextPageToken,files(id,name,size,mimeType,modifiedTime,createdTime)"}
            if token:
                p["pageToken"] = token
            j = self._api("GET", "/files", p)
            yield from j.get("files") or []
            token = j.get("nextPageToken")
            if not token:
                return

    def crear_carpeta(self, nombre: str, padre: str) -> dict:
        return self._api("POST", "/files", {"fields": "id,name,mimeType"},
                         {"name": nombre, "mimeType": MIME_CARPETA, "parents": [padre]})

    def eliminar(self, file_id: str):
        self._api("DELETE", f"/files/{urllib.parse.quote(file_id)}")

    def subir(self, nombre, padre, fuente, tamano: int, existente: str | None = None, progress=None,
              mime="application/octet-stream") -> dict:
        """Subida rápida en una sola petición (multipart/media) hasta 5 MiB y reanudable para archivos grandes."""
        reportado = [0]

        def reportar(n: int):
            if not progress or n <= 0:
                return
            delta = min(n, tamano - reportado[0])
            if delta > 0:
                reportado[0] += delta
                progress(delta)

        limite_simple = min(MULTIPART_MAX, self._trozo)
        if 0 < tamano <= limite_simple:
            fuente.seek(0)
            datos = fuente.read(tamano)
            if len(datos) != tamano:
                raise StorageError("El archivo cambió mientras se subía")
            if existente:
                url = f"{API_SUBIDA}/files/{urllib.parse.quote(existente)}?uploadType=media&fields=id,name,size"
                _s, _h, rb = self._solicitar("PATCH", url, {"Content-Type": mime}, datos, ok=(200, 201),
                                             on_send=reportar if progress else None)
            else:
                bnd = f"djhub_{_secrets.token_hex(12)}".encode("ascii")
                meta = json.dumps({"name": nombre, "parents": [padre]}).encode("utf-8")
                cuerpo = (b"--" + bnd + b"\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n" + meta
                          + b"\r\n--" + bnd + b"\r\nContent-Type: " + mime.encode("ascii") + b"\r\n\r\n" + datos
                          + b"\r\n--" + bnd + b"--\r\n")
                url = f"{API_SUBIDA}/files?uploadType=multipart&fields=id,name,size"
                _s, _h, rb = self._solicitar("POST", url, {"Content-Type": f"multipart/related; boundary={bnd.decode()}"},
                                             cuerpo, ok=(200, 201), on_send=reportar if progress else None)
            reportar(tamano - reportado[0])
            return _json(rb)

        h = {"Content-Type": "application/json; charset=UTF-8", "X-Upload-Content-Type": mime,
             "X-Upload-Content-Length": str(tamano)}
        if existente:
            url = f"{API_SUBIDA}/files/{urllib.parse.quote(existente)}?uploadType=resumable&fields=id,name,size"
            st, rh, _ = self._solicitar("PATCH", url, h, b"{}")
        else:
            url = f"{API_SUBIDA}/files?uploadType=resumable&fields=id,name,size"
            st, rh, _ = self._solicitar("POST", url, h, json.dumps({"name": nombre, "parents": [padre]}).encode())
        sesion = rh.get("location")
        if not sesion:
            raise StorageError("Google Drive no abrió la subida")
        offset = 0
        if tamano == 0:
            _s, _h, rb = self._solicitar("PUT", sesion, {"Content-Range": "bytes */0"}, b"", ok=(200, 201))
            return _json(rb)
        while True:
            fuente.seek(offset)
            datos = fuente.read(min(self._trozo, tamano - offset))
            if not datos:
                raise StorageError("El archivo cambió mientras se subía")
            fin = offset + len(datos) - 1
            st, rh, rb = self._solicitar(
                "PUT", sesion, {"Content-Range": f"bytes {offset}-{fin}/{tamano}"}, datos, ok=(200, 201, 308),
                on_send=reportar if progress else None)
            if st in (200, 201):
                reportar(tamano - reportado[0])
                return _json(rb)
            r = rh.get("range")           # lo que Drive ya tiene: «bytes=0-N»
            nuevo = int(r.rsplit("-", 1)[1]) + 1 if r and "-" in r else 0
            if nuevo > reportado[0]:
                reportar(nuevo - reportado[0])
            offset = nuevo

    def descargar(self, file_id: str, dest, progress=None, tamano: int | None = None,
                  calcular_sha256: bool = False) -> str | None:
        """Baja a un .part y lo mueve a `dest`. En red real hace streaming directo en una petición (con reanudación).
        Con `calcular_sha256=True` devuelve el SHA-256 calculado al vuelo sin releer el archivo del disco."""
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        fid = urllib.parse.quote(file_id)
        url = f"{API}/files/{fid}?alt=media"
        tmp = dest.with_name(dest.name + ".part")
        try:
            with open(tmp, "wb") as raw:
                w = _HashWriter(raw) if calcular_sha256 else None
                salida = w if w is not None else raw
                if self._transport is _REAL_TRANSPORT:
                    pos = 0
                    for intento in range(MAX_INTENTOS):
                        hdrs = {"Range": f"bytes={pos}-"} if pos > 0 else {}
                        ok_stream = (206,) if pos > 0 else (200, 206)

                        def al_recibir(n: int):
                            nonlocal pos
                            pos += n
                            if progress:
                                progress(n)

                        try:
                            st, _rh, rb = self._solicitar("GET", url, hdrs, ok=(200, 206),
                                                          stream_to=salida, on_recv=al_recibir, stream_ok=ok_stream)
                        except StorageError:
                            if intento >= MAX_INTENTOS - 1:
                                raise
                            self._sleep(min(2 ** intento, 30))
                            continue
                        if pos > 0 and st == 200:             # Drive ignoró Range y devolvió el archivo entero
                            if w is not None:
                                w.reiniciar()
                            else:
                                raw.seek(0)
                                raw.truncate()
                            salida.write(rb)
                            if progress and len(rb) > pos:
                                progress(len(rb) - pos)
                        break
                else:
                    if tamano is None:
                        tamano = int(self._api("GET", f"/files/{fid}", {"fields": "size"}).get("size") or 0)
                    pos = 0
                    while pos < tamano:
                        fin = min(pos + self._trozo, tamano) - 1
                        st, _h, rb = self._solicitar("GET", url, {"Range": f"bytes={pos}-{fin}"})
                        if not rb:
                            raise StorageError("La descarga de Google Drive quedó incompleta")
                        if st == 200:                         # respuesta completa ignorando Range
                            if w is not None:
                                w.reiniciar()
                            else:
                                raw.seek(0)
                                raw.truncate()
                            salida.write(rb)
                            if progress and len(rb) > pos:
                                progress(len(rb) - pos)
                            break
                        salida.write(rb)
                        pos += len(rb)
                        if progress:
                            progress(len(rb))
                digest = w.h.hexdigest() if w is not None else None
            _reemplazar(tmp, dest)
            return digest
        finally:
            tmp.unlink(missing_ok=True)

    def leer(self, file_id: str) -> bytes:
        """Contenido completo (para JSON pequeños)."""
        return self._solicitar("GET", f"{API}/files/{urllib.parse.quote(file_id)}?alt=media")[2]

    # --- permisos
    def permisos_listar(self, file_id: str) -> list[dict]:
        j = self._api("GET", f"/files/{urllib.parse.quote(file_id)}/permissions",
                      {"fields": "permissions(id,type,role,emailAddress,displayName)"})
        return j.get("permissions") or []

    def permiso_crear(self, file_id: str, correo: str, rol: str) -> dict:
        if rol not in ("reader", "writer"):
            raise ValueError("El rol debe ser reader o writer")
        return self._api("POST", f"/files/{urllib.parse.quote(file_id)}/permissions",
                         {"sendNotificationEmail": "false", "fields": "id,role,emailAddress"},
                         {"type": "user", "role": rol, "emailAddress": correo})

    def permiso_actualizar(self, file_id: str, permission_id: str, rol: str) -> dict:
        if rol not in ("reader", "writer"):
            raise ValueError("El rol debe ser reader o writer")
        return self._api("PATCH", f"/files/{urllib.parse.quote(file_id)}/permissions/{urllib.parse.quote(permission_id)}",
                         {"fields": "id,role,emailAddress"}, {"role": rol})

    def permiso_eliminar(self, file_id: str, permission_id: str):
        self._api("DELETE", f"/files/{urllib.parse.quote(file_id)}/permissions/{urllib.parse.quote(permission_id)}")


# ---------------------------------------------------------------------- storage
_INMUTABLES = {("canciones",), ("analisis",)}      # claves por hash: si ya se listó la carpeta, no hace falta buscar


class DriveStorage(Storage):
    """Claves con '/' -> carpetas anidadas bajo `root_id`. Nunca crea un segundo archivo con el mismo nombre."""

    def __init__(self, client: DriveClient, root_id: str):
        self.client, self.root_id = client, root_id
        self._lock = threading.RLock()
        self._carpetas: dict[tuple, str] = {(): root_id}
        self._ids: dict[str, tuple[str, int | None]] = {}     # key -> (file_id, size)
        self._listadas: set[tuple] = set()                    # carpetas ya listadas por completo en esta sesión

    def _limpiar_cache(self):
        with self._lock:
            self._carpetas = {(): self.root_id}
            self._ids.clear()
            self._listadas.clear()

    @staticmethod
    def _partes(key: str) -> list[str]:
        p = [x for x in key.split("/") if x]
        if not p or any(x in (".", "..") for x in p):
            raise StorageError(f"Clave no válida: {key!r}")
        return p

    def verificar_raiz(self):
        """`files.list` sobre una carpeta sin acceso devuelve una lista vacía (no un error): cuando algo sale vacío o
        ausente se comprueba la raíz. Sin acceso (o en la papelera) -> AccesoDenegado."""
        try:
            info = self.client.obtener(self.root_id)
        except SesionCaducada:
            raise
        except (NoEncontrado, AccesoDenegado) as e:
            self._limpiar_cache()
            raise AccesoDenegado("Ya no tienes acceso a esta biblioteca") from e
        if info.get("trashed"):
            raise AccesoDenegado("Ya no tienes acceso a esta biblioteca")
        return info

    def _wrap(self, fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except NoEncontrado as e:
            self._limpiar_cache()
            raise AccesoDenegado(str(e)) from e

    def _carpeta(self, partes: tuple, crear: bool):
        """ID de la carpeta (la más antigua si hay repetidas); None si no existe y no se pide crearla."""
        with self._lock:
            if partes in self._carpetas:
                return self._carpetas[partes]
        padre = self._carpeta(partes[:-1], crear)
        if padre is None:
            return None
        with self._lock:
            if partes in self._carpetas:
                return self._carpetas[partes]
            hay = self._wrap(self.client.buscar, partes[-1], padre, True)
            if hay:
                cid = min(hay, key=lambda f: f.get("createdTime", ""))["id"]
            elif crear:
                cid = self._wrap(self.client.crear_carpeta, partes[-1], padre)["id"]
            else:
                return None
            self._carpetas[partes] = cid
            return cid

    def _archivo(self, key: str, crear_carpetas: bool):
        """-> (padre_id | None, archivo más reciente | None)."""
        p = self._partes(key)
        padre = self._carpeta(tuple(p[:-1]), crear_carpetas)
        if padre is None:
            return None, None
        hay = self._wrap(self.client.buscar, p[-1], padre, False)
        if hay:
            f = hay[0]
            with self._lock:
                self._ids[key] = (f["id"], int(f["size"]) if f.get("size") not in (None, "") else None)
            return padre, f
        return padre, None

    def list(self, prefix=""):
        dir_, _, resto = prefix.rpartition("/")
        base = tuple(x for x in dir_.split("/") if x)
        raiz = self._carpeta(base, False)
        if raiz is None:
            self.verificar_raiz()
            return []
        vistos: dict[str, dict] = {}
        pendientes = [(raiz, "/".join(base), base)]
        listadas: list[tuple] = []
        carpetas_vistas: dict[tuple, tuple[str, str]] = {}
        while pendientes:
            cid, ruta, partes = pendientes.pop()
            if not resto or ruta != "/".join(base):
                listadas.append(partes)
            for f in self._wrap(lambda cid=cid: list(self.client.listar(cid))):
                k = f"{ruta}/{f['name']}" if ruta else f["name"]
                if f.get("mimeType") == MIME_CARPETA:
                    sub = partes + (f["name"],)
                    ct = f.get("createdTime", "")
                    if sub not in carpetas_vistas or ct < carpetas_vistas[sub][1]:
                        carpetas_vistas[sub] = (f["id"], ct)
                    if prefix.startswith(k + "/") or k.startswith(prefix) or (k + "/").startswith(prefix):
                        pendientes.append((f["id"], k, sub))
                elif k.startswith(prefix):
                    if k not in vistos or f.get("modifiedTime", "") > vistos[k].get("modifiedTime", ""):
                        vistos[k] = {"id": f["id"], "key": k, "size": int(f.get("size") or 0),
                                     "modifiedTime": f.get("modifiedTime", "")}
        with self._lock:
            for sub, (scid, _ct) in carpetas_vistas.items():
                self._carpetas.setdefault(sub, scid)
            for k, v in vistos.items():
                self._ids[k] = (v["id"], v["size"])
            for partes in listadas:
                self._listadas.add(partes)
        if not vistos:
            self.verificar_raiz()
        return sorted(({"key": v["key"], "size": v["size"]} for v in vistos.values()), key=lambda x: x["key"])

    def _subir(self, key, fuente, tamano, progress, mime):
        p = self._partes(key)
        dir_partes = tuple(p[:-1])
        padre = self._carpeta(dir_partes, True)
        ex_id, de_cache = None, False
        with self._lock:
            if key in self._ids:
                ex_id, de_cache = self._ids[key][0], True
            elif dir_partes in self._listadas and dir_partes in _INMUTABLES:
                ex_id = None
            else:
                ex_id = ...
        if ex_id is ...:
            hay = self._wrap(self.client.buscar, p[-1], padre, False)
            ex_id = hay[0]["id"] if hay else None
        try:
            res = self.client.subir(p[-1], padre, fuente, tamano, ex_id, progress, mime)
        except NoEncontrado:
            if de_cache:
                with self._lock:
                    self._ids.pop(key, None)
                fuente.seek(0)
                res = self._wrap(self.client.subir, p[-1], padre, fuente, tamano, None, progress, mime)
            else:
                self._limpiar_cache()
                raise AccesoDenegado("No existe en Google Drive o ya no tienes acceso")
        if isinstance(res, dict) and res.get("id"):
            with self._lock:
                self._ids[key] = (res["id"], tamano)

    def put_file(self, key, path, progress=None):
        path = Path(path)
        with open(path, "rb") as f:
            self._subir(key, f, path.stat().st_size, progress, "application/octet-stream")

    def put_json(self, key, obj):
        import io
        datos = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._subir(key, io.BytesIO(datos), len(datos), None, "application/json")

    def _get_file(self, key, dest, progress=None, calcular_sha256: bool = False) -> str | None:
        self._partes(key)
        with self._lock:
            cached = self._ids.get(key)
        if cached:
            try:
                return self.client.descargar(cached[0], dest, progress, tamano=cached[1],
                                             calcular_sha256=calcular_sha256)
            except NoEncontrado:
                with self._lock:
                    self._ids.pop(key, None)
        _p, ex = self._archivo(key, False)
        if not ex:
            raise StorageError(f"No existe en la biblioteca: {key}")
        sz = int(ex["size"]) if ex.get("size") not in (None, "") else None
        return self._wrap(self.client.descargar, ex["id"], dest, progress, tamano=sz,
                          calcular_sha256=calcular_sha256)

    def get_file(self, key, dest, progress=None):
        self._get_file(key, dest, progress, False)

    def get_file_sha256(self, key, dest, progress=None) -> str:
        """Descarga `key` a `dest` devolviendo su SHA-256 calculado al vuelo."""
        return self._get_file(key, dest, progress, True) or ""

    def get_json(self, key):
        self._partes(key)
        with self._lock:
            cached = self._ids.get(key)
        if cached:
            try:
                return json.loads(self.client.leer(cached[0]).decode("utf-8"))
            except NoEncontrado:
                with self._lock:
                    self._ids.pop(key, None)
            except ValueError as e:
                raise StorageError(f"Archivo dañado en la biblioteca: {key}") from e
        _p, ex = self._archivo(key, False)
        if not ex:
            self.verificar_raiz()
            return None
        try:
            return json.loads(self._wrap(self.client.leer, ex["id"]).decode("utf-8"))
        except ValueError as e:
            raise StorageError(f"Archivo dañado en la biblioteca: {key}") from e

    def delete(self, key):
        self._partes(key)
        with self._lock:
            cached = self._ids.pop(key, None)
        if cached:
            try:
                self.client.eliminar(cached[0])
                return
            except NoEncontrado:
                pass
        _p, ex = self._archivo(key, False)
        if ex:
            self._wrap(self.client.eliminar, ex["id"])
            with self._lock:
                self._ids.pop(key, None)

    def exists(self, key):
        if self._archivo(key, False)[1] is None:
            self.verificar_raiz()
            return False
        return True
