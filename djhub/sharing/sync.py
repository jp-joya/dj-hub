"""Motor de Sharing: crear la biblioteca, comparar, subir, bajar, descartar y vigilar.

No depende de la interfaz: el servidor solo llama a `instancia()` y lee `estado()` (serializable, sin red).

Nube (claves del almacenamiento):
    biblioteca.json                     nombre, creador, creada
    miembros/<id>.json                  nombre, rol, token_id, es_para_mi, creado
    canciones/<hash>.<ext>              el audio
    analisis/<hash>.json                análisis automático + artista, título, duración, carpeta, subido_por, subido
    usuarios/<nombre>/ediciones.json    (B4) ediciones manuales
    usuarios/<nombre>/descartadas.json  [hash]
    usuarios/<nombre>/organizacion.json {actualizado, canciones: {hash: {carpeta, artista, titulo, duracion}}}:
                                        cómo ordena sus carpetas esa persona (la escribe solo ella)

Archivos locales (todos parcheables por `config.config_path()` y `config.data_dir()`):
    config/sharing.json                 conexión (las llaves van cifradas con DPAPI)
    data/sharing_estado.json            cola de subida, pausa y descartadas
    data/sharing_index.json             hashes de las canciones locales
    data/sharing_nube.json              copia local del catálogo de la nube
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import shutil
import threading
import time
import unicodedata
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait
from pathlib import Path

from djhub import config as hubcfg
from djhub.sharing import cloudflare as cf_mod
from djhub.sharing import drive as drive_mod
from djhub.sharing import secrets as sec
from djhub.sharing import vdj_config
from djhub.sharing.index import Index, sha256_file
from djhub.sharing.storage import AccesoDenegado, LocalStorage, R2Storage, Storage


def _dlog(msg: str):
    """El motivo real de un fallo va a debug.log (en pantalla queda un texto corto)."""
    try:
        from djhub.core import notify
        notify.dlog(msg[:600])
    except Exception:                                             # noqa: BLE001
        pass


# campos del análisis automático que viajan (los mismos que el paquete: exporters.export_pack)
CAMPOS = ("duracion", "bpm", "grid", "aviso", "compases", "secciones", "cues", "features", "genero", "energia", "key",
          "version")
AUDIO_EXT = {".mp3", ".m4a", ".aac", ".opus", ".ogg", ".flac", ".wav", ".aiff", ".aif"}
AJUSTES = {
    "backend": "r2",              # "local" (carpeta, solo desarrollo), "r2" o "drive"
    "excluir": ["Propias"],       # carpetas que no se suben
    "privadas": ["Propias"],      # carpetas que tampoco aparecen en tu organización publicada
    "auto_compartir": True,       # lo que termina de procesarse se sube solo
    "auto_bajar": False,          # baja solo lo nuevo de la nube
    "cada_min": 60,               # cada cuánto revisa la nube el vigilante
    "ver_sugerencias": False,     # ver ediciones de otros como sugerencia
    "gracia_rol_dias": 7,         # días que sigue vivo el acceso viejo tras cambiar un rol
}
SESION_CADUCADA = "Tu sesión de Google caducó: vuelve a iniciar sesión"
ROLES_QUE_SUBEN = ("producer", "manager")
LIMITE_GRATIS = 10 * 10 ** 9
USD_POR_100GB = 1.5
SUBIDA_HILOS = 6                  # arranque para Drive (escala hasta 8 y frena hasta 2 ante 429)
SUBIDA_HILOS_MIN = 2
SUBIDA_HILOS_MAX = 8              # techo para Drive y concurrencia directa para R2/local
BAJADA_HILOS = 10
CATALOGO_HILOS = 12
GUARDAR_CADA_N = 8
GUARDAR_CADA_S = 2.0
CACHE_LOTE = 24
SIN_CARPETA = "Sin clasificar"


# ------------------------------------------------------------------ utilidades
def ahora() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def limpiar_nombre(s: str, defecto: str = "Sin título") -> str:
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(s or "")).strip(" .")
    return s[:150].strip(" .") or defecto


def _carpeta_segura(c) -> str:
    """Nombre de carpeta de género que viene de la nube (no es de fiar): sin separadores y nunca una carpeta técnica."""
    c = limpiar_nombre(c if isinstance(c, str) else "", SIN_CARPETA)
    return SIN_CARPETA if c.startswith(("_", ".")) else c


def es_repetida(a: dict, b: dict, tol: float = 2) -> bool:
    """Misma regla que `organizer.is_dup`, pero con la tolerancia como parámetro (no usa la config global).
    `a` y `b` salen de `organizer.make_entry(artista, título, duración)`."""
    if a["core"] != b["core"] or a["ver"] != b["ver"]:
        return False
    if abs(a["dur"] - b["dur"]) > tol:
        return False
    return not (a["artists"] and b["artists"] and not (a["artists"] & b["artists"]))


def _entrada(artista, titulo, dur):
    from djhub.core import organizer as om
    return om.make_entry(artista or "", titulo or "", dur or 0)


class _Pool:
    """Entradas de «repetida» agrupadas por título limpio, para no comparar todo contra todo."""

    def __init__(self, tol):
        self.tol, self.por_core = tol, {}

    def add(self, entrada, dato):
        self.por_core.setdefault(entrada["core"], []).append((entrada, dato))

    def buscar(self, entrada):
        for e, d in self.por_core.get(entrada["core"], ()):
            if es_repetida(entrada, e, self.tol):
                return d
        return None


def _split_name(p: Path):
    s = p.stem
    if " - " in s:
        a, t = s.split(" - ", 1)
        return a.strip(), t.strip()
    return "", s.strip()


# ---------------------------------------------------------------- conexión
def conn_path() -> Path:
    return hubcfg.config_path().parent / "sharing.json"


def cargar_conexion() -> dict | None:
    p = conn_path()
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text("utf-8"))
    except (OSError, ValueError):
        return None


def guardar_conexion(conn: dict):
    p = conn_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(conn, ensure_ascii=False, indent=2), "utf-8")
    hubcfg.reemplazar(tmp, p)


def credenciales(conn: dict) -> dict:
    """Llaves de la conexión, ya descifradas: {key, secret, admin_token?, token_id?}."""
    return sec.unprotect_json(conn["credenciales"]) if conn.get("credenciales") else {}


def codigo_error(texto: str | None) -> str | None:
    """Código estable para el texto de `Sharing.error` (la interfaz no debe depender del texto)."""
    if not texto:
        return None
    for prefijo, codigo in ((SESION_CADUCADA, "drive_sesion_caducada"), ("Tu acceso fue revocado", "acceso_revocado"),
                            ("Falta configurar Google Drive", "drive_sin_configurar"),
                            ("No pude leer las llaves", "llaves_ilegibles"), ("La subida se detuvo", "subida_detenida"),
                            ("No pude revisar la nube", "revision_fallida")):
        if texto.startswith(prefijo):
            return codigo
    return "error"


class DriveNoConfigurado(RuntimeError):
    """Falta `sharing.drive.client_id` en la config."""


def drive_config(raw: dict | None = None) -> tuple[str, str]:
    """(client_id, client_secret) de `sharing.drive` en la config (con respaldo en `config.example.json`
    para instalaciones actualizadas que todavía no tenían esa clave)."""
    raw = raw if raw is not None else (hubcfg.load_raw({}) or {})
    d = (raw.get("sharing") or {}).get("drive") or {}
    cid, secreto = str(d.get("client_id") or "").strip(), str(d.get("client_secret") or "").strip()
    if not cid and not os.environ.get("DJHUB_DATA"):
        ex = (hubcfg.example().get("sharing") or {}).get("drive") or {}
        cid, secreto = str(ex.get("client_id") or "").strip(), str(ex.get("client_secret") or "").strip()
    if not cid:
        raise DriveNoConfigurado("Falta configurar Google Drive en DJ hub")
    return cid, secreto


def _guardar_refresh(root_id: str):
    """`al_renovar` del cliente: si Google rota el refresh token, lo deja (cifrado) en la conexión guardada."""
    def guardar(nuevo: str):
        conn = cargar_conexion()
        if not conn or conn.get("backend") != "drive" or conn.get("root_id") != root_id:
            return
        c = credenciales(conn)
        c["refresh_token"] = nuevo
        conn["credenciales"] = sec.protect_json(c)
        guardar_conexion(conn)
    return guardar


def cliente_drive(refresh_token: str, raw: dict | None = None, root_id: str | None = None, transport=None):
    cid, secreto = drive_config(raw)
    return drive_mod.DriveClient(cid, secreto, refresh_token, transport=transport,
                                 al_renovar=_guardar_refresh(root_id) if root_id else None)


def storage_de(conn: dict, raw: dict | None = None, transport=None) -> Storage:
    if conn.get("backend") == "local":
        return LocalStorage(conn["local_dir"], credenciales(conn).get("key"))
    c = credenciales(conn)
    if conn.get("backend") == "drive":
        return drive_mod.DriveStorage(cliente_drive(c["refresh_token"], raw, conn["root_id"], transport),
                                      conn["root_id"])
    return R2Storage(conn["endpoint"], c["key"], c["secret"], conn["bucket"])


def _slug(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:30].strip("-") or "biblioteca"


def _conn_base(nombre_bib, mi_nombre, rol, **extra):
    return {"v": 1, "nombre_biblioteca": nombre_bib, "mi_nombre": mi_nombre, "rol": rol,
            "miembro_id": uuid.uuid4().hex[:12], **extra}


def _crear_nube(storage: Storage, conn: dict, token_id=None, **extra):
    storage.put_json("biblioteca.json", {"nombre": conn["nombre_biblioteca"], "creador": conn["mi_nombre"],
                                         "creada": ahora()})
    storage.put_json(f"miembros/{conn['miembro_id']}.json",
                     {"nombre": conn["mi_nombre"], "rol": conn["rol"], "token_id": token_id, "es_para_mi": False,
                      "es_creador": True, "creado": ahora(), **extra})


def crear_biblioteca(token: str, nombre_bib: str, mi_nombre: str, *, cf=None, cuenta: str | None = None,
                     storage_factory=None, sleep=time.sleep, log=print) -> dict:
    """Paso 2 del asistente: con el token de API crea el bucket y un acceso de escritura limitado a él, deja los
    archivos base en la nube y guarda la conexión (llaves cifradas). -> conexión (sin las llaves).
    `cf` y `storage_factory(endpoint, key, secret, bucket)` se inyectan en las pruebas."""
    cf = cf or cf_mod.Cloudflare(token)
    cf.verify()
    cuentas = cf.accounts()
    if not cuentas:
        raise cf_mod.CloudflareError("El token no ve ninguna cuenta de Cloudflare")
    acc = cuenta or cuentas[0]["id"]
    bucket = f"djhub-{_slug(nombre_bib)}-{uuid.uuid4().hex[:6]}"
    log(f"Creando el bucket {bucket}")
    cf.create_bucket(acc, bucket)
    t = cf.create_bucket_token(acc, bucket, True, f"DJ hub {bucket}")
    key, secret = cf_mod.s3_creds(t["id"], t["value"])
    ep = cf_mod.endpoint(acc)
    storage = (storage_factory or R2Storage)(ep, key, secret, bucket)
    conn = _conn_base(nombre_bib, mi_nombre, "manager", backend="r2", es_creador=True, cuenta=acc, bucket=bucket,
                      endpoint=ep)
    cf_mod.esperar_listo(lambda: _crear_nube(storage, conn, t["id"]), sleep=sleep)
    conn["credenciales"] = sec.protect_json({"key": key, "secret": secret, "admin_token": token,
                                             "token_id": t["id"], "tipo_token": cf.tipo})
    guardar_conexion(conn)
    return {k: v for k, v in conn.items() if k != "credenciales"}


def crear_biblioteca_drive(nombre_bib: str, mi_nombre: str, refresh_token: str, correo: str = "", *,
                           raw: dict | None = None, transport=None) -> dict:
    """Con el login de Google ya hecho: crea la carpeta «DJ hub - <nombre>» en el Drive de quien crea, deja los
    archivos base y guarda la conexión (el refresh token va cifrado). -> conexión sin credenciales."""
    client = cliente_drive(refresh_token, raw, None, transport)
    carpeta = client.crear_carpeta(f"DJ hub - {limpiar_nombre(nombre_bib, 'Biblioteca')}", "root")["id"]
    storage = drive_mod.DriveStorage(client, carpeta)
    conn = _conn_base(nombre_bib, mi_nombre, "manager", backend="drive", es_creador=True, root_id=carpeta)
    _crear_nube(storage, conn, correo=correo)
    # si Google rotó el refresh token durante estas llamadas, se guarda el vigente
    conn["credenciales"] = drive_mod.credenciales_drive(client._refresh, correo=correo)
    guardar_conexion(conn)
    return {k: v for k, v in conn.items() if k != "credenciales"}


def reconectar_drive(refresh_token: str, correo: str = "", *, raw: dict | None = None, transport=None) -> dict:
    """Tras volver a iniciar sesión (el permiso de Google caducó): comprueba que la cuenta sigue viendo la carpeta
    y reemplaza las credenciales guardadas. -> conexión sin credenciales."""
    conn = cargar_conexion()
    if not conn or conn.get("backend") != "drive":
        raise RuntimeError("Esta biblioteca no está en Google Drive")
    client = cliente_drive(refresh_token, raw, None, transport)
    try:
        drive_mod.DriveStorage(client, conn["root_id"]).verificar_raiz()
    except AccesoDenegado as e:
        raise AccesoDenegado("Esa cuenta de Google no tiene acceso a esta biblioteca") from e
    conn["credenciales"] = drive_mod.credenciales_drive(client._refresh, correo=correo)
    guardar_conexion(conn)
    return {k: v for k, v in conn.items() if k != "credenciales"}


def crear_biblioteca_local(carpeta, nombre_bib: str, mi_nombre: str) -> dict:
    """Modo de desarrollo (`sharing.backend: local`): la «nube» es una carpeta."""
    conn = _conn_base(nombre_bib, mi_nombre, "manager", backend="local", es_creador=True, local_dir=str(carpeta))
    _crear_nube(LocalStorage(carpeta), conn)
    guardar_conexion(conn)
    return dict(conn)


# ------------------------------------------------------------------ el motor
class Sharing:
    def __init__(self, raw: dict | None = None, conn: dict | None = None, storage: Storage | None = None,
                 aviso=None, sleep=time.sleep, espera_reintento: float = 3.0, log=print):
        self._raw = raw
        self.conn = conn if conn is not None else cargar_conexion()
        self.storage = storage
        self.aviso = aviso or self._toast
        self.sleep, self.espera, self.log = sleep, espera_reintento, log
        self.lock = threading.RLock()
        d = hubcfg.data_dir()
        self._p_estado, self._p_nube = d / "sharing_estado.json", d / "sharing_nube.json"
        self.index = Index(d / "sharing_index.json")
        self.est = self._leer_estado()
        self._activa = False                       # hilo de subida en marcha
        self._en_curso: dict[str, dict] = {}       # ruta -> {"nombre","bytes","tam"} de las canciones subiendo ahora
        self._bajada = None
        self._sincronia = None                     # {"total","hechas","actual"} mientras mueve en «Sincronizar»
        self._nube: dict | None = None             # {"meta": {hash: meta}, "espacio": n}
        self._avisado = -1
        self._vigilante = None
        self.error: str | None = None
        self.cf_factory = None                     # pruebas: () -> objeto como Cloudflare
        self._miembros: list | None = None         # última lista de miembros (solo managers)
        self.n_sugerencias = 0
        self.ultimo: dict | None = None            # resumen de la última comparación
        if self.conn and self.storage is None:
            try:
                self.storage = storage_de(self.conn, self.raw)
            except DriveNoConfigurado as e:
                self.error = str(e)
            except Exception as e:                 # noqa: BLE001 (llaves ilegibles: otra cuenta de Windows, etc.)
                self.error = f"No pude leer las llaves de Sharing: {e}"

    # ------------------------------------------------------------ configuración
    @property
    def raw(self) -> dict:
        return self._raw if self._raw is not None else (hubcfg.load_raw({}) or {})

    def ajustes(self) -> dict:
        propios = {k: v for k, v in (self.raw.get("sharing") or {}).items() if k != "drive"}   # `drive` lleva el client_secret
        return {**AJUSTES, **propios}

    def set_ajuste(self, clave: str, valor):
        if clave not in AJUSTES:
            raise KeyError(clave)
        if self._raw is not None:
            self._raw.setdefault("sharing", {})[clave] = valor
        else:
            raw = hubcfg.load_raw({}) or {}
            raw.setdefault("sharing", {})[clave] = valor
            hubcfg.save_raw(raw)

    @property
    def configurado(self) -> bool:
        return bool(self.conn and self.storage)

    @property
    def rol(self) -> str:
        return (self.conn or {}).get("rol", "listener")

    @property
    def mi_nombre(self) -> str:
        return (self.conn or {}).get("mi_nombre", "")

    def puede_subir(self) -> bool:
        return self.rol in ROLES_QUE_SUBEN

    # ------------------------------------------------- invitaciones y ediciones
    def invitar(self, rol: str, es_para_mi: bool = False, nombre: str | None = None, correo: str | None = None) -> str:
        from djhub.sharing import invites
        if (self.conn or {}).get("backend") == "drive":
            return invites.invitar_drive(self, rol, correo, es_para_mi, nombre)
        return invites.invitar(self, rol, es_para_mi, nombre)

    def miembros(self, refrescar: bool = True) -> list:
        from djhub.sharing import invites
        return invites.miembros(self, refrescar)

    def cambiar_rol(self, miembro_id: str, rol: str) -> dict:
        from djhub.sharing import invites
        return invites.cambiar_rol(self, miembro_id, rol)

    def revocar(self, miembro_id: str):
        from djhub.sharing import invites
        return invites.revocar(self, miembro_id)

    def adoptar_credenciales(self) -> bool:
        from djhub.sharing import invites
        return invites.adoptar(self)

    def procesar_cambios_de_rol(self) -> list:
        from djhub.sharing import invites
        return invites.procesar_cambios(self)

    def subir_ediciones(self) -> int:
        from djhub.sharing import edits
        return edits.subir(self)

    def aplicar_mis_ediciones(self) -> int:
        from djhub.sharing import edits
        return edits.aplicar_mias(self)

    def sugerencias(self, ruta=None, hash=None) -> list:
        from djhub.sharing import edits
        return edits.sugerencias(self, ruta, hash)

    def usar_la_suya(self, hash: str, autor: str, campos=None) -> list:
        from djhub.sharing import edits
        return edits.usar_la_suya(self, hash, autor, campos)

    def recargar(self):
        """Vuelve a leer la conexión (después de crear la biblioteca o de unirse)."""
        self.conn = cargar_conexion()
        self.storage = storage_de(self.conn, self.raw) if self.conn else None
        self.error, self._nube = None, None

    def _exigir(self):
        if not self.configurado:
            raise RuntimeError("Sharing no está configurado")

    def _tol(self) -> float:
        return float(self.raw.get("dup_tolerance_s", 2))

    def _root(self) -> Path:
        return Path(self.raw["music_root"])

    def _toast(self, titulo, cuerpo):
        try:
            from djhub.core import notify
            if not notify.is_focused():                 # como los demás avisos: solo con la ventana en segundo plano
                notify.run_toast(titulo, cuerpo)
        except Exception:                          # noqa: BLE001 (un aviso nunca debe romper el motor)
            pass

    # ------------------------------------------------------------------ estado
    def _leer_estado(self) -> dict:
        base = {"pendientes": [], "total": 0, "hechos": 0, "bytes_total": 0, "bytes_hechos": 0, "errores": {},
                "pausado": False, "descartadas": []}
        try:
            if self._p_estado.exists():
                base.update(json.loads(self._p_estado.read_text("utf-8")))
        except (OSError, ValueError):
            pass
        return base

    def _guardar(self):
        with self.lock:
            tmp = self._p_estado.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.est, ensure_ascii=False), "utf-8")
            hubcfg.reemplazar(tmp, self._p_estado)

    def _correo(self) -> str | None:
        """Correo de la cuenta de Google conectada (solo Drive). Nunca devuelve el refresh token."""
        if (self.conn or {}).get("backend") != "drive":
            return None
        try:
            return credenciales(self.conn).get("correo") or None
        except Exception:                                          # noqa: BLE001 (llaves ilegibles)
            return None

    def estado(self) -> dict:
        """Para `get_state` del servidor: serializable y sin tocar la red."""
        with self.lock:
            e = self.est
            en_curso = list(self._en_curso.values())
            sub = {"activa": self._activa, "pausado": e["pausado"], "total": e["total"], "hechos": e["hechos"],
                   "errores": len(e["errores"]), "restantes": len(e["pendientes"]), "bytes_total": e["bytes_total"],
                   "bytes_hechos": e["bytes_hechos"] + sum(x["bytes"] for x in en_curso),
                   "actual": dict(en_curso[0]) if en_curso else None,
                   "procesadas": e["hechos"] + len(e["errores"])}
            return {"configurado": self.configurado, "biblioteca": (self.conn or {}).get("nombre_biblioteca"),
                    "mi_nombre": self.mi_nombre, "rol": self.rol if self.conn else None,
                    "backend": (self.conn or {}).get("backend"), "es_creador": bool((self.conn or {}).get("es_creador")),
                    "error": self.error, "error_codigo": codigo_error(self.error), "correo": self._correo(),
                    "subida": sub, "bajada": dict(self._bajada) if self._bajada else None,
                    "sincronia": dict(self._sincronia) if self._sincronia else None,
                    "ajustes": self.ajustes(), "resumen": self.ultimo, "cifrado_real": sec.cifrado_real(),
                    "puede_invitar": self.rol == "manager" and self.configurado,
                    "miembros": self._miembros if self.rol == "manager" else None,
                    "sugerencias": self.n_sugerencias}

    # --------------------------------------------------------------- elegibles
    def _carpeta_elegible(self, p: Path, v: dict, excluir=None) -> str | None:
        """Carpeta de género si la canción se puede compartir; None si no (fuera de la biblioteca, carpeta técnica
        o excluida, sin analizar). Las Faltantes no son archivos: nunca llegan hasta aquí."""
        if p.suffix.lower() not in AUDIO_EXT or not (v.get("bpm") or v.get("cues")):
            return None
        try:
            rel = p.relative_to(self._root())
        except ValueError:
            return None
        dirs = rel.parts[:-1]
        if any(x.startswith(("_", ".")) for x in dirs):
            return None
        carpeta = dirs[0] if dirs else SIN_CARPETA
        ex = {x.casefold() for x in (self.ajustes()["excluir"] if excluir is None else excluir)}
        return None if carpeta.casefold() in ex else carpeta

    def _locales(self, excluir=None, con_hash=True) -> list[dict]:
        from djhub.analyzer import cache
        out = []
        for k, v in cache.load().items():
            p = Path(k)
            carpeta = self._carpeta_elegible(p, v, excluir)
            if carpeta is None or not p.is_file():
                continue
            a, t = _split_name(p)
            item = {"ruta": str(p), "artista": a, "titulo": t, "carpeta": carpeta, "bpm": v.get("bpm"),
                    "energia": v.get("energia"), "duracion": v.get("duracion") or 0, "size": p.stat().st_size}
            if con_hash:
                try:
                    item["hash"] = self.index.hash_of(p)
                except OSError:
                    continue
            out.append(item)
        if con_hash:
            self.index.save()
        return out

    def _que_falta(self, excluir, refrescar: bool = False) -> list[dict]:
        """Elegibles con esas carpetas que todavía no están en la nube (por hash) ni en la cola de subida.
        Sin `refrescar` usa la copia local del catálogo (la actualiza «comparar» y el vigilante)."""
        nube = self.catalogo_nube(refrescar=refrescar)
        with self.lock:
            ya = {os.path.normcase(x) for x in self.est["pendientes"]}
        out = []
        for i in self._locales(excluir):
            if i["hash"] not in nube and os.path.normcase(i["ruta"]) not in ya:
                out.append(i)
        return out

    def resumen_subida(self, excluir=None, solo_faltan: bool = False, refrescar: bool = False) -> dict:
        """Cuánto se subiría y si cabe en el plan gratis (paso 3 del asistente y «Carpetas que se suben»).
        Con `solo_faltan` cuenta solo lo que no está ya en la nube (`refrescar`: catálogo de la nube al día, con red)."""
        items = self._que_falta(excluir, refrescar) if solo_faltan else self._locales(excluir, con_hash=False)
        total = sum(i["size"] for i in items)
        carp: dict = {}
        for i in items:
            c = carp.setdefault(i["carpeta"], {"canciones": 0, "bytes": 0})
            c["canciones"] += 1
            c["bytes"] += i["size"]
        extra = max(0, total - LIMITE_GRATIS)
        return {"canciones": len(items), "bytes": total, "cabe_gratis": total <= LIMITE_GRATIS,
                "costo_mensual_usd": round(extra / (100 * 10 ** 9) * USD_POR_100GB, 2), "por_carpeta": carp}

    # ------------------------------------------------------- catálogo de la nube
    def _leer_nube(self):
        if self._nube is None:
            try:
                self._nube = json.loads(self._p_nube.read_text("utf-8")) if self._p_nube.exists() else {}
            except (OSError, ValueError):
                self._nube = {}
            self._nube.setdefault("meta", {})
            self._nube.setdefault("espacio", 0)
        return self._nube

    def catalogo_nube(self, refrescar: bool = True) -> dict:
        """{hash: meta} de lo que hay en la nube. Solo descarga los análisis nuevos (hay copia local)."""
        self._exigir()
        nube = self._leer_nube()
        if not refrescar:
            return nube["meta"]
        canciones = {}
        for o in self.storage.list("canciones/"):
            h, _, ext = o["key"].split("/", 1)[1].partition(".")
            canciones[h] = {"ext": "." + ext if ext else "", "size": o["size"]}
        analisis = {o["key"].split("/", 1)[1].removesuffix(".json"): o["size"]
                    for o in self.storage.list("analisis/") if o["key"].endswith(".json")}
        meta = nube["meta"]
        for h in list(meta):
            if h not in canciones or h not in analisis:
                del meta[h]
        faltan = [h for h in analisis if h in canciones and h not in meta]

        def traer(h):
            return h, self.storage.get_json(f"analisis/{h}.json")
        if faltan:
            with ThreadPoolExecutor(CATALOGO_HILOS) as ex:
                for h, m in ex.map(traer, faltan):
                    if m:
                        meta[h] = m
        for h, m in meta.items():
            m["hash"] = h
            m["ext"], m["size"] = canciones[h]["ext"], canciones[h]["size"]
        nube["espacio"] = sum(c["size"] for c in canciones.values()) + sum(analisis.values())
        tmp = self._p_nube.with_suffix(".tmp")
        tmp.write_text(json.dumps(nube, ensure_ascii=False), "utf-8")
        hubcfg.reemplazar(tmp, self._p_nube)
        return meta

    # ------------------------------------------------------------- descartadas
    def descartadas(self, refrescar: bool = True) -> set:
        """Unión de lo descartado aquí y en la nube. Local primero: un *listener* no puede escribir en la nube."""
        d = set(self.est["descartadas"])
        if refrescar and self.configurado and self.mi_nombre:
            try:
                d |= set(self.storage.get_json(f"usuarios/{limpiar_nombre(self.mi_nombre)}/descartadas.json") or [])
            except AccesoDenegado:
                pass
        return d

    def descartar(self, hashes) -> int:
        """No vuelven a aparecer en «Para bajar». Se guardan aquí y, si el rol deja escribir, también en la nube
        (así sirven en tus otros PCs). Nunca toca los archivos."""
        self._exigir()
        nuevos = set(hashes)
        with self.lock:
            self.est["descartadas"] = sorted(set(self.est["descartadas"]) | nuevos)
            self._guardar()
        try:
            self.storage.put_json(f"usuarios/{limpiar_nombre(self.mi_nombre)}/descartadas.json",
                                  sorted(self.descartadas()))
        except AccesoDenegado:
            pass
        return len(nuevos)

    # ---------------------------------------------------------------- comparar
    def comparar(self, refrescar: bool = True) -> dict:
        """Local contra nube. Coincide por hash y, si no, por repetida pura (título, versión y duración):
        escribir tags cambia el hash. -> {contadores, espacio_bytes, por_genero, para_bajar, solo_local, en_ambos}"""
        self._exigir()
        nube = self.catalogo_nube(refrescar)
        desc = self.descartadas(refrescar)
        locales = self._locales(excluir=[])                 # «¿ya la tengo?» mira toda la biblioteca, también lo que no se sube
        no_sube = {x.casefold() for x in self.ajustes()["excluir"]}
        tol = self._tol()
        por_hash = {i["hash"]: i for i in locales}
        pl, pn = _Pool(tol), _Pool(tol)
        for i in locales:
            pl.add(_entrada(i["artista"], i["titulo"], i["duracion"]), i)
        for h, m in nube.items():
            pn.add(_entrada(m.get("artista"), m.get("titulo"), m.get("duracion")), m)

        def fila_nube(m, estado, ruta=None):
            return {"hash": m["hash"], "artista": m.get("artista", ""), "titulo": m.get("titulo", ""),
                    "carpeta": m.get("carpeta") or SIN_CARPETA, "bpm": m.get("bpm"), "energia": m.get("energia"),
                    "subido_por": m.get("subido_por", ""), "size": m.get("size", 0), "estado": estado, "ruta": ruta}

        para_bajar, en_ambos, solo_local, ocultas = [], [], [], 0
        cubiertas = set()
        for h, m in nube.items():
            loc = por_hash.get(h) or pl.buscar(_entrada(m.get("artista"), m.get("titulo"), m.get("duracion")))
            if loc:
                en_ambos.append(fila_nube(m, "ambos", loc["ruta"]))
                cubiertas.add(loc["ruta"])
            elif h in desc:
                ocultas += 1
            else:
                para_bajar.append(fila_nube(m, "para_bajar"))
        for i in locales:
            if i["carpeta"].casefold() in no_sube:
                continue
            if i["hash"] in nube or pn.buscar(_entrada(i["artista"], i["titulo"], i["duracion"])):
                continue
            solo_local.append({"hash": i["hash"], "artista": i["artista"], "titulo": i["titulo"],
                               "carpeta": i["carpeta"], "bpm": i["bpm"], "energia": i["energia"], "size": i["size"],
                               "subido_por": self.mi_nombre, "estado": "solo_local", "ruta": i["ruta"]})
        generos: dict = {}
        for clave, filas in (("para_bajar", para_bajar), ("en_ambos", en_ambos), ("solo_local", solo_local)):
            for f in filas:
                g = generos.setdefault(f["carpeta"], {"nube": 0, "para_bajar": 0, "en_ambos": 0, "solo_local": 0})
                g[clave] += 1
                if clave != "solo_local":
                    g["nube"] += 1
        res = {"contadores": {"nube": len(nube), "en_ambos": len(en_ambos), "para_bajar": len(para_bajar),
                              "solo_local": len(solo_local), "descartadas": ocultas},
               "espacio_bytes": self._leer_nube()["espacio"], "limite_bytes": None if (self.conn or {}).get("backend") == "drive" else LIMITE_GRATIS,
               "por_genero": generos, "actualizado": ahora(),
               "para_bajar": para_bajar, "solo_local": solo_local, "en_ambos": en_ambos}
        self.ultimo = {k: res[k] for k in ("contadores", "espacio_bytes", "limite_bytes", "por_genero", "actualizado")}
        return res

    # ------------------------------------------------------------------ subir
    def encolar_subida(self, rutas, iniciar: bool = True) -> int:
        """Agrega canciones a la cola de subida (las que no se pueden compartir se ignoran). -> cuántas entraron.
        Es el gancho del compartir automático y de «Subir» en el panel."""
        if not self.configurado or not self.puede_subir():
            return 0
        from djhub.analyzer import cache
        c = cache.load()
        norm = {os.path.normcase(k): v for k, v in c.items()}
        n = 0
        with self.lock:
            ya = {os.path.normcase(x) for x in self.est["pendientes"]}
            for r in rutas:
                p = Path(r)
                v = norm.get(os.path.normcase(str(p)))
                k = os.path.normcase(str(p))
                if v is None or k in ya or not p.is_file() or self._carpeta_elegible(p, v) is None:
                    continue
                self.est["pendientes"].append(str(p))
                self.est["total"] += 1
                self.est["bytes_total"] += p.stat().st_size
                self.est["errores"].pop(str(p), None)
                ya.add(k)
                n += 1
            if n:
                self._guardar()
        if n and iniciar and not self.est["pausado"]:
            self.iniciar_subida()
        return n

    def encolar_subida_auto(self, rutas) -> int:
        """Igual, pero respeta el interruptor «Compartir automáticamente»."""
        return self.encolar_subida(rutas) if self.ajustes()["auto_compartir"] else 0

    def al_mover(self, pares) -> int:
        """Canciones movidas por DJ hub (ruta vieja, ruta nueva): las que pasan de una carpeta que no se sube a una
        que sí se encolan como el compartir automático. Entre dos carpetas que ya se suben no se hace nada."""
        if not self.configurado or not self.ajustes()["auto_compartir"]:
            return 0
        from djhub.analyzer import cache
        c = cache.load()
        norm = {os.path.normcase(k): v for k, v in c.items()}
        nuevas = []
        for old, new in pares:
            old, new = Path(old), Path(new)
            if os.path.normcase(str(old)) == os.path.normcase(str(new)):
                continue
            v = norm.get(os.path.normcase(str(new)))
            if v is None:
                continue
            if self._carpeta_elegible(new, v) is not None and self._carpeta_elegible(old, v) is None:
                nuevas.append(str(new))
        return self.encolar_subida(nuevas) if nuevas else 0

    def encolar_biblioteca(self, excluir=None) -> int:
        """Primera subida: toda la biblioteca elegible. `excluir` (carpetas) se guarda como ajuste."""
        if excluir is not None:
            self.set_ajuste("excluir", list(excluir))
        return self.encolar_subida([i["ruta"] for i in self._locales(con_hash=False)])

    def cambiar_carpetas(self, excluir) -> int:
        """Guarda las carpetas que no se suben y encola lo que falta de las elegidas. No borra nada de la nube.
        -> cuántas canciones entraron a la cola."""
        if not self.puede_subir():
            raise PermissionError("Tu rol solo permite escuchar: no puedes subir canciones")
        excluir = [str(x) for x in excluir]
        faltan = self._que_falta(excluir, refrescar=True) if self.configurado else []     # al guardar, la nube al día
        self.set_ajuste("excluir", excluir)
        return self.encolar_subida([i["ruta"] for i in faltan]) if faltan else 0

    def pausar(self):
        with self.lock:
            self.est["pausado"] = True
            self._guardar()

    def reanudar(self):
        with self.lock:
            self.est["pausado"] = False
            self._guardar()
        self.iniciar_subida()

    def reintentar_errores(self) -> int:
        with self.lock:
            rutas = list(self.est["errores"])
            self.est["errores"] = {}
        return self.encolar_subida(rutas)

    def retomar(self):
        """Al abrir la app: sigue la subida donde quedó (si no estaba en pausa)."""
        if self.configurado and self.est["pendientes"] and not self.est["pausado"]:
            self.iniciar_subida()

    def iniciar_subida(self):
        with self.lock:
            if self._activa or not self.configurado or not self.est["pendientes"] or self.est["pausado"]:
                return False
            self._activa = True
        self._hilo_subida = threading.Thread(target=self._subir_loop, daemon=True, name="djhub-sharing-subida")
        self._hilo_subida.start()
        return True

    def esperar_subida(self, timeout: float = 60):
        """Espera a que termine el hilo de subida (pruebas)."""
        fin = time.time() + timeout
        while self._activa and time.time() < fin:
            time.sleep(0.02)
        hilo = getattr(self, "_hilo_subida", None)         # también el cierre de la tanda (aviso y organización)
        if hilo is not None and hilo is not threading.current_thread():
            hilo.join(max(0.0, fin - time.time()))
        return not self._activa and not (hilo is not None and hilo.is_alive())

    def _meta_subida(self, p: Path, v: dict, h: str, carpeta: str) -> dict:
        a, t = _split_name(p)
        # lo editado a mano también va como base (no hay otro valor guardado: la edición pisa al automático);
        # además queda a tu nombre en ediciones.json
        meta = {k: v[k] for k in CAMPOS if k in v}
        meta.update(hash=h, artista=a, titulo=t, duracion=v.get("duracion") or 0, carpeta=carpeta,
                    ext=p.suffix.lower(), size=p.stat().st_size, subido_por=self.mi_nombre, subido=ahora())
        return meta

    def _subir_una(self, ruta: str, v: dict | None, pool: _Pool, hashes: set, en_vuelo_h: set,
                   pool_lock: threading.Lock):
        """-> ('subida' | 'ya_estaba' | 'descartada', tamano_bytes)."""
        p = Path(ruta)
        carpeta = self._carpeta_elegible(p, v) if v is not None and p.is_file() else None
        if carpeta is None:
            return "descartada", 0
        h = self.index.hash_of(p)
        a, t = _split_name(p)
        dur = v.get("duracion") or 0
        with pool_lock:
            if h in hashes or h in en_vuelo_h or pool.buscar(_entrada(a, t, dur)):
                return "ya_estaba", 0
            en_vuelo_h.add(h)
        tam = p.stat().st_size
        with self.lock:
            self._en_curso[ruta] = {"nombre": p.stem, "bytes": 0, "tam": tam}

        def prog(n: int):
            with self.lock:
                act = self._en_curso.get(ruta)
                if act is not None:
                    act["bytes"] = min(tam, act["bytes"] + n)

        try:
            self.storage.put_file(f"canciones/{h}{p.suffix.lower()}", p, prog)
            meta = self._meta_subida(p, v, h, carpeta)
            self.storage.put_json(f"analisis/{h}.json", meta)         # el análisis va al final: marca la canción completa
            with pool_lock:
                hashes.add(h)
                pool.add(_entrada(a, t, meta["duracion"]), meta)
            return "subida", tam
        finally:
            with pool_lock:
                en_vuelo_h.discard(h)
            with self.lock:
                self._en_curso.pop(ruta, None)

    def _subir_loop(self):
        terminada = False
        try:
            from djhub.analyzer import cache
            nube = self.catalogo_nube()
            hashes = set(nube)
            en_vuelo_h: set[str] = set()
            pool = _Pool(self._tol())
            for m in nube.values():
                pool.add(_entrada(m.get("artista"), m.get("titulo"), m.get("duracion")), m)
            cache_v = {os.path.normcase(k): v for k, v in cache.load().items()}
            pool_lock = threading.Lock()
            hechos_desde_guardar = 0
            cambios_sin_guardar = 0
            ultimo_guardado = time.monotonic()

            cliente_drive = self.storage.client if isinstance(self.storage, drive_mod.DriveStorage) else None
            hilos_max = SUBIDA_HILOS_MAX
            objetivo = SUBIDA_HILOS if cliente_drive is not None else SUBIDA_HILOS_MAX
            limites_vistos = cliente_drive.limites if cliente_drive is not None else 0
            racha_limpia = 0
            ultimo_freno = 0.0

            def trabajar(ruta: str):
                nonlocal cache_v
                clave = os.path.normcase(ruta)
                with pool_lock:
                    v = cache_v.get(clave)
                if v is None:
                    nuevo = {os.path.normcase(k): val for k, val in cache.load().items()}
                    with pool_lock:
                        cache_v = nuevo
                        v = cache_v.get(clave)
                resultado, tam, fallo = None, 0, None
                for intento in range(3):
                    try:
                        resultado, tam = self._subir_una(ruta, v, pool, hashes, en_vuelo_h, pool_lock)
                        break
                    except AccesoDenegado as e:
                        self.error = "Tu acceso fue revocado"
                        fallo, resultado = e, "pausa"
                        break
                    except Exception as e:                       # noqa: BLE001 (red, disco: se reintenta)
                        fallo = e
                        self.sleep(self.espera * (intento + 1))
                return resultado, tam, fallo

            activos: dict = {}
            en_vuelo: set[str] = set()
            with ThreadPoolExecutor(max_workers=hilos_max) as ex:
                while True:
                    with self.lock:
                        while not self.est["pausado"] and len(activos) < objetivo:
                            sig = next((r for r in self.est["pendientes"] if r not in en_vuelo), None)
                            if sig is None:
                                break
                            en_vuelo.add(sig)
                            activos[ex.submit(trabajar, sig)] = sig
                        if not activos:
                            terminada = not self.est["pendientes"]
                            self._activa = False
                            break
                    hechas, _ = wait(activos, return_when=FIRST_COMPLETED)
                    if cliente_drive is not None:
                        lim_ahora = cliente_drive.limites
                        if lim_ahora > limites_vistos:
                            limites_vistos = lim_ahora
                            objetivo = max(SUBIDA_HILOS_MIN, objetivo // 2)
                            racha_limpia = 0
                            ultimo_freno = time.monotonic()
                        else:
                            racha_limpia += len(hechas)
                            if (objetivo < hilos_max and racha_limpia >= 12
                                    and (time.monotonic() - ultimo_freno) >= 30.0):
                                objetivo += 1
                                racha_limpia = 0
                    for fut in hechas:
                        ruta = activos.pop(fut)
                        en_vuelo.discard(ruta)
                        resultado, tam, fallo = fut.result()
                        with self.lock:
                            if resultado == "pausa":
                                self.est["pausado"] = True
                            else:
                                if ruta in self.est["pendientes"]:
                                    self.est["pendientes"].remove(ruta)
                                if resultado is None:
                                    self.est["errores"][ruta] = str(fallo)
                                elif resultado == "descartada":
                                    self.est["total"] = max(0, self.est["total"] - 1)
                                else:
                                    self.est["hechos"] += 1
                                    self.est["bytes_hechos"] += tam if resultado == "subida" else 0
                            cambios_sin_guardar += 1
                            ahora_m = time.monotonic()
                            forzar = (resultado == "pausa" or resultado is None
                                      or self.est["pausado"] or not self.est["pendientes"])
                            if forzar or cambios_sin_guardar >= GUARDAR_CADA_N or (ahora_m - ultimo_guardado) >= GUARDAR_CADA_S:
                                self._guardar()
                                cambios_sin_guardar = 0
                                ultimo_guardado = ahora_m
                        hechos_desde_guardar += 1
                        if hechos_desde_guardar >= 20:
                            self.index.save()
                            hechos_desde_guardar = 0
        except Exception as e:                                   # noqa: BLE001 (no se pudo ni listar la nube)
            self.error = f"La subida se detuvo: {e}"
            _dlog(f"sharing: subida falló {type(e).__name__}: {e!r} causa={e.__cause__!r}")
            with self.lock:
                self._activa = False
            return
        finally:
            with self.lock:
                self._en_curso.clear()
                self._activa = False
                if locals().get("cambios_sin_guardar"):
                    self._guardar()
            self.index.save()
        if terminada:
            self._cerrar_tanda()

    def _cerrar_tanda(self):
        with self.lock:
            n, errores = self.est["hechos"], len(self.est["errores"])
            self.est.update(total=0, hechos=0, bytes_total=0, bytes_hechos=0)
            self._guardar()
        self._publicar_org_seguro()
        if n:
            self.aviso("Sharing", f"Se terminó de compartir: {n} canciones" + (f" ({errores} con error)" if errores else ""))

    # ------------------------------------------------------------------- bajar
    @staticmethod
    def _nombre_bajada(meta: dict) -> str:
        """«Artista - Título.ext» de una canción bajada, sin el «(compartida)»."""
        a, t = limpiar_nombre(meta.get("artista"), ""), limpiar_nombre(meta.get("titulo"))
        return (f"{a} - {t}" if a else t) + (meta.get("ext") or "")

    def _destino(self, meta: dict, ocupados: set, carpeta: str | None = None) -> Path:
        """Ruta libre para una canción bajada. `carpeta`: la elegida (None: la que trae el análisis)."""
        root = self._root()
        carpeta = _carpeta_segura(meta.get("carpeta") if carpeta is None else carpeta)
        a, t = limpiar_nombre(meta.get("artista"), ""), limpiar_nombre(meta.get("titulo"))
        nombre = f"{a} - {t}" if a else t
        ext = meta.get("ext") or ""
        dest = root / carpeta / f"{nombre}{ext}"
        if dest.exists() or os.path.normcase(str(dest)) in ocupados:
            dest = dest.with_name(f"{nombre} (compartida){ext}")
            n = 2
            while dest.exists() or os.path.normcase(str(dest)) in ocupados:
                dest = dest.with_name(f"{nombre} (compartida {n}){ext}")
                n += 1
        return dest

    def bajar(self, hashes, exportar: bool = True, log=None, destino: str | None = None) -> dict:
        """Baja las canciones elegidas. Salta las que ya tienes (mismo hash o repetida), las pone como
        «Artista - Título», carga el análisis sin reanalizar y exporta una sola vez al final.
        `destino`: None o «sin_clasificar» las deja en «Sin clasificar»; el nombre de un miembro, en la carpeta que esa
        persona les dio en su organización (si no la tiene, en «Sin clasificar»).
        Nunca borra ni pisa nada local. -> {bajadas, saltadas, errores, rutas}"""
        self._exigir()
        log = log or self.log
        carpeta_de = self._carpeta_de_destino(destino)
        from djhub.analyzer import cache
        from djhub.analyzer.library import ANALYSIS_VERSION
        nube = self.catalogo_nube(refrescar=False) or self.catalogo_nube()
        hashes = [h for h in dict.fromkeys(hashes)]                 # sin repetidos, en orden
        locales = self._locales(excluir=[])                 # tampoco se baja lo que ya está en una carpeta que no se sube
        tengo = {i["hash"] for i in locales}
        pool = _Pool(self._tol())
        for i in locales:
            pool.add(_entrada(i["artista"], i["titulo"], i["duracion"]), i)
        res = {"bajadas": 0, "saltadas": 0, "errores": [], "rutas": []}
        ocupados: set = set()
        self._bajada = {"total": len(hashes), "hechas": 0, "actual": None, "bytes_total": 0, "bytes_hechos": 0}
        lote_cache: list[tuple[str, Path, dict]] = []
        try:
            ya_locales: list[tuple[str, dict, Path]] = []
            por_red: list[tuple[str, dict, Path]] = []
            for h in hashes:
                meta = nube.get(h)
                if meta is None:
                    res["errores"].append({"hash": h, "error": "Ya no está en la nube"})
                    continue
                ent = _entrada(meta.get("artista"), meta.get("titulo"), meta.get("duracion"))
                if h in tengo or pool.buscar(ent):
                    res["saltadas"] += 1
                    with self.lock:
                        self._bajada["hechas"] += 1
                    continue
                c = carpeta_de(meta)
                previa = self._root() / _carpeta_segura(meta.get("carpeta") if c is None else c) / self._nombre_bajada(meta)
                if previa.is_file() and sha256_file(previa) == h:  # ya se bajó antes y no alcanzó a registrarse
                    dest = previa
                    ya_locales.append((h, meta, dest))
                else:
                    dest = self._destino(meta, ocupados, c)
                    por_red.append((h, meta, dest))
                ocupados.add(os.path.normcase(str(dest)))
                tengo.add(h)
                pool.add(ent, {"ruta": str(dest)})

            with self.lock:
                self._bajada["bytes_total"] = sum(int(m.get("size") or 0) for _, m, _ in por_red)

            def volcar_cache():
                if not lote_cache:
                    return
                bloque = list(lote_cache)
                lote_cache.clear()
                try:
                    cache.merge({str(d): ent for _, d, ent in bloque})
                except Exception as e:                                 # noqa: BLE001 (el archivo queda; la próxima vez se registra)
                    for hh, dd, _ent in bloque:
                        res["errores"].append({"hash": hh, "error": str(e)})
                        log(f"  no pude guardar el análisis de {dd.name}: {e}")
                    return
                for hh, dd, _ent in bloque:
                    self.index.set(dd, hh)
                    res["bajadas"] += 1
                    res["rutas"].append(str(dd))

            def registrar(h: str, meta: dict, dest: Path):
                st = dest.stat()
                entrada = {k: meta[k] for k in CAMPOS if k in meta}
                entrada.update(version=ANALYSIS_VERSION, size=st.st_size, mtime=st.st_mtime, compartida=True)
                lote_cache.append((h, dest, entrada))
                with self.lock:
                    self._bajada["hechas"] += 1
                if len(lote_cache) >= CACHE_LOTE:
                    volcar_cache()

            for h, meta, dest in ya_locales:
                registrar(h, meta, dest)

            if por_red:
                # en Drive, listar `canciones/` una sola vez precarga todos los IDs y evita una búsqueda por canción
                if len(por_red) > 1 and isinstance(self.storage, drive_mod.DriveStorage):
                    with self.storage._lock:
                        listada = ("canciones",) in self.storage._listadas
                    if not listada:
                        try:
                            self.storage.list("canciones/")
                        except Exception:                                  # noqa: BLE001 (si falla, cada get_file busca)
                            pass

                def bajar_una(h: str, meta: dict, dest: Path):
                    tmp = dest.with_name(dest.name + ".djhub-part")
                    tam = int(meta.get("size") or 0)
                    recibidos = [0]

                    def prog(n: int):
                        if n <= 0:
                            return
                        delta = min(n, tam - recibidos[0]) if tam > 0 else n
                        if delta > 0:
                            recibidos[0] += delta
                            with self.lock:
                                if self._bajada is not None:
                                    self._bajada["bytes_hechos"] += delta

                    with self.lock:
                        if self._bajada is not None:
                            self._bajada["actual"] = dest.stem
                    try:
                        clave = f"canciones/{h}{meta.get('ext', '')}"
                        if hasattr(self.storage, "get_file_sha256"):
                            digest = self.storage.get_file_sha256(clave, tmp, prog)
                        else:
                            self.storage.get_file(clave, tmp, prog)
                            digest = sha256_file(tmp)
                        if digest != h:
                            raise ValueError("La descarga llegó dañada (no coincide el hash)")
                        hubcfg.reemplazar(tmp, dest)
                        if tam > recibidos[0]:
                            with self.lock:
                                if self._bajada is not None:
                                    self._bajada["bytes_hechos"] += tam - recibidos[0]
                        return h, meta, dest, None
                    except Exception as e:                             # noqa: BLE001
                        tmp.unlink(missing_ok=True)
                        if recibidos[0] > 0:
                            with self.lock:
                                if self._bajada is not None:
                                    self._bajada["bytes_hechos"] = max(0, self._bajada["bytes_hechos"] - recibidos[0])
                        return h, meta, dest, e

                workers = min(BAJADA_HILOS, len(por_red))
                if workers == 1:
                    h, meta, dest, err = bajar_una(*por_red[0])
                    if err:
                        res["errores"].append({"hash": h, "error": str(err)})
                        log(f"  no pude bajar {dest.name}: {err}")
                    else:
                        registrar(h, meta, dest)
                else:
                    with ThreadPoolExecutor(max_workers=workers) as ex:
                        futs = [ex.submit(bajar_una, h, meta, dest) for h, meta, dest in por_red]
                        for fut in as_completed(futs):
                            h, meta, dest, err = fut.result()
                            if err:
                                res["errores"].append({"hash": h, "error": str(err)})
                                log(f"  no pude bajar {dest.name}: {err}")
                            else:
                                registrar(h, meta, dest)
            volcar_cache()
        finally:
            with self.lock:
                self._bajada = None
            self.index.save()
        if res["bajadas"] and exportar:
            try:
                from djhub import exporters
                exporters.after_import(self.raw, log=log)
            except Exception as e:                                 # noqa: BLE001 (la exportación se puede repetir)
                res["errores"].append({"hash": None, "error": f"No pude exportar a tu programa DJ: {e}"})
        return res

    # ------------------------------------------------------------ organización
    @staticmethod
    def _ruta_org(nombre: str) -> str:
        return f"usuarios/{limpiar_nombre(nombre)}/organizacion.json"

    def _org_local(self) -> dict:
        """{hash: {carpeta, artista, titulo, duracion}} de toda mi biblioteca analizada: también lo que no subo, para
        que el otro ordene como yo lo que ya tiene. Sin `privadas` ni carpetas técnicas."""
        out: dict = {}
        for i in self._locales(excluir=self.ajustes()["privadas"]):
            out.setdefault(i["hash"], {"carpeta": i["carpeta"], "artista": i["artista"], "titulo": i["titulo"],
                                       "duracion": round(float(i["duracion"] or 0), 2)})
        return out

    def publicar_organizacion(self) -> bool:
        """Escribe `usuarios/<yo>/organizacion.json` si cambió desde la última vez (la firma queda en el estado local).
        Un rol sin permiso de escribir no la publica, como con las ediciones. -> True si se escribió."""
        if not self.configurado or not self.mi_nombre:
            return False
        canciones = self._org_local()
        firma = hashlib.sha256(json.dumps(canciones, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
        with self.lock:
            previa = self.est.get("org_firma")
        if firma == previa or (not canciones and previa is None):
            return False
        try:
            self.storage.put_json(self._ruta_org(self.mi_nombre), {"actualizado": ahora(), "canciones": canciones})
        except AccesoDenegado:
            return False
        with self.lock:
            self.est["org_firma"] = firma
            self._guardar()
        return True

    def _publicar_org_seguro(self):
        try:
            self.publicar_organizacion()
        except Exception as e:                             # noqa: BLE001 (se reintenta en la próxima vuelta)
            self.log(f"Sharing: organización: {e}")

    @staticmethod
    def _limpiar_org(d) -> dict | None:
        c = d.get("canciones") if isinstance(d, dict) else None
        if not isinstance(c, dict):
            return None
        out = {}
        for h, e in c.items():
            if isinstance(h, str) and isinstance(e, dict):
                dur = e.get("duracion")
                out[h] = {"carpeta": _carpeta_segura(e.get("carpeta")),
                          "artista": e["artista"] if isinstance(e.get("artista"), str) else "",
                          "titulo": e["titulo"] if isinstance(e.get("titulo"), str) else "",
                          "duracion": float(dur) if isinstance(dur, (int, float)) and not isinstance(dur, bool) else 0.0}
        return out

    def organizaciones(self) -> list[dict]:
        """Las organizaciones publicadas por los demás: [{nombre, canciones, actualizado}]."""
        self._exigir()
        yo = limpiar_nombre(self.mi_nombre).casefold()
        out = []
        for o in self.storage.list("usuarios/"):
            partes = o["key"].split("/")
            if len(partes) != 3 or partes[2] != "organizacion.json" or partes[1].casefold() == yo:
                continue
            d = self.storage.get_json(o["key"])
            c = self._limpiar_org(d)
            if c is not None:
                out.append({"nombre": partes[1], "canciones": len(c), "actualizado": str(d.get("actualizado") or "")})
        return sorted(out, key=lambda x: x["nombre"].casefold())

    def _org_de(self, miembro: str) -> dict:
        """{hash: {carpeta, artista, titulo, duracion}} publicada por ese miembro (nunca la mía)."""
        self._exigir()
        if limpiar_nombre(miembro).casefold() == limpiar_nombre(self.mi_nombre).casefold():
            raise ValueError("Elige a otra persona")
        org = self._limpiar_org(self.storage.get_json(self._ruta_org(miembro)))
        if org is None:
            raise KeyError("Esa persona todavía no compartió su organización")
        return org

    def _carpeta_de_destino(self, destino: str | None):
        """-> función meta de la nube -> carpeta donde va al bajarla."""
        if destino is None or str(destino).strip().casefold() in ("", "sin_clasificar"):
            return lambda meta: SIN_CARPETA
        org = self._org_de(destino)
        pool = _Pool(self._tol())
        for h, e in org.items():
            pool.add(_entrada(e["artista"], e["titulo"], e["duracion"]), {**e, "hash": h})

        def carpeta(meta):
            e = org.get(meta.get("hash")) or pool.buscar(
                _entrada(meta.get("artista"), meta.get("titulo"), meta.get("duracion")))
            return e["carpeta"] if e else SIN_CARPETA
        return carpeta

    def plan_sincronizar(self, miembro: str) -> dict:
        """Qué haría «Sincronizar con <miembro>», sin tocar nada. Empareja mis canciones con su organización por hash
        o por repetida. -> {miembro, mover: [{ruta, de, a}], bajar: [{hash, artista, titulo, carpeta, size}],
        no_en_nube, quedan, sin_cambio, bytes_bajar}
        - Mueve solo si su carpeta difiere de la mía, no es «Sin clasificar» y mi canción no está en una carpeta excluida.
        - Baja lo suyo que yo no tengo y está en la nube (no cuenta lo que descarté).
        - `quedan`: lo que solo tengo yo."""
        org = self._org_de(miembro)
        nube = self.catalogo_nube()
        desc = self.descartadas()
        tol = self._tol()
        excl = {x.casefold() for x in self.ajustes()["excluir"]}
        locales = self._locales(excluir=[])                  # también las excluidas: así no se bajan repetidas de ellas
        pl, pt, pn = _Pool(tol), _Pool(tol), _Pool(tol)
        for i in locales:
            pl.add(_entrada(i["artista"], i["titulo"], i["duracion"]), i)
        for h, e in org.items():
            pt.add(_entrada(e["artista"], e["titulo"], e["duracion"]), {**e, "hash": h})
        for m in nube.values():
            pn.add(_entrada(m.get("artista"), m.get("titulo"), m.get("duracion")), m)
        mover, sin_cambio, quedan, usadas = [], 0, 0, set()
        for i in locales:
            e, h = org.get(i["hash"]), i["hash"]
            if e is None:
                d = pt.buscar(_entrada(i["artista"], i["titulo"], i["duracion"]))
                e, h = (d, d["hash"]) if d else (None, None)
            if e is None:
                quedan += i["carpeta"].casefold() not in excl
                continue
            usadas.add(h)
            a = e["carpeta"]
            if a.casefold() in (SIN_CARPETA.casefold(), i["carpeta"].casefold()) or i["carpeta"].casefold() in excl:
                sin_cambio += 1
            else:
                mover.append({"ruta": i["ruta"], "de": i["carpeta"], "a": a})
        bajar, no_en_nube, ya = [], 0, set()
        for h, e in org.items():
            ent = _entrada(e["artista"], e["titulo"], e["duracion"])
            if h in usadas or pl.buscar(ent):
                continue
            m = nube.get(h) or pn.buscar(ent)
            if m is None:
                no_en_nube += 1
            elif m["hash"] not in desc and m["hash"] not in ya:
                ya.add(m["hash"])
                bajar.append({"hash": m["hash"], "artista": e["artista"], "titulo": e["titulo"], "carpeta": e["carpeta"],
                              "size": m.get("size", 0)})
        return {"miembro": limpiar_nombre(miembro), "mover": mover, "bajar": bajar, "no_en_nube": no_en_nube,
                "quedan": quedan, "sin_cambio": sin_cambio, "bytes_bajar": sum(b["size"] for b in bajar)}

    @staticmethod
    def resumen_plan(plan: dict, muestra: int = 5) -> dict:
        """El plan en liviano (para la interfaz): conteos, resumen por carpeta destino y unas filas de muestra."""
        por: dict = {}
        for m in plan["mover"]:
            por.setdefault(m["a"], {"mover": 0, "bajar": 0})["mover"] += 1
        for b in plan["bajar"]:
            por.setdefault(b["carpeta"], {"mover": 0, "bajar": 0})["bajar"] += 1
        carpetas = [{"carpeta": c, **v} for c, v in sorted(por.items(), key=lambda kv: (-(kv[1]["mover"] + kv[1]["bajar"]),
                                                                                       kv[0].casefold()))]
        return {"miembro": plan["miembro"], "mover": len(plan["mover"]), "bajar": len(plan["bajar"]),
                "no_en_nube": plan["no_en_nube"], "quedan": plan["quedan"], "sin_cambio": plan["sin_cambio"],
                "bytes_bajar": plan["bytes_bajar"], "carpetas": carpetas,
                "muestra": {"mover": [{"nombre": Path(m["ruta"]).stem, "de": m["de"], "a": m["a"]}
                                      for m in plan["mover"][:muestra]],
                            "bajar": [{"nombre": (f"{b['artista']} - {b['titulo']}" if b["artista"] else b["titulo"]),
                                       "a": b["carpeta"]} for b in plan["bajar"][:muestra]]}}

    def sincronizar(self, miembro: str, exportar: bool = True, log=None, plan: dict | None = None) -> dict:
        """Ejecuta el plan: primero mueve (por `catalog.edit`, la misma vía que «Mover a…» de la biblioteca: renombra,
        reescribe tags y actualiza la caché de análisis; nunca pisa un archivo) y luego baja con `destino=miembro`.
        Lo movido se actualiza en VirtualDJ por ruta (con backup; si está abierto, no empieza). Exporta una sola vez al final. -> {movidas, bajadas, saltadas, errores, rutas}"""
        self._exigir()
        log = log or self.log
        plan = plan or self.plan_sincronizar(miembro)
        from djhub.analyzer import vdj
        from djhub.core import catalog
        db = ""
        if plan["mover"]:                  # VirtualDJ abierto pisaría las rutas nuevas al cerrarse: primero se cierra
            db = vdj.database_for(self._root(), (self.raw.get("analyzer") or {}).get("virtualdj_db", ""))
            if db and vdj.virtualdj_running():
                raise RuntimeError("Cierra VirtualDJ antes de sincronizar")
        res = {"movidas": 0, "bajadas": 0, "saltadas": 0, "errores": [], "rutas": []}
        pares = []
        self._sincronia = {"total": len(plan["mover"]), "hechas": 0, "actual": None}
        try:
            for mv in plan["mover"]:
                nombre = Path(mv["ruta"]).name
                self._sincronia["actual"] = Path(mv["ruta"]).stem
                try:
                    r = catalog.edit(mv["ruta"], {"folder": mv["a"]})
                    if r.get("ok"):
                        res["movidas"] += 1
                        pares.append((mv["ruta"], r.get("path") or mv["ruta"]))
                    else:
                        res["errores"].append({"hash": None, "error": f"{nombre}: {r.get('error')}"})
                except Exception as e:                     # noqa: BLE001 (una canción rara no frena a las demás)
                    res["errores"].append({"hash": None, "error": f"{nombre}: {e}"})
                    log(f"  no pude mover {nombre}: {e}")
                self._sincronia["hechas"] += 1
        finally:
            self._sincronia = None
        if db and pares:                   # la ruta nueva en VirtualDJ (con backup): no se pierden cues ni historial
            try:
                d = vdj.VdjDatabase(db)
                if d.mover(pares):
                    d.save()
            except Exception as e:                         # noqa: BLE001 (la música ya está movida; esto se avisa)
                res["errores"].append({"hash": None, "error": f"No pude actualizar VirtualDJ: {e}"})
        if plan["bajar"]:
            b = self.bajar([x["hash"] for x in plan["bajar"]], exportar=False, log=log, destino=miembro)
            res["bajadas"], res["saltadas"] = b["bajadas"], b["saltadas"]
            res["errores"] += b["errores"]
            res["rutas"] = b["rutas"]
        if exportar and (res["movidas"] or res["bajadas"]):
            try:
                from djhub import exporters
                exporters.after_import(self.raw, log=log)
            except Exception as e:                         # noqa: BLE001 (la exportación se puede repetir)
                res["errores"].append({"hash": None, "error": f"No pude exportar a tu programa DJ: {e}"})
        self._publicar_org_seguro()
        self.aviso("Sharing", f"Biblioteca sincronizada con {plan['miembro']}")
        return res

    # --------------------------------------------------------------- vigilante
    def revisar(self) -> dict | None:
        """Una vuelta del vigilante: compara y, según los ajustes, baja solo o avisa. -> resumen (o None)."""
        if not self.configurado:
            return None
        try:
            self.adoptar_credenciales()                    # primero: un cambio de rol trae llaves nuevas
            if self.rol == "manager":
                self.procesar_cambios_de_rol()
                self.miembros()
            r = self.comparar()
            self.error = None
            self._sincronizar_ediciones()
            self._publicar_org_seguro()
        except drive_mod.SesionCaducada:
            if self.error != SESION_CADUCADA:
                self.error = SESION_CADUCADA
                self.aviso("Sharing", SESION_CADUCADA)
            return None
        except AccesoDenegado:
            if self.error != "Tu acceso fue revocado":
                self.error = "Tu acceso fue revocado"
                self.aviso("Sharing", "Tu acceso a la biblioteca compartida fue revocado")
            return None
        except Exception as e:                                     # noqa: BLE001 (sin internet, etc.)
            self.error = f"No pude revisar la nube: {e}"
            _dlog(f"sharing: revisar falló {type(e).__name__}: {e!r} causa={e.__cause__!r}")
            return None
        nuevas = r["para_bajar"]
        if nuevas and self.ajustes()["auto_bajar"]:
            b = self.bajar([f["hash"] for f in nuevas])
            if b["bajadas"]:
                self.aviso("Sharing", f"Se bajaron {b['bajadas']} canciones nuevas")
            self._avisado = -1
        elif nuevas and len(nuevas) != self._avisado:
            self._avisado = len(nuevas)
            self.aviso("Sharing", f"Hay {len(nuevas)} canciones nuevas para bajar")
        return self.ultimo

    def _sincronizar_ediciones(self):
        try:
            self.subir_ediciones()
            self.aplicar_mis_ediciones()
            self.n_sugerencias = (len(self.sugerencias()) if self.ajustes()["ver_sugerencias"] else 0)
        except AccesoDenegado:
            raise
        except Exception as e:                             # noqa: BLE001 (las ediciones se reintentan en la próxima vuelta)
            self.log(f"Sharing: ediciones: {e}")

    def vigilar(self, espera_inicial: float = 15, parar: threading.Event | None = None):
        """Hilo: revisa al abrir y luego cada `cada_min` minutos (como `app_update.watch`)."""
        parar = parar or threading.Event()
        if parar.wait(espera_inicial):
            return
        while not parar.is_set():
            try:
                self.revisar()
            except Exception:                                      # noqa: BLE001
                pass
            if parar.wait(max(1, int(self.ajustes()["cada_min"])) * 60):
                return

    def iniciar_vigilante(self, espera_inicial: float = 15):
        with self.lock:
            if self._vigilante and self._vigilante.is_alive():
                return self._vigilante
            self._parar = threading.Event()
            self._vigilante = threading.Thread(target=self.vigilar, args=(espera_inicial, self._parar), daemon=True,
                                               name="djhub-sharing-vigilante")
            self._vigilante.start()
            return self._vigilante

    # ---------------------------------------------- configuración de VirtualDJ
    def _vdj_home(self) -> Path | None:
        from djhub.analyzer import vdj
        return vdj.vdj_home((self.raw.get("analyzer") or {}).get("virtualdj_home", ""))

    @staticmethod
    def _ruta_vdj_cfg(nombre: str) -> str:
        return f"usuarios/{limpiar_nombre(nombre)}/configuracion/virtualdj/paquete.json"

    def vdj_local(self) -> dict:
        """Resumen de mappers, pads y ajustes encontrados en la carpeta de VirtualDJ de este PC."""
        return vdj_config.inspeccionar_carpeta(self._vdj_home())

    def publicar_vdj(self, items=None, zip_path: str | Path | None = None) -> dict:
        """Exporta (desde VirtualDJ local o desde un zip de respaldo), filtra datos personales y sube a la nube."""
        self._exigir()
        if not self.puede_subir():
            raise AccesoDenegado("Tu rol solo permite escuchar: no puedes compartir configuración")
        if zip_path:
            paquete = vdj_config.exportar_zip(Path(zip_path), items=items, autor=self.mi_nombre)
        else:
            home = self._vdj_home()
            if home is None:
                raise ValueError("No encontré la carpeta de VirtualDJ en este PC")
            paquete = vdj_config.exportar_carpeta(home, items=items, autor=self.mi_nombre)
        self.storage.put_json(self._ruta_vdj_cfg(self.mi_nombre), paquete)
        return {
            "autor": self.mi_nombre,
            "actualizado": paquete["actualizado"],
            "version_vdj": paquete["version_vdj"],
            "items": paquete["items"],
            "omitidos": paquete["omitidos"],
            "resumen": paquete["resumen"],
        }

    def vdj_disponibles(self) -> list[dict]:
        """Configuraciones de VirtualDJ compartidas en la nube: [{nombre, es_mio, actualizado, version_vdj, items, resumen}]."""
        self._exigir()
        yo = limpiar_nombre(self.mi_nombre).casefold()
        out = []
        for o in self.storage.list("usuarios/"):
            partes = o["key"].split("/")
            if len(partes) != 5 or partes[2] != "configuracion" or partes[3] != "virtualdj" or partes[4] != "paquete.json":
                continue
            raw = self.storage.get_json(o["key"])
            try:
                p = vdj_config.validar_paquete(raw)
            except (ValueError, TypeError):
                continue
            out.append({
                "nombre": p["autor"] or partes[1],
                "clave_usuario": partes[1],
                "es_mio": partes[1].casefold() == yo,
                "actualizado": p["actualizado"],
                "version_vdj": p["version_vdj"],
                "items": p["items"],
                "resumen": p["resumen"],
            })
        return sorted(out, key=lambda x: (x["es_mio"], x["nombre"].casefold()))

    def aplicar_vdj(self, miembro: str, items=None, *, comprobar_abierto: bool = True) -> dict:
        """Descarga la configuración de VirtualDJ de `miembro` y la aplica sobre este PC (con backup previo)."""
        self._exigir()
        raw = self.storage.get_json(self._ruta_vdj_cfg(miembro))
        if raw is None:
            raise KeyError("Esa persona todavía no compartió su configuración de VirtualDJ")
        home = self._vdj_home()
        if home is None:
            raise ValueError("No encontré la carpeta de VirtualDJ en este PC")
        return vdj_config.aplicar_paquete(raw, home, items=items, comprobar_abierto=comprobar_abierto)

    def detener_vigilante(self):
        if getattr(self, "_parar", None):
            self._parar.set()


# ------------------------------------------------------------------ instancia
_INST: Sharing | None = None
_INST_LOCK = threading.Lock()


def instancia() -> Sharing:
    """El motor de este proceso (lo comparten el servidor y el gancho de compartir automático)."""
    global _INST
    with _INST_LOCK:
        if _INST is None:
            _INST = Sharing()
        return _INST


def reiniciar_instancia():
    global _INST
    with _INST_LOCK:
        if _INST:
            _INST.detener_vigilante()
        _INST = None
