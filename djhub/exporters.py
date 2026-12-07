"""Exportar el análisis a programas DJ y compartirlo con otras personas.

- rekordbox: archivo XML (Preferencias > Avanzado > rekordbox xml) con BPM, grid,
  hot cues con nombre, género y energía en el comentario.
- VirtualDJ: se escribe directo en database.xml (ver analyzer/library.py).
- Paquete .zip para compartir: canciones con el análisis en sus tags + XML de rekordbox +
  entradas de VirtualDJ + instaladores de doble clic. Quien lo recibe NO necesita DJ hub.

    python -m djhub export rekordbox [--out archivo.xml]
    python -m djhub export paquete [--carpeta Trance] [--sin-audio] [--out archivo.zip]
    python -m djhub import <paquete.zip>
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import shutil
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from urllib.parse import quote

from djhub import config as hubcfg

PACK_FORMAT = "djhub-pack"
PACK_VERSION = 2   # 2: incluye tonalidad y BPM/tonalidad para VirtualDJ
# colores de hot cue en rekordbox (A-H), parecidos a los de VirtualDJ/Serato
CUE_COLORS = [(40, 226, 20), (48, 90, 255), (255, 160, 0), (230, 40, 40), (255, 160, 0), (230, 40, 40), (230, 40, 40), (180, 50, 255)]
KIND = {".mp3": "MP3 File", ".m4a": "M4A File", ".aac": "AAC File", ".wav": "WAV File", ".flac": "FLAC File",
        ".aif": "AIFF File", ".aiff": "AIFF File", ".ogg": "OGG File"}


# ------------------------------------------------------------------ comunes
def load_cache() -> dict:
    from djhub.analyzer import cache
    return cache.load()


def save_cache(entries: dict):
    """Agrega/reemplaza estas entradas (nunca reescribe la caché entera desde una copia)."""
    from djhub.analyzer import cache
    cache.merge(entries)


def library_tracks(root: Path, folder: str | None = None, paths: list[str] | None = None) -> list[tuple[Path, dict]]:
    """Canciones analizadas que existen dentro de la biblioteca (opcional: una carpeta o una lista)."""
    cache, out = load_cache(), []
    base = (root / folder) if folder else root
    wanted = {os.path.normcase(p) for p in paths} if paths else None
    for k, v in cache.items():
        p = Path(k)
        if not v.get("cues") and not v.get("bpm"):
            continue
        if wanted is not None and os.path.normcase(k) not in wanted:
            continue
        try:
            p.relative_to(base)
        except ValueError:
            continue
        if any(part.startswith(("_", ".")) for part in p.relative_to(root).parts[:-1]):
            continue
        if p.exists():
            out.append((p, v))
    from djhub import config as hubcfg
    from djhub.analyzer import rekordbox_keys as rbk
    raw = hubcfg.load_raw({}) or {}
    if rbk.enabled(raw):
        out = [(p, rbk.apply(p, v, raw)) for p, v in out]
    return sorted(out, key=lambda x: str(x[0]).lower())


def split_name(p: Path) -> tuple[str, str]:
    return tuple(x.strip() for x in p.stem.split(" - ", 1)) if " - " in p.stem else ("", p.stem)


def genre_text(v: dict) -> str:
    from djhub.analyzer.track import genre_label
    return genre_label(v)


def tags_text(v: dict) -> str:
    """Tags libres de DJ hub como '#warmup #vocal' (van en Comentarios: se pueden buscar en el programa DJ)."""
    return " ".join("#" + t.replace(" ", "_") for t in v.get("tags") or [])


# ---------------------------------------------------------------- rekordbox
def location(p: Path) -> str:
    s = str(p.resolve()).replace("\\", "/")
    if not s.startswith("/"):
        s = "/" + s                       # D:/... -> /D:/...
    return "file://localhost" + quote(s, safe="/:")


def first_downbeat(v: dict) -> float:
    g = v.get("grid") or {}
    bpm = v.get("bpm") or 0
    if not bpm:
        return 0.0
    bar = 4 * 60.0 / bpm
    a = float(g.get("anchor", 0.0))
    while a < 0:
        a += bar
    while a - bar >= 0:
        a -= bar
    return round(a, 3)


def rekordbox_xml(root: Path, tracks: list[tuple[Path, dict]], out: Path) -> Path:
    dj = ET.Element("DJ_PLAYLISTS", Version="1.0.0")
    ET.SubElement(dj, "PRODUCT", Name="DJ hub", Version="1.0", Company="")
    coll = ET.SubElement(dj, "COLLECTION", Entries=str(len(tracks)))
    folders: dict[str, list[int]] = {}
    for i, (p, v) in enumerate(tracks, 1):
        artist, title = split_name(p)
        folder = p.relative_to(root).parts[0] if len(p.relative_to(root).parts) > 1 else ""
        energy = v.get("energia")
        comment = " · ".join(x for x in (f"Energy {energy}/10" if energy else "", genre_text(v), tags_text(v)) if x)
        t = ET.SubElement(coll, "TRACK", TrackID=str(i), Name=title, Artist=artist, Genre=folder,
                          Grouping=f"E{energy:02d}" if energy else "", Comments=comment,
                          Kind=KIND.get(p.suffix.lower(), "Audio File"), Size=str(p.stat().st_size),
                          TotalTime=str(int(round(v.get("duracion") or 0))), AverageBpm=f"{v.get('bpm') or 0:.2f}",
                          Location=location(p))
        _marks(t, v)
        folders.setdefault(folder or "Sin carpeta", []).append(i)
    _playlists(dj, folders)
    ET.indent(dj, space="  ")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    tmp.write_bytes(b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(dj, encoding="utf-8") + b"\n")
    hubcfg.reemplazar(tmp, out)
    return out


def rekordbox_path(raw: dict) -> Path:
    exp = raw.get("export") or {}
    if exp.get("rekordbox_xml"):
        return Path(exp["rekordbox_xml"]).expanduser()
    from djhub import config as hubcfg
    return hubcfg.base_dir(raw) / "_config" / "rekordbox.xml"


_XML_PATHS: dict = {}


def xml_paths(raw: dict) -> set:
    """Rutas (normcase) que están en el XML de rekordbox que generó DJ hub. Caché por fecha del archivo."""
    from urllib.parse import unquote
    p = rekordbox_path(raw)
    try:
        mt = p.stat().st_mtime
    except OSError:
        return set()
    if _XML_PATHS.get("key") == (str(p), mt):
        return _XML_PATHS["paths"]
    out = set()
    try:
        for _, el in ET.iterparse(str(p)):
            if el.tag == "TRACK" and el.get("Location"):
                s = unquote(el.get("Location").replace("file://localhost", "", 1))
                if len(s) > 2 and s[0] == "/" and s[2] == ":":       # /D:/... -> D:/...
                    s = s[1:]
                out.add(os.path.normcase(os.path.normpath(s)))
            el.clear()
    except (ET.ParseError, OSError):
        return set()
    _XML_PATHS.update(key=(str(p), mt), paths=out)
    return out


def export_rekordbox(raw: dict, out: Path | None = None, log=print) -> Path:
    root = Path(raw["music_root"])
    tracks = library_tracks(root)
    out = rekordbox_xml(root, tracks, out or rekordbox_path(raw))
    log(f"rekordbox: {len(tracks)} canciones en {out}")
    return out


def target(raw: dict) -> str:
    """Programa DJ al que se exporta: virtualdj | rekordbox | ninguno."""
    t = (raw.get("export") or {}).get("target")
    if t:
        return t
    return "virtualdj" if (raw.get("analyzer") or {}).get("virtualdj_db") else "ninguno"


# ------------------------------------------------------------------- paquete
TOKEN = "__CARPETA__"
SHARE_DIR = "Musica"


def write_share_tags(p: Path, v: dict, folder: str):
    """Deja el análisis dentro del archivo: lo leen rekordbox, Serato, Traktor, Mixxx, VirtualDJ..."""
    from mutagen.flac import FLAC
    from mutagen.id3 import COMM, GRP1, ID3, TBPM, TCON, TIT1, ID3NoHeaderError
    from mutagen.mp4 import MP4
    bpm, energy = v.get("bpm") or 0, v.get("energia")
    cues = " | ".join(f"{c['slot']} {c['nombre']} {int(c['pos'] // 60)}:{int(c['pos'] % 60):02d}" for c in v.get("cues") or [])
    comment = " · ".join(x for x in (f"Energy {energy}/10" if energy else "", genre_text(v), tags_text(v), cues) if x)
    group = f"E{energy:02d}" if energy else ""
    camelot = (v.get("key") or {}).get("camelot", "")
    if camelot:
        comment = f"{camelot} · {comment}" if comment else camelot
    ext = p.suffix.lower()
    try:
        if ext in (".m4a", ".mp4", ".aac"):
            f = MP4(str(p))
            if f.tags is None:
                f.add_tags()
            f.tags["\xa9gen"], f.tags["\xa9cmt"] = [folder], [comment]
            if bpm:
                f.tags["tmpo"] = [int(round(bpm))]
            if group:
                f.tags["\xa9grp"] = [group]
            if camelot:
                from mutagen.mp4 import MP4FreeForm
                f.tags["----:com.apple.iTunes:initialkey"] = [MP4FreeForm(camelot.encode())]
            f.save()
        elif ext == ".mp3":
            try:
                t = ID3(str(p))
            except ID3NoHeaderError:
                t = ID3()
            t.setall("TCON", [TCON(encoding=3, text=[folder])])
            t.setall("COMM", [COMM(encoding=3, lang="spa", desc="", text=[comment])])
            if bpm:
                t.setall("TBPM", [TBPM(encoding=3, text=[str(int(round(bpm)))])])
            if group:
                t.setall("TIT1", [TIT1(encoding=3, text=[group])])
                t.setall("GRP1", [GRP1(encoding=3, text=[group])])
            if camelot:
                from mutagen.id3 import TKEY
                t.setall("TKEY", [TKEY(encoding=3, text=[camelot])])
            t.save(str(p), v2_version=3)
        elif ext == ".flac":
            f = FLAC(str(p))
            f["genre"], f["comment"] = [folder], [comment]
            if bpm:
                f["bpm"] = [str(int(round(bpm)))]
            if group:
                f["grouping"] = [group]
            if camelot:
                f["initialkey"] = [camelot]
            f.save()
    except Exception:
        pass


def vdj_fragment(items: list) -> bytes:
    """Entradas <Song> de VirtualDJ con ruta __CARPETA__\\Musica\\... (el instalador la reemplaza)."""
    root = ET.Element("VirtualDJ_Database", Version="2026")
    for rel, v, size in items:
        artist, title = split_name(Path(rel))
        s = ET.SubElement(root, "Song", FilePath=TOKEN + "\\" + SHARE_DIR + "\\" + rel.replace("/", "\\"), FileSize=str(size))
        tags = {"Author": artist, "Title": title, "Genre": rel.split("/")[0], "User1": genre_text(v),
                "User2": f"{v['energia']:02d}" if v.get("energia") else "",
                # BPM y tonalidad de DJ hub: VirtualDJ los usa en vez de los que detecte él
                "Bpm": f"{60.0 / v['bpm']:.6f}" if v.get("bpm") else "", "Key": (v.get("key") or {}).get("key", "")}
        ET.SubElement(s, "Tags", {k: x for k, x in tags.items() if x})
        ET.SubElement(s, "Infos", SongLength=f"{v.get('duracion') or 0:.6f}")
        for c in v.get("cues") or []:
            ET.SubElement(s, "Poi", Name=c["nombre"], Pos=f"{max(0.0, c['pos']):.6f}", Num=str(c["slot"]), Type="cue")
    ET.indent(root, space=" ")
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="utf-8") + b"\n"


def _marks(t, v):
    if (v.get("key") or {}).get("key"):
        t.set("Tonality", v["key"]["key"])              # rekordbox: Tonalidad (ej. Am)
    if v.get("bpm"):
        ET.SubElement(t, "TEMPO", Inizio=f"{first_downbeat(v):.3f}", Bpm=f"{v['bpm']:.2f}", Metro="4/4", Battito="1")
    for c in v.get("cues") or []:
        n = int(c["slot"]) - 1
        if not 0 <= n <= 7:
            continue
        r, g, b = CUE_COLORS[n]
        pos = f"{max(0.0, c['pos']):.3f}"
        ET.SubElement(t, "POSITION_MARK", Name=c["nombre"], Type="0", Start=pos, Num=str(n), Red=str(r), Green=str(g), Blue=str(b))
        ET.SubElement(t, "POSITION_MARK", Name=c["nombre"], Type="0", Start=pos, Num="-1")   # memory cue


def _playlists(dj, folders):
    pls = ET.SubElement(dj, "PLAYLISTS")
    rootnode = ET.SubElement(pls, "NODE", Type="0", Name="ROOT", Count="1")
    hub = ET.SubElement(rootnode, "NODE", Type="0", Name="DJ hub", Count=str(len(folders)))
    for name, ids in sorted(folders.items()):
        n = ET.SubElement(hub, "NODE", Name=name, Type="1", KeyType="0", Entries=str(len(ids)))
        for i in ids:
            ET.SubElement(n, "TRACK", Key=str(i))


def _rekordbox_template(items) -> bytes:
    """XML de rekordbox con Location = file://localhost/__CARPETA__/Musica/... (el instalador la reemplaza)."""
    dj = ET.Element("DJ_PLAYLISTS", Version="1.0.0")
    ET.SubElement(dj, "PRODUCT", Name="DJ hub", Version="1.0", Company="")
    coll = ET.SubElement(dj, "COLLECTION", Entries=str(len(items)))
    folders = {}
    for i, it in enumerate(items, 1):
        v = it["analysis"]
        energy = v.get("energia")
        comment = " · ".join(x for x in (f"Energy {energy}/10" if energy else "", genre_text(v), tags_text(v)) if x)
        loc = "file://localhost/" + TOKEN + "/" + quote(f"{SHARE_DIR}/{it['file']}", safe="/")
        t = ET.SubElement(coll, "TRACK", TrackID=str(i), Name=it["title"], Artist=it["artist"], Genre=it["folder"],
                          Grouping=f"E{energy:02d}" if energy else "", Comments=comment,
                          Kind=KIND.get(Path(it["file"]).suffix.lower(), "Audio File"), Size=str(it["size"]),
                          TotalTime=str(int(round(v.get("duracion") or 0))), AverageBpm=f"{v.get('bpm') or 0:.2f}",
                          Location=loc)
        _marks(t, v)
        folders.setdefault(it["folder"], []).append(i)
    _playlists(dj, folders)
    ET.indent(dj, space="  ")
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(dj, encoding="utf-8") + b"\n"


def export_pack(raw: dict, out: Path | None = None, folder: str | None = None, paths: list | None = None,
                audio: bool = True, log=print) -> Path:
    """Paquete para compartir. Quien lo recibe NO necesita DJ hub: descomprime y da doble clic
    al instalador de su programa (VirtualDJ o rekordbox). Con DJ hub también se puede importar."""
    import tempfile
    root = Path(raw["music_root"])
    tracks = library_tracks(root, folder, paths)
    if not tracks:
        raise ValueError("No hay canciones analizadas para exportar en esa selección")
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M")
    from djhub import config as hubcfg
    out = out or hubcfg.base_dir(raw) / "_export" / f"DJhub-{(folder or 'biblioteca').replace(' ', '_')}-{stamp}.zip"
    out.parent.mkdir(parents=True, exist_ok=True)
    keep = ("duracion", "bpm", "grid", "aviso", "compases", "secciones", "cues", "features", "genero", "energia", "key",
            "version")
    items, vdj_items = [], []
    tmpdir = Path(tempfile.mkdtemp(prefix="djhub-pack-"))
    try:
        with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:     # el audio ya viene comprimido
            for p, v in tracks:
                rel = p.relative_to(root).as_posix()
                artist, title = split_name(p)
                fold = p.relative_to(root).parts[0]
                size = p.stat().st_size
                if audio:
                    tmp = tmpdir / p.name
                    shutil.copy2(p, tmp)
                    write_share_tags(tmp, v, fold)
                    size = tmp.stat().st_size
                    z.write(tmp, f"{SHARE_DIR}/{rel}")
                    tmp.unlink()
                items.append({"file": rel, "artist": artist, "title": title, "folder": fold, "size": size,
                              "included": audio, "analysis": {k: v[k] for k in keep if k in v}})
                vdj_items.append((rel, v, size))
            z.writestr("rekordbox.xml", _rekordbox_template(items))
            z.writestr("virtualdj.xml", vdj_fragment(vdj_items))
            for f in (Path(__file__).resolve().parent / "share").iterdir():
                data = f.read_bytes()
                if f.suffix in (".bat", ".txt", ".ps1"):
                    data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
                z.writestr(f.name, data)
            manifest = {"format": PACK_FORMAT, "version": PACK_VERSION, "created": stamp, "tracks": items}
            z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1))
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    log(f"Paquete: {len(items)} canciones {'con' if audio else 'sin'} audio -> {out}")
    return out


def _find_local(root: Path, item: dict):
    """Para paquetes sin audio: busca la canción en la biblioteca por nombre y duración."""
    from djhub.core import organizer as om
    want = om.make_entry(item["artist"], item["title"], item["analysis"].get("duracion") or 0)
    for f in root.rglob("*" + Path(item["file"]).suffix):
        if any(part.startswith("_") for part in f.relative_to(root).parts[:-1]):
            continue
        a, t = split_name(f)
        e = om.make_entry(a, t, item["analysis"].get("duracion") or 0)
        if e["core"] == want["core"] and e["ver"] == want["ver"]:
            return f
    return None


def import_pack(raw: dict, pack: Path, log=print) -> dict:
    """Copia las canciones (si vienen) a la biblioteca y agrega su análisis. -> resumen"""
    from djhub.analyzer.library import ANALYSIS_VERSION
    root = Path(raw["music_root"])
    res = {"importadas": 0, "ya_estaban": 0, "sin_archivo": 0, "rutas": []}
    cache = {}
    with zipfile.ZipFile(pack) as z:
        man = json.loads(z.read("manifest.json"))
        if man.get("format") != PACK_FORMAT:
            raise ValueError("No es un paquete de DJ hub")
        for it in man["tracks"]:
            rel = Path(*it["file"].split("/"))
            dest = root / rel
            if it.get("included"):
                if dest.exists() and dest.stat().st_size == it["size"]:
                    res["ya_estaban"] += 1
                else:
                    if dest.exists():
                        dest = dest.with_name(f"{dest.stem} (compartida){dest.suffix}")
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with z.open(f"{SHARE_DIR}/" + it["file"]) as src, open(dest, "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    res["importadas"] += 1
            else:
                found = dest if dest.exists() else _find_local(root, it)
                if not found:
                    res["sin_archivo"] += 1
                    log(f"  no la tengo: {it['file']}")
                    continue
                dest = found
                res["ya_estaban"] += 1
            st = dest.stat()
            cache[str(dest)] = {**it["analysis"], "version": ANALYSIS_VERSION, "size": st.st_size, "mtime": st.st_mtime,
                                "compartida": True}
            res["rutas"].append(str(dest))
    save_cache(cache)
    log(f"Importadas {res['importadas']}, ya estaban {res['ya_estaban']}, sin archivo {res['sin_archivo']}")
    return res


# ---------------------------------------------------------------------- CLI
def main_export(argv=None):
    ap = argparse.ArgumentParser(prog="djhub export")
    ap.add_argument("tipo", choices=["rekordbox", "paquete"])
    ap.add_argument("--out")
    ap.add_argument("--carpeta", help="solo una carpeta de género (paquete)")
    ap.add_argument("--sin-audio", action="store_true", help="solo el análisis; quien lo importe ya tiene las canciones")
    a = ap.parse_args(argv)
    raw = hubcfg.load_raw(None)
    if not raw:
        sys.exit("Primero configura DJ hub")
    if a.tipo == "rekordbox":
        export_rekordbox(raw, Path(a.out) if a.out else None)
    else:
        export_pack(raw, Path(a.out) if a.out else None, a.carpeta, audio=not a.sin_audio)
    return 0


def main_import(argv=None):
    ap = argparse.ArgumentParser(prog="djhub import")
    ap.add_argument("paquete")
    a = ap.parse_args(argv)
    raw = hubcfg.load_raw(None)
    if not raw:
        sys.exit("Primero configura DJ hub")
    import_pack(raw, Path(a.paquete))
    after_import(raw)
    return 0


def after_import(raw: dict, log=print):
    """Lleva lo importado al programa DJ elegido."""
    t = target(raw)
    if t == "rekordbox":
        export_rekordbox(raw, log=log)
    elif t == "virtualdj":
        from djhub.analyzer import library, vdj
        if vdj.virtualdj_running():
            log("VirtualDJ está abierto: ciérralo y corre  python -m djhub analyze --solo-escribir")
        else:
            library.main(["--solo-escribir"])
