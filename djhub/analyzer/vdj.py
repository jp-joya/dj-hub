"""Lectura/escritura de la base de datos de VirtualDJ (database.xml).

- Lee el grid (Scan Bpm = segundos por beat, Phase = segundos del primer beat).
- Escribe energía y subgénero en campos de Tags y hot cues con nombre.
- Nunca toca BPM, tonalidad, puntos de automix ni cues que pusiste a mano.
VirtualDJ debe estar CERRADO: si está abierto, al salir sobrescribe el archivo.
"""
import json
import os
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from djhub.config import reemplazar as _reemplazar

KEEP_BACKUPS = 10


def _key(path):
    return os.path.normcase(os.path.normpath(str(path).replace("/", "\\")))


def documents_dir() -> str:
    """Carpeta Documentos real del usuario (puede estar movida a otro disco o a OneDrive)."""
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            guid = (ctypes.c_ubyte * 16)(*bytes.fromhex("D09AD3FD8F23AF46ADB46C85480369C7"))   # FOLDERID_Documents
            out = ctypes.c_wchar_p()
            fn = ctypes.windll.shell32.SHGetKnownFolderPath
            fn.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_wchar_p)]
            if fn(guid, 0, None, ctypes.byref(out)) == 0 and out.value:
                path = out.value
                ctypes.windll.ole32.CoTaskMemFree(out)
                return path
        except Exception:
            pass
    return os.path.join(os.path.expanduser("~"), "Documents")


def database_for(music_root, configured: str = "") -> str:
    """VirtualDJ guarda las canciones de cada disco en <disco>:\\VirtualDJ\\database.xml (y las del disco del
    sistema en Documentos, que se usa como último respaldo). Si la configurada está en otro disco que la música, se usa la del disco de la
    música cuando existe. -> ruta o ''."""
    root = os.path.splitdrive(str(music_root))[0].upper()
    if configured:
        if os.path.splitdrive(configured)[0].upper() == root and os.path.exists(configured):
            return configured
    if root:
        cand = os.path.join(root + os.sep, "VirtualDJ", "database.xml")
        if os.path.exists(cand):
            return cand
    if configured and os.path.exists(configured):
        return configured
    cand = os.path.join(documents_dir(), "VirtualDJ", "database.xml")
    return cand if os.path.exists(cand) else ""


def vdj_home(configured: str = "") -> Path | None:
    """Carpeta principal de VirtualDJ (registro `HomeFolder`; respaldo: `%LOCALAPPDATA%\\VirtualDJ` y
    `Documentos\\VirtualDJ`). Ahí viven `settings.xml`, `Mappers`, `Pads`, `MyLists`, skins, etc. -> carpeta o None.
    `configured` (`analyzer.virtualdj_home`) la fija a mano. Con `DJHUB_DATA` (pruebas, servidor de prueba)
    y sin carpeta fijada devuelve None: una prueba nunca escribe en el VirtualDJ real."""
    if configured:
        return Path(configured) if os.path.isdir(configured) else None
    if os.environ.get("DJHUB_DATA"):
        return None
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\VirtualDJ") as k:
                v = str(winreg.QueryValueEx(k, "HomeFolder")[0] or "").strip()
            if v and os.path.isdir(v):
                return Path(v)
        except Exception:
            pass
    cands = []
    if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        cands.append(Path(os.environ["LOCALAPPDATA"]) / "VirtualDJ")
    cands.append(Path(documents_dir()) / "VirtualDJ")
    existentes = [c for c in cands if c.is_dir()]
    for c in existentes:
        if (c / "settings.xml").is_file():
            return c
    return existentes[0] if existentes else None


def virtualdj_running():
    if os.name != "nt":
        return False
    try:
        out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True, timeout=3,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        return "virtualdj" in out.lower()
    except Exception:
        return False


class VdjDatabase:
    def __init__(self, path):
        self.path = Path(path)
        self.tree = ET.parse(self.path)
        self.root = self.tree.getroot()
        self.songs = {_key(s.get("FilePath", "")): s for s in self.root.findall("Song")}

    def relink(self, filepath, size, exists):
        """Si moviste el archivo (p.ej. de Nuevas a su carpeta de género), VirtualDJ
        conserva la entrada con la ruta vieja. La reconectamos: mismo nombre + tamaño
        y la ruta vieja ya no existe. Así no se pierden BPM, cues ni historial."""
        if self.song(filepath) is not None:
            return False
        name = _key(filepath).rsplit("\\", 1)[-1]
        for k, s in list(self.songs.items()):
            if k.rsplit("\\", 1)[-1] == name and s.get("FileSize") == str(size) \
                    and not exists(s.get("FilePath")):
                s.set("FilePath", str(filepath))
                del self.songs[k]
                self.songs[_key(filepath)] = s
                self.relinked = getattr(self, "relinked", 0) + 1
                return True
        return False

    def mover(self, pares) -> int:
        """Canciones que DJ hub movió de carpeta: `pares` = [(ruta_vieja, ruta_nueva)]. Cambia la ruta (y el tamaño,
        porque al mover se reescriben los tags) de su entrada, así no pierden BPM, cues ni historial. -> cuántas."""
        n = 0
        for vieja, nueva in pares:
            s = self.songs.get(_key(vieja))
            if s is None or _key(nueva) in self.songs:
                continue
            s.set("FilePath", str(nueva))
            try:
                s.set("FileSize", str(os.path.getsize(nueva)))
            except OSError:
                pass
            del self.songs[_key(vieja)]
            self.songs[_key(nueva)] = s
            n += 1
        return n

    def add_song(self, filepath, size, artist="", title="", length=0.0):
        """Crea la entrada de una canción que VirtualDJ todavía no vio (BPM y key los calcula él al cargarla)."""
        s = ET.SubElement(self.root, "Song", {"FilePath": str(filepath), "FileSize": str(size)})
        ET.SubElement(s, "Tags", {k: v for k, v in (("Author", artist), ("Title", title)) if v})
        if length:
            ET.SubElement(s, "Infos", {"SongLength": f"{length:.6f}"})
        self.songs[_key(filepath)] = s
        return s

    def song(self, filepath):
        return self.songs.get(_key(filepath))

    def grid(self, filepath):
        s = self.song(filepath)
        sc = s.find("Scan") if s is not None else None
        try:
            period = float(sc.get("Bpm"))
            phase = float(sc.get("Phase", "0"))
            if 0.2 < period < 1.0:
                return period, phase
        except (TypeError, ValueError, AttributeError):
            pass
        return None

    def cue_list(self, filepath):
        s = self.song(filepath)
        if s is None:
            return []
        return sorted((int(p.get("Num", "0")), round(float(p.get("Pos", "0")), 3))
                      for p in s.findall("Poi") if p.get("Type") == "cue")

    def apply(self, filepath, tags=None, cues=None):
        """tags: {campo: valor}. cues: [(num, nombre, pos)] reemplaza TODOS los cues."""
        s = self.song(filepath)
        if s is None:
            return False
        if tags:
            t = s.find("Tags")
            if t is None:
                t = ET.SubElement(s, "Tags")
            for k, v in tags.items():
                if v in (None, ""):
                    t.attrib.pop(k, None)
                else:
                    t.set(k, str(v))
        if cues is not None:
            for p in [p for p in s.findall("Poi") if p.get("Type") == "cue"]:
                s.remove(p)
            children = list(s)
            pos = max((i for i, c in enumerate(children) if c.tag in ("Poi", "Scan", "Infos", "Tags")),
                      default=len(children) - 1) + 1
            for num, name, t_s in cues:
                el = ET.Element("Poi", {"Name": name, "Pos": f"{t_s:.6f}", "Num": str(num), "Type": "cue"})
                s.insert(pos, el)
                pos += 1
        return True

    def set_tempo_key(self, filepath, bpm, anchor=None, key="", solo_key=False):
        """Sobrescribe el BPM (y el grid) y la tonalidad que detectó VirtualDJ con los de DJ hub.
        Tags Bpm/Key es lo que VirtualDJ muestra y usa (como si lo editaras a mano); en Scan se
        cambia el grid fijo y se quita el variable (BeatGrid), que traería el BPM equivocado.
        Con `solo_key` (BPM poco fiable) no se toca el BPM ni el grid: solo la tonalidad.
        -> True si cambió algo."""
        s = self.song(filepath)
        if s is None or (not solo_key and (not bpm or bpm <= 0)):
            return False
        period = f"{60.0 / bpm:.6f}" if bpm and not solo_key else None
        t = s.find("Tags")
        if t is None:
            t = ET.SubElement(s, "Tags")
        before = ET.tostring(s)
        if period:
            t.set("Bpm", period)
        if key:
            t.set("Key", key)
        sc = s.find("Scan")
        if sc is not None:
            if period:
                sc.set("Bpm", period)
                if anchor is not None:
                    sc.set("Phase", f"{anchor:.6f}")
                for a in ("BeatGrid", "Rigid", "AltBpm"):
                    sc.attrib.pop(a, None)
            if key:
                sc.set("Key", key)
        return ET.tostring(s) != before

    def save(self):
        stamp = time.strftime("%Y%m%d-%H%M%S")
        bdir = self.path.parent / "backups-djhub"
        bdir.mkdir(exist_ok=True)
        shutil.copy2(self.path, bdir / f"database-{stamp}.xml")
        for old in sorted(bdir.glob("database-*.xml"))[:-KEEP_BACKUPS]:
            try:
                old.unlink()
            except OSError:
                pass
        ET.indent(self.tree, space=" ")
        tmp = self.path.with_suffix(".xml.tmp")
        body = ET.tostring(self.root, encoding="utf-8", short_empty_elements=True)
        text = b'<?xml version="1.0" encoding="UTF-8"?>\n' + body + b"\n"
        with open(tmp, "wb") as f:  # VirtualDJ usa saltos de línea de Windows
            f.write(text.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        ET.parse(tmp)  # validar antes de reemplazar
        _reemplazar(tmp, self.path)
        return bdir / f"database-{stamp}.xml"


# ------------------------------------------------------- canciones movidas por DJ hub
def _p_pendientes() -> Path:
    from djhub import config as hubcfg
    return hubcfg.data_dir() / "vdj_rutas_pendientes.json"


def pendientes() -> list:
    """[(ruta_vieja, ruta_nueva)] que no se pudieron escribir porque VirtualDJ estaba abierto."""
    try:
        return [tuple(x) for x in json.loads(_p_pendientes().read_text("utf-8"))]
    except (OSError, ValueError):
        return []


def _guardar_pendientes(pares):
    p = _p_pendientes()
    if not pares:
        p.unlink(missing_ok=True)
        return
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(pares, ensure_ascii=False), "utf-8")
    _reemplazar(tmp, p)


def _juntar(viejos, nuevos):
    """Encadena movimientos: A→B y luego B→C queda A→C (VirtualDJ todavía tiene A)."""
    out = [list(x) for x in viejos]
    for a, b in nuevos:
        for x in out:
            if _key(x[1]) == _key(a):
                x[1] = str(b)
                break
        else:
            out.append([str(a), str(b)])
    return [x for x in out if _key(x[0]) != _key(x[1])]


def registrar_movidas(pares, music_root, configured: str = "") -> str:
    """DJ hub movió canciones (Biblioteca, deshacer, Sharing): cambia su ruta en `database.xml` (con backup) para que
    no pierdan cues ni historial. Con VirtualDJ abierto quedan pendientes y se escriben la próxima vez que esté
    cerrado. -> "ok", "pendiente" o "sin_vdj"."""
    db = database_for(music_root, configured)
    if not db:
        return "sin_vdj"
    todos = _juntar(pendientes(), pares)
    if not todos:
        return "ok"
    if virtualdj_running():
        _guardar_pendientes(todos)
        return "pendiente"
    d = VdjDatabase(db)
    if d.mover(todos):
        d.save()
    _guardar_pendientes([])
    return "ok"
