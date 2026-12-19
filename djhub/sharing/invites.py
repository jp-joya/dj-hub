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
from djhub.sharing import drive as drive_mod
from djhub.sharing import secrets as sec
from djhub.sharing import sync
from djhub.sharing.storage import TOKENS_LOCAL, AccesoDenegado, StorageError

PREFIJO = "djhub1:"
PREFIJO_DRIVE = "djhub2:"
ROLES = ("listener", "producer", "manager")
ROL_DRIVE = {"listener": "reader", "producer": "writer", "manager": "writer"}   # en Drive producer y manager comparten permiso
MAX_CODIGO = 4000
ID_DRIVE = re.compile(r"^[A-Za-z0-9_-]{10,100}$")
ID_INVITACION = re.compile(r"^[a-f0-9]{12}$")
CORREO = re.compile(r"^[^@\s<>,;]{1,64}@[^@\s<>,;]{1,190}\.[^@\s<>,;.]{2,}$")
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
    if len(codigo) > MAX_CODIGO:
        raise CodigoInvalido("El código está incompleto o dañado")
    if codigo.startswith(PREFIJO_DRIVE):
        return _decodificar_drive(codigo)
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


def _decodificar_drive(codigo: str) -> dict:
    """`djhub2:` + base64url(JSON) con {v, root_id, nombre_biblioteca, rol, id_invitacion} (y, si es para ti,
    es_para_mi y nombre). No lleva llaves: el acceso lo da el permiso de Drive de la cuenta invitada."""
    try:
        d = json.loads(_unb64(codigo[len(PREFIJO_DRIVE):]).decode("utf-8"))
    except Exception as e:                                       # noqa: BLE001
        raise CodigoInvalido("El código está incompleto o dañado") from e
    if not isinstance(d, dict) or d.get("v") != 2:
        raise CodigoInvalido("Este código es de otra versión de DJ hub")
    permitidas = {"v", "root_id", "nombre_biblioteca", "rol", "id_invitacion", "es_para_mi", "nombre"}
    if set(d) - permitidas:
        raise CodigoInvalido("El código trae datos que DJ hub no reconoce")
    if not (isinstance(d.get("root_id"), str) and ID_DRIVE.match(d["root_id"])) or not (
            isinstance(d.get("id_invitacion"), str) and ID_INVITACION.match(d["id_invitacion"])):
        raise CodigoInvalido("Al código le faltan datos")
    nb = d.get("nombre_biblioteca")
    if not isinstance(nb, str) or not 1 <= len(nb) <= 100 or any(ord(c) < 32 for c in nb):
        raise CodigoInvalido("Al código le faltan datos")
    if d.get("rol") not in ROLES:
        raise CodigoInvalido("El código trae un rol desconocido")
    if "es_para_mi" in d and not isinstance(d["es_para_mi"], bool):
        raise CodigoInvalido("Al código le faltan datos")
    if "nombre" in d and (not isinstance(d["nombre"], str) or len(d["nombre"]) > 60
                          or any(ord(c) < 32 for c in d["nombre"])):
        raise CodigoInvalido("Al código le faltan datos")
    return {**d, "backend": "drive", "miembro_id": d["id_invitacion"]}


def unirse(codigo: str, mi_nombre: str | None = None, *, sleep=time.sleep) -> dict:
    """Pega el código, escribe tu nombre y listo. Guarda la conexión (llaves cifradas con tu cuenta de Windows)
    tras comprobar el acceso leyendo `biblioteca.json`. -> conexión sin llaves. Después, `instancia().recargar()`."""
    d = decodificar_codigo(codigo)
    if d.get("backend") == "drive":
        raise CodigoInvalido("Esta invitación es de Google Drive: inicia sesión con Google para unirte")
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
def miembros_de(storage, con_correo: bool = False) -> list[dict]:
    """Miembros tal como están en la nube (sin datos secretos). `con_correo`: incluye el correo de Google (Drive)."""
    ids = sorted(o["key"][len("miembros/"):-len(".json")] for o in storage.list("miembros/")
                 if o["key"].endswith(".json"))

    def leer(i):
        m = storage.get_json(f"miembros/{i}.json") or {}
        r = {"id": i, "nombre": m.get("nombre") or "", "rol": m.get("rol", ""),
             "es_para_mi": bool(m.get("es_para_mi")), "es_creador": bool(m.get("es_creador")),
             "creado": m.get("creado"), "unido": m.get("unido"), "cambio_pendiente": bool(m.get("token_viejo"))}
        if con_correo and m.get("correo"):
            r["correo"] = m["correo"]
        return r
    with ThreadPoolExecutor(8) as ex:
        return list(ex.map(leer, ids))


def miembros(s, refrescar: bool = True) -> list[dict]:
    if not s.configurado:
        return []
    if refrescar or s._miembros is None:
        s._miembros = [{**m, "soy_yo": m["id"] == s.conn.get("miembro_id")}
                       for m in miembros_de(s.storage, con_correo=s.rol == "manager")]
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
    if s.conn.get("backend") == "drive":
        return _cambiar_rol_drive(s, mid, m, rol)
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
    if s.conn.get("backend") == "drive":
        return _revocar_drive(s, mid, m)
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
    if s.conn.get("backend") == "drive":
        return _adoptar_drive(s)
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


# ------------------------------------------------------------------------ Drive
# Aquí el acceso es un permiso de Drive sobre la carpeta de la biblioteca (reader para listener, writer para
# producer y manager), no una llave: el código `djhub2:` no lleva secretos. Cambiar un rol o revocar es inmediato
# (no hay período de gracia: `gracia_rol_dias` solo aplica a Cloudflare). En `miembros/<id>.json` quedan el
# `permission_id`, el correo y el rol; ese archivo lo puede leer cualquier miembro.
def _drive(s):
    st = s.storage
    if not isinstance(st, drive_mod.DriveStorage):
        raise RuntimeError("Esta biblioteca no está en Google Drive")
    return st.client, st.root_id


def _correo_valido(correo) -> str:
    c = str(correo or "").strip().lower()
    if len(c) > 254 or not CORREO.match(c):
        raise ValueError("Escribe el correo de Google de la persona")
    return c


def _permiso(accion: str, fn):
    """Ejecuta una llamada de permisos de Drive con mensajes cortos."""
    try:
        return fn()
    except drive_mod.SesionCaducada:
        raise
    except AccesoDenegado as e:
        raise PermissionError(f"Solo quien creó la biblioteca puede {accion}") from e
    except StorageError as e:
        if getattr(e, "status", None) == 400:
            raise ValueError("Google no aceptó ese correo: revisa que sea una cuenta de Google") from e
        raise


def invitar_drive(s, rol: str, correo: str | None, es_para_mi: bool = False, nombre: str | None = None) -> str:
    """Solo un manager. Da acceso a la carpeta al `correo` de Google y devuelve el código `djhub2:` para mandar.
    «Es para mí»: mismo nombre y rol que tú, sin permiso nuevo (tu cuenta ya tiene acceso: para tu otro PC)."""
    _exigir_manager(s)
    client, root = _drive(s)
    if es_para_mi:
        rol, nombre, correo = s.rol, s.mi_nombre, None
    else:
        if rol not in ROLES:
            raise ValueError("Rol no válido")
        correo = _correo_valido(correo)
        for m in miembros_de(s.storage, con_correo=True):
            if (m.get("correo") or "").lower() == correo:
                raise ValueError("Esa persona ya tiene acceso: cambia su rol en la lista de miembros")
    nombre = (nombre or "").strip()[:60] or None
    mid = uuid.uuid4().hex[:12]
    permiso = None if es_para_mi else _permiso("invitar", lambda: client.permiso_crear(root, correo, ROL_DRIVE[rol]))
    try:
        s.storage.put_json(f"miembros/{mid}.json", {
            "nombre": nombre or "", "rol": rol, "backend": "drive", "correo": correo or "",
            "permission_id": (permiso or {}).get("id"), "es_para_mi": bool(es_para_mi),
            "creado": sync.ahora(), "invitado_por": s.mi_nombre})
    except Exception:
        if permiso and permiso.get("id"):                         # no dejar un acceso suelto si no se pudo registrar
            try:
                client.permiso_eliminar(root, permiso["id"])
            except StorageError:
                pass
        raise
    codigo = {"v": 2, "root_id": root, "nombre_biblioteca": s.conn.get("nombre_biblioteca"), "rol": rol,
              "id_invitacion": mid}
    if es_para_mi:
        codigo.update(es_para_mi=True, nombre=nombre or "")
    s._miembros = None
    return PREFIJO_DRIVE + _b64(json.dumps(codigo, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def unirse_drive(codigo: str, mi_nombre: str | None, refresh_token: str, correo: str = "", *,
                 raw: dict | None = None, transport=None) -> dict:
    """Con el login de Google de quien se une: comprueba que su cuenta ve la carpeta (`files.get`), toma el rol de
    `miembros/<id>.json` (el del código puede estar viejo) y guarda la conexión. -> conexión sin credenciales."""
    d = decodificar_codigo(codigo)
    if d.get("backend") != "drive":
        raise CodigoInvalido("Este código no es de Google Drive")
    client = sync.cliente_drive(refresh_token, raw, None, transport)
    storage = drive_mod.DriveStorage(client, d["root_id"])
    try:
        storage.verificar_raiz()
    except drive_mod.SesionCaducada:
        raise
    except AccesoDenegado as e:
        raise CodigoInvalido("Esta cuenta de Google no tiene acceso a la biblioteca: "
                             "inicia sesión con el correo al que te invitaron") from e
    mid = d["miembro_id"]
    m = storage.get_json(f"miembros/{mid}.json")
    bib = storage.get_json("biblioteca.json")
    if m is None or bib is None:
        raise CodigoInvalido("Esta invitación ya no es válida")
    rol = m.get("rol") if m.get("rol") in ROLES else d["rol"]
    para_mi = bool(d.get("es_para_mi")) and bool(m.get("es_para_mi"))
    nombre = (m.get("nombre") if para_mi and m.get("nombre") else (mi_nombre or "")).strip()
    if not nombre:
        raise ValueError("Escribe tu nombre")
    if not para_mi and any(o["nombre"].casefold() == nombre.casefold()
                           for o in miembros_de(storage) if o["id"] != mid):
        raise NombreEnUso("Ese nombre ya lo usa otra persona de la biblioteca: elige otro")
    nombre_bib = bib.get("nombre") if isinstance(bib.get("nombre"), str) and bib.get("nombre") else d["nombre_biblioteca"]
    conn = {"v": 1, "backend": "drive", "nombre_biblioteca": nombre_bib, "mi_nombre": nombre, "rol": rol,
            "miembro_id": mid, "es_creador": False, "es_para_mi": para_mi, "root_id": d["root_id"],
            "credenciales": drive_mod.credenciales_drive(client._refresh, correo=correo)}
    sync.guardar_conexion(conn)
    try:                                                         # solo si el rol deja escribir (listener no puede)
        storage.put_json(f"miembros/{mid}.json", {**m, "nombre": nombre, "unido": sync.ahora()})
    except AccesoDenegado:
        pass
    return {k: v for k, v in conn.items() if k != "credenciales"}


def _cambiar_rol_drive(s, mid: str, m: dict, rol: str) -> dict:
    """Actualiza el permiso de Drive (si cambia entre lectura y escritura) y el rol en `miembros/<id>.json`."""
    if m.get("es_creador"):
        raise PermissionError("No se puede cambiar el rol de quien creó la biblioteca")
    if mid == s.conn.get("miembro_id"):
        raise PermissionError("No puedes cambiar tu propio rol")
    if m.get("rol") == rol:
        raise ValueError("Ya tiene ese rol")
    client, root = _drive(s)
    pid = m.get("permission_id")
    if pid and ROL_DRIVE.get(m.get("rol")) != ROL_DRIVE[rol]:
        _permiso("cambiar roles", lambda: client.permiso_actualizar(root, pid, ROL_DRIVE[rol]))
    s.storage.put_json(f"miembros/{mid}.json", {**m, "rol": rol, "cambio": sync.ahora()})
    s._miembros = None
    return {"id": mid, "rol": rol, "gracia_dias": 0}


def _revocar_drive(s, mid: str, m: dict):
    client, root = _drive(s)
    pid = m.get("permission_id")
    if pid:
        try:
            _permiso("revocar", lambda: client.permiso_eliminar(root, pid))
        except drive_mod.NoEncontrado:                           # el permiso ya no existe: nada más que borrar
            pass
    s.storage.delete(f"miembros/{mid}.json")
    s.storage.delete(f"miembros/{mid}.ack")
    s._miembros = None


def _adoptar_drive(s) -> bool:
    """Lado del miembro: si un manager le cambió el rol, lo toma de `miembros/<id>.json`. -> True si cambió."""
    m = s.storage.get_json(f"miembros/{s.conn['miembro_id']}.json")
    rol = (m or {}).get("rol")
    if rol not in ROLES or rol == s.conn.get("rol"):
        return False
    conn = {**(sync.cargar_conexion() or s.conn), "rol": rol}
    sync.guardar_conexion(conn)
    s.conn, s.error = conn, None
    return True
