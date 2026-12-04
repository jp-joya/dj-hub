"""Invitaciones, miembros y roles de Sharing.

Código de invitación: `djhub1:` + base64url(JSON). Lleva las llaves del invitado (un token de R2 limitado al bucket:
lectura para *listener*, lectura y escritura para *producer* y *manager*), una `clave_miembro` aleatoria y, para un
*manager*, el token de administración (`admin_token`) con que puede invitar y revocar.

Cambiar el rol sin que la persona haga nada: el manager crea un token nuevo y deja `credenciales_nuevas` cifradas con
la `clave_miembro` en `miembros/<id>.json` (él puede recuperar esa clave porque `clave_para_managers` está cifrada
con el sha256 del `admin_token`). El DJ hub de la persona las adopta solo al sincronizar. El token viejo se revoca
cuando un manager ve `miembros/<id>.ack` o a los `gracia_rol_dias` días, lo que pase primero.

Con `backend: "local"` los tokens son falsos (`FakeCloudflare`, un registro dentro de la carpeta): el flujo completo
se prueba sin Cloudflare, y los códigos apuntan a la misma carpeta.
"""
from __future__ import annotations

import base64
import datetime
import json
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from djhub.sharing import cloudflare as cf_mod
from djhub.sharing import secrets as sec
from djhub.sharing import sync
from djhub.sharing.storage import TOKENS_LOCAL, AccesoDenegado, StorageError

PREFIJO = "djhub1:"
ROLES = ("listener", "producer", "manager")
ADMIN_LOCAL = "local-admin"                        # «token de administración» del modo local
ENDPOINT_R2 = re.compile(r"^https://[a-z0-9]+\.r2\.cloudflarestorage\.com$")


class CodigoInvalido(ValueError):
    pass


class NombreEnUso(ValueError):
    pass


# ----------------------------------------------------------------- tokens falsos
class FakeCloudflare:
    """Hace de `Cloudflare` para la «nube» local: crea y borra accesos en `<carpeta>/.tokens.json`."""

    tipo, cuenta = "usuario", None

    def __init__(self, carpeta):
        self.path = Path(carpeta) / TOKENS_LOCAL

    def _leer(self) -> dict:
        try:
            return json.loads(self.path.read_text("utf-8"))
        except (OSError, ValueError):
            return {}

    def _guardar(self, d: dict):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(d), "utf-8")

    def verify(self):
        return {"id": "local", "status": "active", "tipo": "usuario"}

    def create_bucket_token(self, cuenta, bucket, escribir, nombre):
        t = {"id": "local-" + uuid.uuid4().hex[:12], "value": uuid.uuid4().hex}
        d = self._leer()
        d[t["id"]] = "write" if escribir else "read"
        self._guardar(d)
        return t

    def delete_token(self, token_id):
        d = self._leer()
        d.pop(token_id, None)
        self._guardar(d)


# ------------------------------------------------------------------- utilidades
def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(t: str) -> bytes:
    return base64.urlsafe_b64decode(t + "=" * (-len(t) % 4))


def _exigir_manager(s):
    if not s.configurado:
        raise RuntimeError("Sharing no está configurado")
    if s.rol != "manager":
        raise PermissionError("Solo un manager puede hacer esto")


def _admin_token(s) -> str:
    if s.conn.get("backend") == "local":
        return ADMIN_LOCAL
    t = sync.credenciales(s.conn).get("admin_token")
    if not t:
        raise PermissionError("Este acceso no tiene el token de administración")
    return t


def _cf(s):
    if s.cf_factory:
        return s.cf_factory()
    if s.conn.get("backend") == "local":
        return FakeCloudflare(s.conn["local_dir"])
    c = cf_mod.Cloudflare(_admin_token(s))
    c.tipo, c.cuenta = sync.credenciales(s.conn).get("tipo_token", "usuario"), s.conn.get("cuenta")
    return c


def _borrar_token(cf, token_id):
    if not token_id:
        return
    try:
        cf.delete_token(token_id)
    except cf_mod.CloudflareError as e:
        if e.status != 404:
            raise


def _hace_dias(iso: str | None) -> float:
    try:
        t = datetime.datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return 0.0
    return (datetime.datetime.now().astimezone() - t).total_seconds() / 86400


# ---------------------------------------------------------------------- invitar
def invitar(s, rol: str, es_para_mi: bool = False, nombre: str | None = None) -> str:
    """Solo un manager. -> código para mandar por chat privado. «Es para mí»: mismo nombre y mismo rol que tú."""
    _exigir_manager(s)
    if es_para_mi:
        rol, nombre = s.rol, s.mi_nombre
    elif rol not in ROLES:
        raise ValueError("Rol no válido")
    nombre = (nombre or "").strip() or None
    admin = _admin_token(s)
    cf = _cf(s)
    mid = uuid.uuid4().hex[:12]
    t = cf.create_bucket_token(s.conn.get("cuenta"), s.conn.get("bucket"), rol != "listener",
                               f"DJ hub {s.conn.get('bucket', '')} {rol} {mid}".strip())
    key, secret = cf_mod.s3_creds(t["id"], t["value"])
    clave = sec.nueva_clave()
    try:
        s.storage.put_json(f"miembros/{mid}.json", {
            "nombre": nombre or "", "rol": rol, "token_id": t["id"], "es_para_mi": bool(es_para_mi),
            "creado": sync.ahora(), "invitado_por": s.mi_nombre,
            "clave_para_managers": _b64(sec.encrypt(sec.clave_desde_token(admin), clave))})
    except Exception:
        _borrar_token(cf, t["id"])                    # no dejar un acceso suelto si no se pudo registrar
        raise
    creds = sync.credenciales(s.conn)
    codigo = {"v": 1, "backend": s.conn.get("backend", "r2"), "cuenta": s.conn.get("cuenta"),
              "bucket": s.conn.get("bucket"), "endpoint": s.conn.get("endpoint"), "key": key, "secret": secret,
              "token_id": t["id"], "rol": rol, "nombre_biblioteca": s.conn.get("nombre_biblioteca"),
              "es_para_mi": bool(es_para_mi), "miembro_id": mid, "clave_miembro": _b64(clave)}
    if s.conn.get("backend") == "local":
        codigo["local_dir"] = s.conn["local_dir"]
    if nombre:
        codigo["nombre"] = nombre
    if rol == "manager":
        codigo["admin_token"] = admin
        codigo["tipo_token"] = creds.get("tipo_token", "usuario")
    s._miembros = None
    return PREFIJO + _b64(json.dumps(codigo, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def decodificar_codigo(codigo: str) -> dict:
    """Valida un código y devuelve su contenido (para mostrar «Biblioteca X, rol Y» antes de unirse)."""
    codigo = (codigo or "").strip()
    if not codigo.startswith(PREFIJO):
        raise CodigoInvalido("Ese no es un código de invitación de DJ hub")
    try:
        d = json.loads(_unb64(codigo[len(PREFIJO):]).decode("utf-8"))
    except Exception as e:                                       # noqa: BLE001
        raise CodigoInvalido("El código está incompleto o dañado") from e
    if not isinstance(d, dict) or d.get("v") != 1:
        raise CodigoInvalido("Este código es de otra versión de DJ hub")
    local = d.get("backend") == "local"
    obligatorias = ["key", "secret", "rol", "nombre_biblioteca", "miembro_id", "clave_miembro"]
    obligatorias += ["local_dir"] if local else ["cuenta", "bucket", "endpoint"]
    if any(not isinstance(d.get(k), str) or not d.get(k) for k in obligatorias):
        raise CodigoInvalido("Al código le faltan datos")
    if d["rol"] not in ROLES:
        raise CodigoInvalido("El código trae un rol desconocido")
    if not local and not ENDPOINT_R2.match(d["endpoint"]):
        raise CodigoInvalido("El código apunta a un servidor que DJ hub no reconoce")
    if d["rol"] == "manager" and not d.get("admin_token"):
        raise CodigoInvalido("Al código de manager le falta su token")
    return d


def unirse(codigo: str, mi_nombre: str | None = None, *, sleep=time.sleep) -> dict:
    """Pega el código, escribe tu nombre y listo. Guarda la conexión (llaves cifradas con tu cuenta de Windows)
    tras comprobar el acceso leyendo `biblioteca.json`. -> conexión sin llaves. Después, `instancia().recargar()`."""
    d = decodificar_codigo(codigo)
    para_mi = bool(d.get("es_para_mi"))
    nombre = (d.get("nombre") if para_mi and d.get("nombre") else (mi_nombre or "")).strip()
    if not nombre:
        raise ValueError("Escribe tu nombre")
    creds = {k: d[k] for k in ("key", "secret", "token_id", "clave_miembro", "admin_token", "tipo_token") if d.get(k)}
    conn = {"v": 1, "backend": d.get("backend", "r2"), "nombre_biblioteca": d["nombre_biblioteca"],
            "mi_nombre": nombre, "rol": d["rol"], "miembro_id": d["miembro_id"], "es_creador": False,
            "es_para_mi": para_mi, "credenciales": sec.protect_json(creds)}
    for k in ("cuenta", "bucket", "endpoint", "local_dir"):
        if d.get(k):
            conn[k] = d[k]
    storage = sync.storage_de(conn)

    def probar():
        if storage.get_json("biblioteca.json") is None:
            raise StorageError("La biblioteca no existe")
    try:
        cf_mod.esperar_listo(probar, intentos=5, espera=2.0, sleep=sleep)
    except AccesoDenegado as e:
        raise CodigoInvalido("Este código ya no sirve: el acceso fue revocado") from e
    except Exception as e:                                       # noqa: BLE001
        raise CodigoInvalido(f"No pude entrar a la biblioteca con ese código: {e}") from e
    ya = [m for m in miembros_de(storage) if m["id"] != d["miembro_id"]]
    if not para_mi and any(m["nombre"].casefold() == nombre.casefold() for m in ya):
        raise NombreEnUso("Ese nombre ya lo usa otra persona de la biblioteca: elige otro")
    sync.guardar_conexion(conn)
    try:                                                         # solo si el rol deja escribir (listener no puede)
        m = storage.get_json(f"miembros/{d['miembro_id']}.json") or {}
        storage.put_json(f"miembros/{d['miembro_id']}.json", {**m, "nombre": nombre, "unido": sync.ahora()})
    except AccesoDenegado:
        pass
    return {k: v for k, v in conn.items() if k != "credenciales"}


# --------------------------------------------------------------------- miembros
def miembros_de(storage) -> list[dict]:
    """Miembros tal como están en la nube (sin datos secretos)."""
    ids = sorted(o["key"][len("miembros/"):-len(".json")] for o in storage.list("miembros/")
                 if o["key"].endswith(".json"))

    def leer(i):
        m = storage.get_json(f"miembros/{i}.json") or {}
        return {"id": i, "nombre": m.get("nombre") or "", "rol": m.get("rol", ""),
                "es_para_mi": bool(m.get("es_para_mi")), "es_creador": bool(m.get("es_creador")),
                "creado": m.get("creado"), "unido": m.get("unido"), "cambio_pendiente": bool(m.get("token_viejo"))}
    with ThreadPoolExecutor(8) as ex:
        return list(ex.map(leer, ids))


def miembros(s, refrescar: bool = True) -> list[dict]:
    if not s.configurado:
        return []
    if refrescar or s._miembros is None:
        s._miembros = [{**m, "soy_yo": m["id"] == s.conn.get("miembro_id")} for m in miembros_de(s.storage)]
    return s._miembros


def _miembro(s, mid: str) -> dict:
    m = s.storage.get_json(f"miembros/{mid}.json")
    if m is None:
        raise KeyError("Ese miembro no existe")
    return m


def cambiar_rol(s, mid: str, rol: str) -> dict:
    """Crea un acceso nuevo con el rol y deja las llaves cifradas para que la persona las adopte sola.
    El acceso viejo se revoca con el ack o a los `gracia_rol_dias` días (`procesar_cambios`)."""
    _exigir_manager(s)
    if rol not in ROLES:
        raise ValueError("Rol no válido")
    m = _miembro(s, mid)
    if m.get("es_creador"):
        raise PermissionError("No se puede cambiar el rol de quien creó la biblioteca")
    if mid == s.conn.get("miembro_id"):
        raise PermissionError("No puedes cambiar tu propio rol")
    if m.get("rol") == rol:
        raise ValueError("Ya tiene ese rol")
    admin = _admin_token(s)
    clave = sec.decrypt(sec.clave_desde_token(admin), _unb64(m["clave_para_managers"]))
    cf = _cf(s)
    if m.get("token_viejo"):                                     # un cambio anterior sin cerrar: se cierra ya
        _borrar_token(cf, m["token_viejo"])
    t = cf.create_bucket_token(s.conn.get("cuenta"), s.conn.get("bucket"), rol != "listener",
                               f"DJ hub {s.conn.get('bucket', '')} {rol} {mid}".strip())
    key, secret = cf_mod.s3_creds(t["id"], t["value"])
    carga = {"key": key, "secret": secret, "token_id": t["id"], "rol": rol}
    if rol == "manager":
        carga.update(admin_token=admin, tipo_token=sync.credenciales(s.conn).get("tipo_token", "usuario"))
    nuevo = {**m, "rol": rol, "token_viejo": m.get("token_id"), "token_id": t["id"], "cambio": sync.ahora(),
             "credenciales_nuevas": sec.encrypt_json(clave, carga)}
    s.storage.put_json(f"miembros/{mid}.json", nuevo)
    s.storage.delete(f"miembros/{mid}.ack")
    s._miembros = None
    return {"id": mid, "rol": rol, "gracia_dias": int(s.ajustes()["gracia_rol_dias"])}


def procesar_cambios(s) -> list[str]:
    """Revoca los accesos viejos de los cambios de rol ya adoptados (hay ack) o vencidos. -> ids cerrados."""
    _exigir_manager(s)
    gracia = float(s.ajustes()["gracia_rol_dias"])
    cerrados, cf = [], None
    for o in s.storage.list("miembros/"):
        if not o["key"].endswith(".json"):
            continue
        mid = o["key"][len("miembros/"):-len(".json")]
        m = s.storage.get_json(o["key"]) or {}
        if not m.get("token_viejo"):
            continue
        if not (s.storage.exists(f"miembros/{mid}.ack") or _hace_dias(m.get("cambio")) >= gracia):
            continue
        cf = cf or _cf(s)
        _borrar_token(cf, m["token_viejo"])
        for k in ("token_viejo", "credenciales_nuevas", "cambio"):
            m.pop(k, None)
        s.storage.put_json(o["key"], m)
        s.storage.delete(f"miembros/{mid}.ack")
        cerrados.append(mid)
    if cerrados:
        s._miembros = None
    return cerrados


def revocar(s, mid: str):
    """Borra el acceso de un miembro. Nunca al creador ni a ti mismo. No toca sus canciones ni sus ediciones."""
    _exigir_manager(s)
    m = _miembro(s, mid)
    if m.get("es_creador"):
        raise PermissionError("No se puede revocar a quien creó la biblioteca")
    if mid == s.conn.get("miembro_id"):
        raise PermissionError("No puedes revocar tu propio acceso")
    cf = _cf(s)
    for tid in (m.get("token_id"), m.get("token_viejo")):
        _borrar_token(cf, tid)
    s.storage.delete(f"miembros/{mid}.json")
    s.storage.delete(f"miembros/{mid}.ack")
    s._miembros = None


def adoptar(s) -> bool:
    """Lado del miembro: si un manager le cambió el rol, toma las llaves nuevas (con las viejas, aún vivas),
    avisa con un ack si su rol deja escribir y guarda la conexión. Si las viejas ya no sirven, deja pasar
    AccesoDenegado (el vigilante muestra «Tu acceso fue revocado»). -> True si cambió de llaves."""
    if not s.configurado or s.conn.get("es_creador") or not s.conn.get("miembro_id"):
        return False
    creds = sync.credenciales(s.conn)
    if not creds.get("clave_miembro"):
        return False
    m = s.storage.get_json(f"miembros/{s.conn['miembro_id']}.json")
    if not m or not m.get("credenciales_nuevas"):
        return False
    try:
        carga = sec.decrypt_json(_unb64(creds["clave_miembro"]), m["credenciales_nuevas"])
    except sec.ManipuladoError:
        s.error = "Las llaves nuevas de tu acceso no son auténticas: pídele al manager que te invite de nuevo"
        return False
    if carga.get("token_id") == creds.get("token_id"):
        return False                                             # ya adoptadas
    nuevas = {k: v for k, v in creds.items() if k not in ("admin_token", "tipo_token")}
    nuevas.update({k: carga[k] for k in ("key", "secret", "token_id", "admin_token", "tipo_token") if carga.get(k)})
    conn = {**s.conn, "rol": carga["rol"], "credenciales": sec.protect_json(nuevas)}
    storage = sync.storage_de(conn)

    def probar():
        if storage.get_json("biblioteca.json") is None:
            raise StorageError("La biblioteca no existe")
    try:
        cf_mod.esperar_listo(probar, intentos=5, espera=s.espera, sleep=s.sleep)
    except Exception:                                            # noqa: BLE001 (se reintenta en la próxima vuelta)
        return False
    for st in (storage, s.storage):                              # el que tenga permiso de escritura deja el ack
        try:
            st.put_json(f"miembros/{s.conn['miembro_id']}.ack",
                        {"adoptado": sync.ahora(), "token_id": carga["token_id"]})
            break
        except AccesoDenegado:
            continue
    sync.guardar_conexion(conn)
    s.conn, s.storage, s.error = conn, storage, None
    return True
