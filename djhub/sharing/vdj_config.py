"""Exportar, filtrar e importar la configuración de VirtualDJ para Sharing.

Solo cubre lo que la biblioteca de Sharing no mueve: **mappers** (`Mappers/*.xml`),
**pads** (`Pads/*.xml`) y **ajustes** (`settings.xml`, filtrando cuenta, contraseñas,
tokens, rutas locales, placas de audio e identificadores de máquina).

Al aplicar en otro PC:
- VirtualDJ tiene que estar cerrado (si está abierto, al cerrarse sobrescribe `settings.xml`).
- Se guarda un respaldo previo en `<vdj_home>/backups-djhub/config-YYYYMMDD-HHMMSS/`.
- Los ajustes se **fusionan** sobre el `settings.xml` existente para no perder cuenta, audio ni carpetas locales.
"""
from __future__ import annotations

import datetime
import re
import shutil
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from djhub import config as hubcfg
from djhub.analyzer import vdj

ITEMS = ("mappers", "pads", "ajustes")
MAX_ARCHIVOS_ITEM = 100
MAX_BYTES_XML = 2 << 20                  # 2 MiB por archivo XML
KEEP_CONFIG_BACKUPS = 10

# Solo estas secciones de `settings.xml` viajan (quedan fuera `audioConfig`, `internet`, `broadcast`, `record`, etc.)
SECCIONES_SEGURAS = (
    "automation",
    "controls",
    "skins",
    "audio",
    "controllers",
    "timecode",
    "sampler",
    "browser",
    "tags",
    "automix",
    "options",
    "performance",
)

# Claves concretas de máquina, ventana, rutas o estado interno que nunca se comparten ni se pisan
CLAVES_EXCLUIDAS = {x.casefold() for x in (
    # opciones de máquina / estado
    "guid", "guid2", "database", "lastUsedBuild", "lastUse", "timestamp",
    "settingPage", "dontShowAgain", "tipOfTheDayAlreadySeen", "skinStarterTip",
    "autoUpdateFailedCount", "autoUpdateFailedSvn", "autoUpdateFailedTime",
    "databaseBackupLast", "databaseBackupLocation", "watchFolders", "vstFxFolder",
    "VDJScriptGlobalVariables", "eventSchedule",
    # ventana / geometría de pantalla
    "maximized", "skinPosition", "skinWindows", "skinPanels", "skinSplitState",
    "skinTextzones", "skinRacks",
    # rutas y accesos locales del navegador
    "rootFoldersLocation", "browserShortcuts", "browserShortcutsCustomIconFile",
    "iTunesDatabaseFile", "seratoFolder", "traktorFolder", "rekordboxFolder",
    "ignoreDrives", "folderSearchAdditionalListFolders", "lastSelectedFolder",
    "lastTrackListDate",
    # hardware / rutas de plugins y sampler
    "internalPluginLocations", "samplerRootFolder", "controllerState",
    "controllersCustomization", "stemsGPU", "stemsSpeed", "stemsSavedFolder",
    "sampleRate", "latency", "peakAudioCpu", "peakAudioCpuStems", "disableMidi2",
    "prelistenOutput",
)}

# Defensa en profundidad: si aparece una clave nueva en futuras versiones de VirtualDJ con alguno de estos fragmentos
_PATRON_CLAVE_SENSIBLE = re.compile(
    r"(login|pass|token|secret|refresh|access|auth|serial|licen|mail|proxy|server|host|url|"
    r"folder|path|file|dir|location|driver|backup|window|position|guid|remote|cloud|"
    r"spotify|deezer|tidal|soundcloud|shazam|sprftk|\bip\b)",
    re.IGNORECASE,
)
_PATRON_VALOR_SENSIBLE = re.compile(
    r"([A-Za-z]:[\\/]|\\\\[^\s\\]+\\|\bhttps?://|\bftp://|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})",
    re.IGNORECASE,
)


def _ahora() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _nombre_xml_seguro(nombre: str) -> str:
    """Nombre base seguro para un archivo `.xml` dentro de `Mappers/` o `Pads/`."""
    s = str(nombre or "").strip()
    if not s or "/" in s or "\\" in s or ".." in s or any(ord(c) < 32 for c in s):
        raise ValueError(f"Nombre de archivo no válido: {nombre!r}")
    if not s.lower().endswith(".xml"):
        raise ValueError(f"Se esperaba un archivo .xml: {nombre!r}")
    if len(s) > 180:
        raise ValueError(f"Nombre de archivo demasiado largo: {nombre!r}")
    return s


def _clave_segura(nombre: str) -> bool:
    n = str(nombre or "").strip()
    if not n or n.casefold() in CLAVES_EXCLUIDAS:
        return False
    if _PATRON_CLAVE_SENSIBLE.search(n):
        return False
    return True


def _valor_seguro(texto: str) -> bool:
    if len(texto) > 4000:
        return False
    return not bool(_PATRON_VALOR_SENSIBLE.search(texto))


def _leer_xml_texto(data: bytes) -> str:
    if len(data) > MAX_BYTES_XML:
        raise ValueError("El archivo XML supera el límite de tamaño (2 MiB)")
    texto = data.decode("utf-8", errors="replace").lstrip("\ufeff")
    ET.fromstring(texto)
    return texto


def detectar_version_texto(xml_text: str) -> str:
    """Número de compilación de VirtualDJ (`<options><lastUsedBuild>`), o '' si no está."""
    try:
        root = ET.fromstring(xml_text.lstrip("\ufeff"))
    except ET.ParseError:
        return ""
    el = root.find("options/lastUsedBuild")
    return (el.text or "").strip() if el is not None and el.text else ""


def detectar_version(home: Path | None) -> str:
    if not home:
        return ""
    p = Path(home) / "settings.xml"
    if not p.is_file():
        return ""
    try:
        return detectar_version_texto(p.read_bytes().decode("utf-8", errors="replace"))
    except OSError:
        return ""


def filtrar_ajustes(xml_text: str) -> tuple[dict[str, dict[str, str]], str, int]:
    """Extrae solo los ajustes seguros de `settings.xml`.
    -> ({seccion: {clave: valor}}, version_vdj, cantidad_omitida)."""
    texto = xml_text.lstrip("\ufeff")
    root = ET.fromstring(texto)
    if root.tag.lower() != "settings":
        raise ValueError("El archivo settings.xml no tiene la estructura esperada de VirtualDJ")
    version = detectar_version_texto(texto)
    seguros_set = {s.casefold(): s for s in SECCIONES_SEGURAS}
    salida: dict[str, dict[str, str]] = {}
    omitidas = 0
    for sec in root:
        canon = seguros_set.get(sec.tag.casefold())
        if canon is None:
            omitidas += max(1, len(sec))
            continue
        valores: dict[str, str] = {}
        for ch in sec:
            if len(ch) > 0:                                    # subárboles complejos (ventanas, dispositivos)
                omitidas += 1
                continue
            val = (ch.text or "").strip()
            if not _clave_segura(ch.tag) or not _valor_seguro(val):
                omitidas += 1
                continue
            valores[ch.tag] = val
        if valores:
            salida[canon] = valores
    return salida, version, omitidas


def _meta_mapper(nombre: str, texto: str) -> dict:
    root = ET.fromstring(texto)
    return {
        "nombre": nombre,
        "device": (root.get("device") or "").strip(),
        "version": (root.get("version") or "").strip(),
        "contenido": texto,
    }


def _meta_pad(nombre: str, texto: str) -> dict:
    root = ET.fromstring(texto)
    return {
        "nombre": nombre,
        "page": (root.get("name") or Path(nombre).stem).strip(),
        "contenido": texto,
    }


def _normalizar_items(items) -> list[str]:
    if items is None:
        return list(ITEMS)
    elegidos = [x for x in ITEMS if x in set(items)]
    if not elegidos:
        raise ValueError("Elige al menos un elemento (mappers, pads o ajustes)")
    return elegidos


def _armar_resumen(mappers: list[dict], pads: list[dict], ajustes: dict) -> dict:
    n_aj = sum(len(v) for v in ajustes.values())
    return {
        "mappers": len(mappers),
        "mappers_nombres": [m["nombre"] for m in mappers],
        "pads": len(pads),
        "pads_nombres": [p["nombre"] for p in pads],
        "ajustes": n_aj,
        "secciones": sorted(ajustes.keys()),
    }


# ------------------------------------------------------------ inspección local
def inspeccionar_carpeta(home: Path | None) -> dict:
    """Resumen ligero de lo que hay en la carpeta de VirtualDJ local (sin modificar nada)."""
    if not home or not Path(home).is_dir():
        return {"encontrado": False, "carpeta": None, "version_vdj": "", "mappers": [], "pads": [],
                "ajustes_n": 0, "ajustes_omitidos": 0, "secciones": [], "abierto": vdj.virtualdj_running()}
    home = Path(home)
    mappers = sorted(p.name for p in (home / "Mappers").glob("*.xml")) if (home / "Mappers").is_dir() else []
    pads = sorted(p.name for p in (home / "Pads").glob("*.xml")) if (home / "Pads").is_dir() else []
    ajustes_n, omitidos, secciones, version = 0, 0, [], ""
    sp = home / "settings.xml"
    if sp.is_file():
        try:
            aj, version, omitidos = filtrar_ajustes(sp.read_bytes().decode("utf-8", errors="replace"))
            ajustes_n = sum(len(v) for v in aj.values())
            secciones = sorted(aj.keys())
        except (OSError, ValueError, ET.ParseError):
            pass
    return {
        "encontrado": True,
        "carpeta": str(home),
        "version_vdj": version,
        "mappers": mappers[:MAX_ARCHIVOS_ITEM],
        "pads": pads[:MAX_ARCHIVOS_ITEM],
        "ajustes_n": ajustes_n,
        "ajustes_omitidos": omitidos,
        "secciones": secciones,
        "abierto": vdj.virtualdj_running(),
    }


# ------------------------------------------------------------------ exportar
def exportar_carpeta(home: Path, items=ITEMS, autor: str = "") -> dict:
    """Lee la carpeta de VirtualDJ y arma el paquete limpio listo para compartir."""
    home = Path(home)
    if not home.is_dir():
        raise ValueError("No encontré la carpeta de VirtualDJ en este PC")
    elegidos = _normalizar_items(items)
    mappers, pads, ajustes = [], [], {}
    version = detectar_version(home)
    omitidos = 0

    if "mappers" in elegidos and (home / "Mappers").is_dir():
        for p in sorted((home / "Mappers").glob("*.xml"))[:MAX_ARCHIVOS_ITEM]:
            nombre = _nombre_xml_seguro(p.name)
            texto = _leer_xml_texto(p.read_bytes())
            mappers.append(_meta_mapper(nombre, texto))

    if "pads" in elegidos and (home / "Pads").is_dir():
        for p in sorted((home / "Pads").glob("*.xml"))[:MAX_ARCHIVOS_ITEM]:
            nombre = _nombre_xml_seguro(p.name)
            texto = _leer_xml_texto(p.read_bytes())
            pads.append(_meta_pad(nombre, texto))

    if "ajustes" in elegidos and (home / "settings.xml").is_file():
        ajustes, ver_aj, omitidos = filtrar_ajustes((home / "settings.xml").read_bytes().decode("utf-8", errors="replace"))
        if ver_aj:
            version = ver_aj

    presentes = []
    if "mappers" in elegidos and mappers:
        presentes.append("mappers")
    if "pads" in elegidos and pads:
        presentes.append("pads")
    if "ajustes" in elegidos and ajustes:
        presentes.append("ajustes")
    if not presentes:
        raise ValueError("No encontré mappers, pads ni ajustes en la carpeta de VirtualDJ para lo que elegiste")

    return {
        "v": 1,
        "programa": "virtualdj",
        "autor": autor,
        "actualizado": _ahora(),
        "version_vdj": version,
        "items": presentes,
        "mappers": mappers,
        "pads": pads,
        "ajustes": ajustes,
        "omitidos": omitidos,
        "resumen": _armar_resumen(mappers, pads, ajustes),
    }


def _raiz_en_zip(nombres: list[str]) -> str:
    """Encuentra el prefijo de carpeta dentro de un respaldo `.zip` donde viven `settings.xml`, `Mappers/` o `Pads/`."""
    candidatos: dict[str, int] = {}
    for raw in nombres:
        fn = raw.replace("\\", "/").strip("/")
        if not fn:
            continue
        partes = fn.split("/")
        bajo = [p.lower() for p in partes]
        for idx, seg in enumerate(bajo):
            if seg == "settings.xml" and idx == len(partes) - 1:
                pref = "/".join(partes[:idx])
                candidatos[pref] = candidatos.get(pref, 0) + 10
            elif seg in ("mappers", "pads") and idx < len(partes) - 1 and bajo[-1].endswith(".xml"):
                pref = "/".join(partes[:idx])
                candidatos[pref] = candidatos.get(pref, 0) + 2
    if not candidatos:
        return ""
    return max(candidatos.items(), key=lambda kv: (kv[1], -len(kv[0])))[0]


def exportar_zip(zip_path: Path, items=ITEMS, autor: str = "") -> dict:
    """Extrae y filtra mappers, pads y ajustes desde un respaldo `.zip` de VirtualDJ."""
    zip_path = Path(zip_path)
    if not zip_path.is_file():
        raise ValueError("No existe el archivo zip seleccionado")
    elegidos = _normalizar_items(items)
    mappers, pads, ajustes = [], [], {}
    version, omitidos = "", 0

    try:
        zf = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as e:
        raise ValueError("El archivo no es un respaldo zip válido") from e

    with zf as z:
        nombres = [i.filename for i in z.infolist() if not i.is_dir()]
        pref = _raiz_en_zip(nombres)
        pref_slash = (pref + "/") if pref else ""
        for info in sorted(z.infolist(), key=lambda i: i.filename.lower()):
            if info.is_dir():
                continue
            fn = info.filename.replace("\\", "/").lstrip("/")
            if pref_slash and not fn.startswith(pref_slash):
                continue
            rel = fn[len(pref_slash):]
            partes = rel.split("/")
            if len(partes) == 1 and partes[0].lower() == "settings.xml":
                raw = z.read(info).decode("utf-8", errors="replace")
                ver = detectar_version_texto(raw)
                if ver:
                    version = ver
                if "ajustes" in elegidos:
                    ajustes, ver_aj, omitidos = filtrar_ajustes(raw)
                    if ver_aj:
                        version = ver_aj
            elif len(partes) == 2 and partes[0].lower() == "mappers" and partes[1].lower().endswith(".xml"):
                if "mappers" in elegidos and len(mappers) < MAX_ARCHIVOS_ITEM:
                    nombre = _nombre_xml_seguro(partes[1])
                    texto = _leer_xml_texto(z.read(info))
                    mappers.append(_meta_mapper(nombre, texto))
            elif len(partes) == 2 and partes[0].lower() == "pads" and partes[1].lower().endswith(".xml"):
                if "pads" in elegidos and len(pads) < MAX_ARCHIVOS_ITEM:
                    nombre = _nombre_xml_seguro(partes[1])
                    texto = _leer_xml_texto(z.read(info))
                    pads.append(_meta_pad(nombre, texto))

    presentes = []
    if "mappers" in elegidos and mappers:
        presentes.append("mappers")
    if "pads" in elegidos and pads:
        presentes.append("pads")
    if "ajustes" in elegidos and ajustes:
        presentes.append("ajustes")
    if not presentes:
        raise ValueError("El respaldo zip no tiene mappers, pads ni ajustes de VirtualDJ para lo que elegiste")

    return {
        "v": 1,
        "programa": "virtualdj",
        "autor": autor,
        "actualizado": _ahora(),
        "version_vdj": version,
        "items": presentes,
        "mappers": mappers,
        "pads": pads,
        "ajustes": ajustes,
        "omitidos": omitidos,
        "resumen": _armar_resumen(mappers, pads, ajustes),
    }


# ------------------------------------------------------- validar y aplicar
def validar_paquete(paquete: dict) -> dict:
    """Revalida un paquete traído de la nube (nunca confiar a ciegas en lo remoto)."""
    if not isinstance(paquete, dict) or paquete.get("programa") != "virtualdj":
        raise ValueError("El paquete de configuración de VirtualDJ no es válido")
    mappers_ok, pads_ok, ajustes_ok = [], [], {}
    for m in (paquete.get("mappers") or [])[:MAX_ARCHIVOS_ITEM]:
        if not isinstance(m, dict):
            continue
        nombre = _nombre_xml_seguro(m.get("nombre", ""))
        texto = _leer_xml_texto(str(m.get("contenido") or "").encode("utf-8"))
        mappers_ok.append(_meta_mapper(nombre, texto))
    for p in (paquete.get("pads") or [])[:MAX_ARCHIVOS_ITEM]:
        if not isinstance(p, dict):
            continue
        nombre = _nombre_xml_seguro(p.get("nombre", ""))
        texto = _leer_xml_texto(str(p.get("contenido") or "").encode("utf-8"))
        pads_ok.append(_meta_pad(nombre, texto))
    seguros_set = {s.casefold(): s for s in SECCIONES_SEGURAS}
    raw_aj = paquete.get("ajustes") or {}
    if isinstance(raw_aj, dict):
        for sec, mapa in raw_aj.items():
            canon = seguros_set.get(str(sec).casefold())
            if canon is None or not isinstance(mapa, dict):
                continue
            limpios = {}
            for k, v in mapa.items():
                ks, vs = str(k).strip(), str(v if v is not None else "").strip()
                if _clave_segura(ks) and _valor_seguro(vs):
                    limpios[ks] = vs
            if limpios:
                ajustes_ok[canon] = limpios
    presentes = [x for x, ok in (("mappers", bool(mappers_ok)), ("pads", bool(pads_ok)), ("ajustes", bool(ajustes_ok))) if ok]
    return {
        "v": 1,
        "programa": "virtualdj",
        "autor": str(paquete.get("autor") or ""),
        "actualizado": str(paquete.get("actualizado") or ""),
        "version_vdj": str(paquete.get("version_vdj") or ""),
        "items": presentes,
        "mappers": mappers_ok,
        "pads": pads_ok,
        "ajustes": ajustes_ok,
        "resumen": _armar_resumen(mappers_ok, pads_ok, ajustes_ok),
    }


def _crear_backup(home: Path, archivos: list[Path]) -> Path | None:
    """Copia los archivos que se van a tocar en `<home>/backups-djhub/config-YYYYMMDD-HHMMSS/`."""
    existentes = [p for p in archivos if p.is_file()]
    if not existentes:
        return None
    raiz = home / "backups-djhub"
    raiz.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    dest = raiz / f"config-{ts}"
    n = 2
    while dest.exists():
        dest = raiz / f"config-{ts}-{n}"
        n += 1
    dest.mkdir(parents=True, exist_ok=True)
    for src in existentes:
        rel = src.relative_to(home)
        objetivo = dest / rel
        objetivo.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, objetivo)
    viejos = sorted(d for d in raiz.glob("config-*") if d.is_dir())
    for d in viejos[:-KEEP_CONFIG_BACKUPS]:
        shutil.rmtree(d, ignore_errors=True)
    return dest


def _fusionar_settings(settings_path: Path, ajustes: dict[str, dict[str, str]]) -> int:
    """Fusiona solo los ajustes seguros en `settings.xml` sin tocar cuenta, audioConfig ni rutas locales."""
    if settings_path.is_file():
        raw = settings_path.read_bytes().decode("utf-8", errors="replace").lstrip("\ufeff")
        root = ET.fromstring(raw)
        if root.tag.lower() != "settings":
            raise ValueError("El settings.xml local no tiene formato de VirtualDJ")
    else:
        root = ET.Element("settings")

    por_sec = {el.tag.casefold(): el for el in root}
    aplicados = 0
    for sec_nombre, mapa in ajustes.items():
        sec_el = por_sec.get(sec_nombre.casefold())
        if sec_el is None:
            sec_el = ET.SubElement(root, sec_nombre)
            por_sec[sec_nombre.casefold()] = sec_el
        hijos = {ch.tag.casefold(): ch for ch in sec_el}
        for k, v in mapa.items():
            el = hijos.get(k.casefold())
            if el is None:
                el = ET.SubElement(sec_el, k)
                hijos[k.casefold()] = el
            el.text = v
            aplicados += 1

    ET.indent(root, space=" ")
    xml_bytes = b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="utf-8") + b"\n"
    ET.fromstring(xml_bytes)                                   # valida antes de tocar el archivo real
    tmp = settings_path.with_name(settings_path.name + ".djhub-tmp")
    try:
        tmp.write_bytes(xml_bytes)
        hubcfg.reemplazar(tmp, settings_path)
    finally:
        tmp.unlink(missing_ok=True)
    return aplicados


def _escribir_xml(dest: Path, texto: str):
    dest.parent.mkdir(parents=True, exist_ok=True)
    data = texto.encode("utf-8")
    ET.fromstring(data)
    tmp = dest.with_name(dest.name + ".djhub-tmp")
    try:
        tmp.write_bytes(data)
        hubcfg.reemplazar(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)


def aplicar_paquete(paquete: dict, home: Path, items=None, *, comprobar_abierto: bool = True) -> dict:
    """Aplica los ítems elegidos de un paquete de VirtualDJ sobre `home`, con backup previo."""
    if comprobar_abierto and vdj.virtualdj_running():
        raise RuntimeError("Cierra VirtualDJ antes de aplicar la configuración (si está abierto la sobrescribe al salir)")
    home = Path(home)
    if not home.is_dir():
        raise ValueError("No encontré la carpeta de VirtualDJ en este PC")
    limpio = validar_paquete(paquete)
    elegidos = [x for x in _normalizar_items(items if items is not None else limpio["items"]) if x in limpio["items"]]
    if not elegidos:
        raise ValueError("Este paquete no trae ninguno de los elementos elegidos")

    version_local = detectar_version(home)
    version_origen = limpio["version_vdj"]
    aviso_version = ""
    if version_origen and version_local and version_origen != version_local:
        aviso_version = (f"La configuración viene de VirtualDJ build {version_origen} y en este PC tienes "
                         f"build {version_local}: revisa que los mappers funcionen bien.")

    a_respaldar: list[Path] = []
    if "mappers" in elegidos:
        a_respaldar += [home / "Mappers" / m["nombre"] for m in limpio["mappers"]]
    if "pads" in elegidos:
        a_respaldar += [home / "Pads" / p["nombre"] for p in limpio["pads"]]
    if "ajustes" in elegidos:
        a_respaldar.append(home / "settings.xml")
    backup = _crear_backup(home, a_respaldar)

    aplicados = {"mappers": [], "pads": [], "ajustes": 0}
    if "mappers" in elegidos:
        for m in limpio["mappers"]:
            _escribir_xml(home / "Mappers" / m["nombre"], m["contenido"])
            aplicados["mappers"].append(m["nombre"])
    if "pads" in elegidos:
        for p in limpio["pads"]:
            _escribir_xml(home / "Pads" / p["nombre"], p["contenido"])
            aplicados["pads"].append(p["nombre"])
    if "ajustes" in elegidos:
        aplicados["ajustes"] = _fusionar_settings(home / "settings.xml", limpio["ajustes"])

    return {
        "aplicados": aplicados,
        "backup": str(backup) if backup else None,
        "version_origen": version_origen,
        "version_local": version_local,
        "aviso_version": aviso_version,
    }
