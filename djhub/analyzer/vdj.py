"""Lectura/escritura de la base de datos de VirtualDJ (database.xml).

- Lee el grid (Scan Bpm = segundos por beat, Phase = segundos del primer beat).
- Escribe energía y subgénero en campos de Tags y hot cues con nombre.
- Nunca toca BPM, tonalidad, puntos de automix ni cues que pusiste a mano.
VirtualDJ debe estar CERRADO: si está abierto, al salir sobrescribe el archivo.
"""
import os
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from pathlib import Path

KEEP_BACKUPS = 10


def _key(path):
    return os.path.normcase(os.path.normpath(str(path).replace("/", "\\")))


def database_for(music_root, configured: str = "") -> str:
    """VirtualDJ guarda las canciones de cada disco en <disco>:\\VirtualDJ\\database.xml (y las del disco del
    sistema en Documentos). Si la configurada está en otro disco que la música, se usa la del disco de la
    música cuando existe. -> ruta o ''."""
    root = os.path.splitdrive(str(music_root))[0].upper()
    if configured:
        if os.path.splitdrive(configured)[0].upper() == root and os.path.exists(configured):
            return configured
    if root:
        cand = os.path.join(root + os.sep, "VirtualDJ", "database.xml")
        if os.path.exists(cand):
            return cand
    return configured if configured and os.path.exists(configured) else ""


def virtualdj_running():
    if os.name != "nt":
        return False
    try:
        out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True,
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

    def set_tempo_key(self, filepath, bpm, anchor=None, key=""):
        """Sobrescribe el BPM (y el grid) y la tonalidad que detectó VirtualDJ con los de DJ hub.
        Tags Bpm/Key es lo que VirtualDJ muestra y usa (como si lo editaras a mano); en Scan se
        cambia el grid fijo y se quita el variable (BeatGrid), que traería el BPM equivocado.
        -> True si cambió algo."""
        s = self.song(filepath)
        if s is None or not bpm or bpm <= 0:
            return False
        period = f"{60.0 / bpm:.6f}"
        t = s.find("Tags")
        if t is None:
            t = ET.SubElement(s, "Tags")
        before = ET.tostring(s)
        t.set("Bpm", period)
        if key:
            t.set("Key", key)
        sc = s.find("Scan")
        if sc is not None:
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
        os.replace(tmp, self.path)
        return bdir / f"database-{stamp}.xml"
