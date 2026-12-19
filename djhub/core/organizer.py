#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
djhub.core.organizer - descarga y organiza musica nueva (DJ / electronica) SIN IA.

Uso:  python -m djhub organize <comando>

Comandos:
  init                 crea config.json
  doctor               revisa que esten yt-dlp, ffmpeg, mutagen
  run <url|archivo>    playlist -> descarga -> equivalentes YouTube -> organiza
  process              organiza lo que ya esta en la carpeta de descargas
  apply <decisiones>   aplica las respuestas de la cola de revision (la IA o tu)
  reclassify           re-clasifica la carpeta por defecto con la config actual

Las dudas NO se resuelven a ciegas: van a _config/review.json.
Nada se borra: las copias van a _papelera (salvo --hard-delete).
"""
from __future__ import annotations

import argparse
import copy
import datetime
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.request
from pathlib import Path

try:
    import mutagen
    from mutagen.flac import FLAC, Picture
    from mutagen.id3 import APIC, ID3, TCON, TIT2, TPE1, ID3NoHeaderError
    from mutagen.mp4 import MP4, MP4Cover
except ImportError:
    sys.exit("Falta mutagen:  pip install mutagen")

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from djhub import config as hubcfg
from djhub.core import genres as G

AUDIO_EXT = {".mp3", ".m4a", ".flac", ".wav", ".webm", ".opus", ".ogg", ".aac", ".aif", ".aiff", ".wma"}
CONVERT_EXT = {".webm", ".opus"}
BRACKET = re.compile(r"[\(\[]([^)\]]*)[\)\]]")

DEFAULTS = {
    "music_root": "",
    "base_dir": "",        # carpeta de _config/_descargas/_papelera/_export (vacío = music_root)
    "inbox": "Nuevas",
    "work_dir": "_descargas",
    "trash_dir": "_papelera",
    "config_dir": "_config",
    "exclude": [],
    "genres": [],          # opcional (formato antiguo); los géneros salen del analizador, ver core/genres.py
    "aliases": {},
    "omit_artists": [],
    "strip_labels": [],
    "audio_format": "m4a",
    "audio_bitrate": "256k",
    "min_duration_s": 31,
    "dup_tolerance_s": 2,
    "yt_duration_tolerance_s": 3,
    "yt_candidates": 8,
    "parallel_downloads": 5,
    "notify_done": True,       # aviso de Windows al terminar un trabajo largo con la ventana en segundo plano
    "yt_umbral": 8.0,        # puntaje minimo (youtube.score) para bajar solo un equivalente que no es "exacta"
    "yt_max_diff_s": 120,
    "yt_dur_max_s": 540,     # sin duracion de SoundCloud, un equivalente mas largo (s) no se baja solo
    "strip_patterns": [],
}

C: dict = {}  # contexto global (config + rutas)


# ----------------------------------------------------------------- utilidades
def say(*a):
    print(*a, flush=True)


def die(msg):
    raise SystemExit(f"ERROR: {msg}")


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[\W_]+", "", s.casefold())


def safe_name(s: str) -> str:
    s = s.replace("/", "-").replace("*", "!")
    s = re.sub(r'[?:"<>|\\]', "", s)
    return re.sub(r"\s+", " ", s).strip(" .")[:180]


def ytdlp_cmd():
    if os.environ.get("DJHUB_YTDLP"):          # pruebas: un yt-dlp falso
        return [sys.executable, os.environ["DJHUB_YTDLP"]]
    exe = shutil.which("yt-dlp")
    return [exe] if exe else [sys.executable, "-m", "yt_dlp"]


def fetch(url: str, timeout=20) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    return urllib.request.urlopen(req, timeout=timeout).read()


# ------------------------------------------------------------------ config
def setup(cfg_path=None):
    p = Path(cfg_path) if cfg_path else hubcfg.config_path()
    if not p.exists():
        die(f"No existe {p}. Abre la app para configurarla o corre:  python -m djhub organize init")
    raw = json.loads(p.read_text("utf-8"))
    cfg = {**DEFAULTS, **raw}
    root = Path(cfg["music_root"]).expanduser()
    if not root.is_dir():
        die(f"music_root no existe: {root}")
    inbox = root / cfg["inbox"]
    if not inbox.exists():
        for alt in ("Nuevas", "Nueva", "New", "Inbox"):
            if (root / alt).exists():
                inbox = root / alt
                break
    inbox.mkdir(parents=True, exist_ok=True)
    base = hubcfg.base_dir(cfg)
    base.mkdir(parents=True, exist_ok=True)
    C.update(cfg=cfg, raw=raw, cfg_path=p, root=root, inbox=inbox, base=base,
             cfgdir=base / cfg["config_dir"], work=base / cfg["work_dir"], trash=base / cfg["trash_dir"],
             export=base / "_export")
    C["cfgdir"].mkdir(exist_ok=True)
    C["genre"] = G.settings(cfg)
    defaults = [g for g in cfg.get("genres") or [] if g.get("default")]
    C["default_genre"] = defaults[0] if defaults else {"folder": C["genre"]["fallback"], "tag": ""}


def music_folders():
    """Carpetas de género que existen en la biblioteca (sin la bandeja, _ocultas ni excluidas)."""
    return G.music_folders(C["root"], C["inbox"], C["cfg"].get("exclude", []))


def folder_options():
    fams = [G.folder_for(f, C["genre"]) for f in C["genre"]["families"]]
    return list(dict.fromkeys(music_folders() + fams))


def save_raw():
    tmp = C["cfg_path"].with_suffix(".tmp")
    tmp.write_text(json.dumps(C["raw"], ensure_ascii=False, indent=2), "utf-8")
    hubcfg.reemplazar(tmp, C["cfg_path"])


def genre_by_folder(folder):
    for g in C["cfg"].get("genres") or []:
        if g["folder"] == folder:
            return g
    return {"folder": folder, "tag": "" if folder == C["default_genre"]["folder"] else folder}


def jload(path: Path, default):
    try:
        return json.loads(path.read_text("utf-8"))
    except Exception:
        return default


def jsave(path: Path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")


# ------------------------------------------------------------------- audio
def audio_files(folder: Path, recursive=False):
    it = folder.rglob("*") if recursive else folder.iterdir()
    return [p for p in it if p.is_file() and p.suffix.lower() in AUDIO_EXT]


def ffprobe_info(p: Path) -> dict:
    d = {"duration": 0.0, "artist": "", "title": "", "album": "", "genre": "", "label": ""}
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(p)],
                             capture_output=True, text=True, encoding="utf-8", errors="replace")
        j = json.loads(out.stdout or "{}")
        d["duration"] = float(j.get("format", {}).get("duration") or 0)
        tags = {k.lower(): v for k, v in (j.get("format", {}).get("tags") or {}).items()}
        for s in j.get("streams", []):
            for k, v in (s.get("tags") or {}).items():
                tags.setdefault(k.lower(), v)
        d.update(artist=tags.get("artist", ""), title=tags.get("title", ""), album=tags.get("album", ""),
                 genre=tags.get("genre", ""), label=tags.get("publisher", tags.get("label", "")))
    except Exception:
        pass
    return d


def read_info(p: Path) -> dict:
    try:
        f = mutagen.File(str(p), easy=True)
        if f is not None and getattr(f, "info", None) and f.info.length:
            d = {"duration": float(f.info.length), "artist": "", "title": "", "album": "", "genre": "", "label": ""}
            for k in ("artist", "title", "album", "genre"):
                v = f.tags.get(k) if f.tags else None
                d[k] = v[0] if v else ""
            return d
    except Exception:
        pass
    return ffprobe_info(p)


def has_cover(p: Path) -> bool:
    try:
        ext = p.suffix.lower()
        if ext in (".m4a", ".mp4"):
            return bool((MP4(str(p)).tags or {}).get("covr"))
        if ext == ".mp3":
            return bool(ID3(str(p)).getall("APIC"))
        if ext == ".flac":
            return bool(FLAC(str(p)).pictures)
    except Exception:
        pass
    return False


def embed_cover(p: Path, data: bytes):
    mime = "image/jpeg" if data[:3] == b"\xff\xd8\xff" else "image/png"
    ext = p.suffix.lower()
    if ext in (".m4a", ".mp4"):
        f = MP4(str(p))
        fmt = MP4Cover.FORMAT_JPEG if mime == "image/jpeg" else MP4Cover.FORMAT_PNG
        f["covr"] = [MP4Cover(data, imageformat=fmt)]
        f.save()
    elif ext == ".mp3":
        try:
            t = ID3(str(p))
        except ID3NoHeaderError:
            t = ID3()
        t.delall("APIC")
        t.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=data))
        t.save(str(p), v2_version=3)
    elif ext == ".flac":
        f = FLAC(str(p))
        pic = Picture()
        pic.data, pic.type, pic.mime = data, 3, mime
        f.clear_pictures()
        f.add_picture(pic)
        f.save()
    else:
        raise ValueError("formato sin soporte de caratula")


def write_tags(p: Path, artist: str, title: str, genre: str) -> bool:
    ext = p.suffix.lower()
    try:
        if ext in (".m4a", ".mp4"):
            f = MP4(str(p))
            if f.tags is None:
                f.add_tags()
            f.tags["\xa9nam"], f.tags["\xa9gen"] = [title], [genre]
            if artist:
                f.tags["\xa9ART"] = [artist]
            else:
                f.tags.pop("\xa9ART", None)
            for k in ("\xa9cmt", "desc", "ldes"):
                f.tags.pop(k, None)
            f.save()
        elif ext == ".mp3":
            try:
                t = ID3(str(p))
            except ID3NoHeaderError:
                t = ID3()
            t.setall("TIT2", [TIT2(encoding=3, text=[title])])
            t.setall("TCON", [TCON(encoding=3, text=[genre])])
            if artist:
                t.setall("TPE1", [TPE1(encoding=3, text=[artist])])
            else:
                t.delall("TPE1")
            t.delall("COMM")
            t.save(str(p), v2_version=3)
        elif ext == ".flac":
            f = FLAC(str(p))
            f["title"], f["genre"] = [title], [genre]
            if artist:
                f["artist"] = [artist]
            elif "artist" in f:
                del f["artist"]
            for k in ("comment", "description"):
                if k in f:
                    del f[k]
            f.save()
        else:
            return False
        return True
    except Exception as e:
        say(f"  ! no pude escribir tags en {p.name}: {e}")
        return False


# ------------------------------------------------------- nombres y titulos
FULLWIDTH = str.maketrans({"，": ",", "、": ",", "；": ";", "（": "(", "）": ")", "［": "[", "］": "]", "｜": "|",
                           "：": ":", "＆": "&", "　": " ", "｛": "{", "｝": "}"})


def asciify(s: str) -> str:
    """signos de ancho completo (，（）｜…) -> ASCII"""
    return (s or "").translate(FULLWIDTH)


JUNK = [
    r"[_\s]*spotdown\.org", r"soundcloudmate", r"\s*-\(p\)", r"^\s*free\s*(dl|download)\s*[|:\-]\s*",
    r"\s*[\(\[]\s*free\s*(dl|download)\s*[\)\]]",
    r"\s*[\(\[]\s*(official[^)\]]*|lyric[^)\]]*|visuali[sz]er|audio|video oficial|hd|hq|premiere)\s*[\)\]]",
    r"\s*[\(\[]\s*out\s+(now|on)\b[^)\]]*[\)\]]",                     # (Out on Spotify) (Out Now on Beatport)
    r"\s*[\(\[]\s*(available|streaming|listen|buy)\s+(now\s+)?(on|at)\b[^)\]]*[\)\]]",
    r"\s*\{[^}]*\}",                                                      # {codigo de catalogo}
    r"\s*\[[A-Za-z]{1,6}[- ]?\d{1,4}\]", r"\s*-\s*topic\s*$",
]


def clean_junk(s: str) -> str:
    s = re.sub(r"\s+[–—]\s+", " - ", asciify(s))   # "Astrix – Deep Jungle Walk" -> "Astrix - ..."
    for pat in JUNK + list(C["cfg"].get("strip_patterns", [])):
        s = re.sub(pat, "", s, flags=re.I)
    for lab in C["cfg"].get("strip_labels", []):
        s = re.sub(r"\s*[\(\[]\s*" + re.escape(lab) + r"\s*[\)\]]", "", s, flags=re.I)
    s = re.sub(r"\s*\[[A-Za-z0-9_-]{6,20}\]\s*$", "", s)  # ' [id]' de yt-dlp
    return re.sub(r"\s+", " ", s).strip(" -_")


def file_id(name: str):
    m = re.search(r"\[([A-Za-z0-9_-]{6,20})\]\.[A-Za-z0-9]+$", name)
    return m.group(1) if m else None


def fix_artist(a: str) -> str:
    a = re.sub(r"\s*-\s*topic\s*$", "", asciify(a), flags=re.I).strip()
    a = re.sub(r"\s*;\s*", ", ", a)
    if not a:
        return ""
    amap = {norm(k): v for k, v in C["cfg"]["aliases"].items()}
    omit = {norm(x) for x in C["cfg"]["omit_artists"]}
    if norm(a) in amap:
        a = amap[norm(a)]
    parts = re.split(r"(\s*,\s*|\s*&\s*)", a)
    out = []
    for i in range(0, len(parts), 2):
        name = parts[i].strip()
        name = amap.get(norm(name), name)
        if not name or norm(name) in omit:
            continue
        sep = parts[i - 1] if i > 0 else ""
        out.append((sep.strip(), name))
    res = ""
    for i, (sep, name) in enumerate(out):
        res += ("" if i == 0 else (", " if sep == "," else " & ")) + name
    return res


def split_title(t: str):
    groups = BRACKET.findall(t)
    core = BRACKET.sub(" ", t)
    ver = norm(" ".join(groups))
    if ver in ("original", "originalmix"):
        ver = ""
    return norm(core) or norm(t), ver


def artist_set(a: str):
    return {norm(x) for x in re.split(r"\s*(?:,|;|&|\bfeat\.?|\bft\.?|\bx\b|\band\b)\s*", asciify(a), flags=re.I) if norm(x)}


def make_entry(artist, title, dur):
    core, ver = split_title(title)
    return {"core": core, "ver": ver, "dur": dur, "artists": artist_set(artist)}


def entries_for(p: Path, artist: str, title: str, dur: float) -> list:
    """Formas de nombrar una canción que llega: la de los metadatos y la del nombre de archivo tal cual
    (sin el [id]). Si se organiza sin limpiar nombres queda con la segunda, y la copia que ya tienes
    puede tener cualquiera de las dos: hay que comparar ambas para no dejar repetidas."""
    out = [make_entry(artist, title, dur)]
    stem = re.sub(r"\s*\[[A-Za-z0-9_-]{6,20}\]$", "", p.stem)
    a, t = (stem.split(" - ", 1) if " - " in stem else ("", stem))
    a, t = strip_artist_prefix(fix_artist(asciify(a)), clean_junk(t))
    e = make_entry(a, t, dur)
    if (e["core"], e["ver"], e["artists"]) != (out[0]["core"], out[0]["ver"], out[0]["artists"]):
        out.append(e)
    return out


def find_dup(entries: list, pool):
    return next((c for c in pool if any(is_dup(e, c) for e in entries)), None)


def is_dup(a, b):
    if a["core"] != b["core"] or a["ver"] != b["ver"]:
        return False
    if abs(a["dur"] - b["dur"]) > C["cfg"]["dup_tolerance_s"]:
        return False
    return not (a["artists"] and b["artists"] and not (a["artists"] & b["artists"]))


def maybe_leftover(a, b):
    """misma cancion y artista compatible, version distinta, una es radio edit / mixed."""
    if a["core"] != b["core"] or a["ver"] == b["ver"]:
        return False
    if a["artists"] and b["artists"] and not (a["artists"] & b["artists"]):
        return False
    return any(k in v for v in (a["ver"], b["ver"]) for k in ("radioedit", "mixed"))


def strip_artist_prefix(artist: str, title: str):
    """'Artista - Titulo' con artista ya conocido: no duplicar (usa el lado izquierdo, que suele ser el mas completo)."""
    while " - " in title:
        left, right = [x.strip() for x in title.split(" - ", 1)]
        la, aa = artist_set(left), artist_set(artist)
        if right and la and (not aa or la & aa or la >= aa):
            artist, title = left, right
        else:
            break
    return artist, title


def drop_extended(title: str) -> str:
    return re.sub(r"\s*[\(\[][^)\]]*\bextended\b[^)\]]*[\)\]]", "", title, flags=re.I).strip()


def _names_from_meta(m: dict):
    artist, title, src = asciify(m.get("artist", "")), clean_junk(m["title"]), "meta"
    if not m.get("artist_is_publisher") and " - " in title:
        artist, title = [x.strip() for x in title.split(" - ", 1)]
        src = "titulo"
    return artist, title, src


def meta_entry(m: dict):
    """Entrada comparable (como las de collection_index) a partir de los metadatos de una descarga."""
    artist, title, _ = _names_from_meta(m)
    artist, title = strip_artist_prefix(artist, title)
    return make_entry(fix_artist(artist), clean_junk(title), m.get("sc_dur") or m.get("duration") or 0)


def resolve_names(p: Path, info: dict, meta: dict):
    """-> (artista, titulo, origen)"""
    m = meta.get(file_id(p.name) or "")
    if m and m.get("title"):
        artist, title, src = _names_from_meta(m)
    else:
        t = clean_junk(info["title"] or p.stem)
        if " - " in t:
            artist, title = [x.strip() for x in t.split(" - ", 1)]
            src = "titulo"
        else:
            artist, title, src = asciify(info["artist"]), t, "tag"
    artist, title = strip_artist_prefix(artist, title)
    title = clean_junk(title)
    if m and m.get("dur_mismatch"):  # version de YouTube distinta a la de SoundCloud: no dejar 'Extended'
        title = drop_extended(title) or title
    return fix_artist(artist), title, src


# ------------------------------------------------------------------ genero
def _family_of(folder: str) -> str:
    """Familia de una carpeta (la misma, salvo que la hayas renombrado o fusionado)."""
    S = C["genre"]
    for fam in S["families"]:
        if G.folder_for(fam, S) == folder:
            return fam
    return folder


def route(artist: str, title: str, info: dict, fname: str, styles=None, features=None, path=None):
    """-> (carpeta, ambiguo, motivo).
    1) artistas/palabras que tú enseñaste en la revisión; 2) lo aprendido de cómo tienes organizada tu
    biblioteca (core/learn.py); 3) las familias fijas de estilos. Sin análisis: solo palabras clave."""
    # el tag de género que ya trae el archivo no cuenta: suele venir de otra herramienta (o de esta misma)
    text = " ".join([artist, title, info.get("label", ""), fname])
    bpm = (features or {}).get("bpm")
    d = G.decide(styles, text, C["genre"], bpm)
    if d["family"] and d["confident"] and "palabra:" in d["why"] and d["why"].startswith("palabra:"):
        return d["folder"], False, d["why"]               # lo enseñado a mano manda
    p = None
    if styles and features and C["genre"].get("learn", True):
        from djhub.core import learn
        p = learn.predict(styles, features, path, artist=(artist + " - " + title) if artist else fname)
    if p and bpm and not G.tempo_ok(_family_of(p["folder"]), bpm):
        p = None                     # lo aprendido no puede mandar a Hardcore algo de 140 BPM (tu carpeta pudo tener errores)
    if p and d["family"] and d["confident"] and not p.get("artista_fuerte") \
            and d["folder"].casefold() not in {c.casefold() for c in p.get("carpetas") or []}:
        # el estilo es claro, pero no tienes carpeta con ejemplos de ese género: lo parecido que hay no sirve
        return d["folder"], True, f"Parece {d['family']} y no tienes esa carpeta con canciones"
    if p:
        why = "parecidas en tu biblioteca: " + ", ".join(f"{f} {int(s * 100)}%" for f, s in p["top"])
        if p.get("artista"):
            why += f"; el artista tiene {p['artista'][1]} en tu biblioteca"
        if p["share"] >= C["genre"].get("learn_min_share", 0.7):
            return p["folder"], False, why
        if d["family"] and d["folder"] == p["folder"]:
            return p["folder"], False, why + "; coincide con el estilo"
        return p["folder"], True, why
    if not d["family"]:
        return C["default_genre"]["folder"], bool(styles), d["why"]
    return d["folder"], not d["confident"], d["why"]


# ------------------------------------------------------------- coleccion
def collection_index():
    cache_p = C["cfgdir"] / "index.json"
    cache = jload(cache_p, {})
    new, out = {}, []
    for name in music_folders():
        folder = C["root"] / name
        for f in audio_files(folder, recursive=True):
            st = f.stat()
            key = str(f.relative_to(C["root"]))
            c = cache.get(key)
            dur = c["dur"] if c and c["mtime"] == st.st_mtime and c["size"] == st.st_size else read_info(f)["duration"]
            new[key] = {"mtime": st.st_mtime, "size": st.st_size, "dur": dur}
            stem = f.stem
            if " - " in stem:
                a, t = stem.split(" - ", 1)
            else:
                a, t = "", stem
            e = make_entry(a, t, dur)
            e["path"] = f
            out.append(e)
    jsave(cache_p, new)
    return out


def count_collection():
    return {name: len(audio_files(C["root"] / name, recursive=True)) for name in music_folders()}


def trash_file(p: Path, hard=False):
    if hard:
        p.unlink()
        return None
    d = C["trash"] / datetime.date.today().isoformat()
    d.mkdir(parents=True, exist_ok=True)
    t, n = d / p.name, 1
    while t.exists():
        t = d / f"{p.stem}_{n}{p.suffix}"
        n += 1
    shutil.move(str(p), str(t))
    return t


# ------------------------------------------------------------ meta / review
def load_meta():
    return jload(C["cfgdir"] / "meta.json", {})


def save_meta(m):
    jsave(C["cfgdir"] / "meta.json", m)


def load_review():
    return [i for i in jload(C["cfgdir"] / "review.json", []) if i.get("type") == "yt" or Path(i.get("path", "")).exists()]


def save_review(items):
    jsave(C["cfgdir"] / "review.json", items)


def add_review(items, item):
    item["key"] = hashlib.md5((item["type"] + str(item.get("path") or item.get("sc_id"))).encode()).hexdigest()[:6]
    items[:] = [i for i in items if i["key"] != item["key"]]
    items.append(item)


# ------------------------------------------------------------------ process
def in_progress(inbox: Path, wait: bool):
    bad = [p.name for p in inbox.iterdir() if p.is_file() and (p.suffix.lower() in (".part", ".ytdl", ".tmp"))]
    bad += [p.name for p in audio_files(inbox) if p.stat().st_size == 0]
    if wait and not bad:
        a = {p: p.stat().st_size for p in audio_files(inbox)}
        time.sleep(3)
        bad += [p.name for p, s in a.items() if p.exists() and p.stat().st_size != s]
    return bad


def safe_remove(p: Path):
    """borra; si el sistema no deja (permisos), lo manda a _papelera"""
    try:
        p.unlink()
    except OSError:
        trash_file(p)


_FFMPEG = None


def ffmpeg_exe() -> str:
    """ffmpeg con codificador AAC. Algunas instalaciones (p. ej. la de MSYS2) no lo traen y la conversión
    de webm/opus a m4a fallaba; en ese caso se usa el ffmpeg completo que trae imageio-ffmpeg."""
    global _FFMPEG
    if _FFMPEG:
        return _FFMPEG
    exe = shutil.which("ffmpeg") or "ffmpeg"
    try:
        enc = subprocess.run([exe, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=15).stdout
        ok = " aac " in enc
    except Exception:
        ok = False
    if not ok:
        try:
            import imageio_ffmpeg
            exe = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            pass
    _FFMPEG = exe
    return exe


def convert(p: Path) -> Path:
    cfg = C["cfg"]
    tmp = p.with_name(p.stem + ".conv.tmp." + cfg["audio_format"])
    r = subprocess.run([ffmpeg_exe(), "-v", "error", "-y", "-i", str(p), "-vn", "-map_metadata", "-1",
                        "-c:a", "aac", "-b:a", cfg["audio_bitrate"], str(tmp)], capture_output=True, text=True)
    if r.returncode != 0 or not tmp.exists():
        tmp.unlink(missing_ok=True)
        raise RuntimeError("ffmpeg fallo: " + r.stderr.strip()[:200])
    d0, d1 = ffprobe_info(p)["duration"], ffprobe_info(tmp)["duration"]
    if abs(d0 - d1) > 1.5:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"duracion distinta tras convertir ({d0:.1f}s vs {d1:.1f}s)")
    final = p.with_suffix("." + cfg["audio_format"])
    if final.exists():
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"ya existe {final.name}")
    safe_remove(p)
    tmp.rename(final)
    return final


def process(dry=False, wait=True, hard=False, covers=True):
    cfg, inbox = C["cfg"], C["inbox"]
    busy = in_progress(inbox, wait)
    if busy:
        die("Hay una descarga en curso (no toco nada): " + ", ".join(busy[:5]))
    meta, review = load_meta(), load_review()
    before = count_collection()
    files = sorted(audio_files(inbox), key=lambda p: p.stat().st_size, reverse=True)
    coll = collection_index()
    rep = {"moved": [], "dups": [], "previews": [], "leftovers": [], "conflicts": [], "errors": [],
           "no_artist": [], "genre_doubt": [], "default_routed": [], "version_diff": []}
    batch = []
    plan = []
    for p in files:
        info = read_info(p)
        m = meta.get(file_id(p.name) or "")
        short = info["duration"] < cfg["min_duration_s"] or (m and m.get("source") != "youtube" and m.get("duration") and m["duration"] - info["duration"] > 25)
        if short:
            rep["previews"].append(p.name)
            continue
        if m and m.get("source") == "youtube" and m.get("sc_dur") and abs(info["duration"] - m["sc_dur"]) > cfg["yt_duration_tolerance_s"]:
            meta[file_id(p.name)] = m = {**m, "dur_mismatch": True}
            rep["version_diff"].append(f"{p.name}: YouTube {info['duration']:.0f}s vs SoundCloud {m['sc_dur']:.0f}s")
        artist, title, src = resolve_names(p, info, meta)
        ents = entries_for(p, artist, title, info["duration"])
        e = ents[0]
        dup = find_dup(ents, coll + batch)
        if dup:
            rep["dups"].append(f"{p.name}  (copia de: {dup['path'].parent.name}/{dup['path'].name})")
            if not dry:
                trash_file(p, hard)
            continue
        for c in coll + batch:
            if maybe_leftover(e, c):
                rep["leftovers"].append(f"{p.name}  ~  {c['path'].name}")
                break
        e["path"] = p
        batch.append(e)
        plan.append((p, info, artist, title, src, m))

    for p, info, artist, title, src, m in plan:
        folder, ambiguous, why = route(artist, title, info, p.name)
        if dry:
            say(f"  [dry] {p.name} -> {folder}/{(artist + ' - ' if artist else '') + title}  ({why or 'por defecto'})")
            continue
        try:
            src_p = convert(p) if p.suffix.lower() in CONVERT_EXT else p
            ext = src_p.suffix.lower()
            g = genre_by_folder(folder)
            if not write_tags(src_p, artist, title, g["tag"]):
                rep["errors"].append(f"{p.name}: sin soporte de tags ({ext}); se movio igual")
            if covers and m and m.get("artwork") and not has_cover(src_p):
                try:
                    embed_cover(src_p, fetch(m["artwork"]))
                except Exception as ex:
                    rep["errors"].append(f"{p.name}: caratula no descargada ({ex})")
            name = safe_name((artist + " - " if artist else "") + title) + ext
            dest_dir = C["root"] / folder
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest = dest_dir / name
            if dest.exists():
                rep["conflicts"].append(f"{src_p.name} -> ya existe {dest.name}")
                continue
            shutil.move(str(src_p), str(dest))
        except Exception as ex:
            rep["errors"].append(f"{p.name}: {ex}")
            continue
        rep["moved"].append((p.name, folder, dest.name))
        if folder == C["default_genre"]["folder"]:
            rep["default_routed"].append(dest.name)
        if not artist:
            rep["no_artist"].append(dest.name)
            add_review(review, {"type": "artist", "path": str(dest), "title": title, "duration": round(info["duration"]),
                                "hint": (m or {}).get("url", "")})
        if ambiguous:
            rep["genre_doubt"].append(dest.name)
            add_review(review, {"type": "genre", "path": str(dest), "name": dest.stem, "why": why,
                                "options": folder_options()})

    if not dry:
        save_review(review)
        save_meta(meta)
        collection_index()
        write_audit(rep)
        jsave(C["cfgdir"] / "ultima_ejecucion.json", rep["moved"])
    rep["before"], rep["after"] = before, count_collection()
    print_report(rep, before, dry)
    return rep


def write_audit(rep):
    moved = rep["moved"]
    sample = random.sample(moved, min(12, len(moved)))
    jsave(C["cfgdir"] / "audit.json", {
        "carpetas": music_folders(),
        "tip": "Revisa si algo de 'por_defecto' es en realidad de otro genero y si las muestras tienen nombre/artista bien.",
        "por_defecto": rep["default_routed"][:150],
        "muestra": [{"de": a, "a": c, "carpeta": b} for a, b, c in sample],
    })


def print_report(rep, before, dry):
    after = count_collection()
    say("\n=== INFORME" + (" (simulacro)" if dry else "") + " ===")
    say(f"Movidas: {len(rep['moved'])}   Repetidas a _papelera: {len(rep['dups'])}   Previews: {len(rep['previews'])}")
    for k, t in (("dups", "Repetidas (movidas a _papelera)"), ("previews", "Previews de ~30 s: vuelve a descargarlas"),
                 ("leftovers", "Posibles sobras (radio edit / mixed): decide tu"), ("conflicts", "Conflictos de nombre"),
                 ("version_diff", "Version de YouTube con otra duracion (se quito 'Extended' del titulo)"),
                 ("errors", "Errores"), ("no_artist", "Sin artista"), ("genre_doubt", "Genero dudoso (fue al por defecto)")):
        if rep[k]:
            say(f"\n{t}:")
            for x in rep[k]:
                say("  -", x)
    if not dry:
        say("\nColeccion antes -> despues:")
        for k in after:
            say(f"  {k}: {before.get(k, 0)} -> {after[k]}")
        left = [p.name for p in audio_files(C["inbox"])]
        say(f"\nQuedan en la carpeta de descargas: {len(left)}" + (" (previews/conflictos/errores)" if left else ""))
    n = len(load_review()) if not dry else 0
    if n:
        say(f"\nCola de revision: {n} casos -> {C['cfgdir'] / 'review.json'}")


# --------------------------------------------------------------- descarga
def run_capture(cmd):
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")


def meta_from_info(d: dict) -> dict:
    pub = d.get("artist") or (d.get("artists") or [None])[0] or ""
    thumb = d.get("thumbnail") or ""
    thumb = re.sub(r"-(large|original|crop)\.", "-t500x500.", thumb)
    return {"artist": pub or d.get("uploader") or "", "artist_is_publisher": bool(pub), "title": d.get("title") or "",
            "duration": d.get("duration") or 0, "artwork": thumb, "url": d.get("webpage_url") or d.get("url") or "",
            "source": (d.get("extractor_key") or "").lower()}


def archived_ids(archive: Path):
    if not archive.exists():
        return set()
    return {ln.split()[-1] for ln in archive.read_text("utf-8", errors="replace").splitlines() if ln.strip()}


def verify_archive(archive: Path, ids, coll=None) -> dict:
    """yt-dlp salta todo lo que está en el archivo de ya-bajadas aunque el archivo ya no exista (lo borraste,
    se fue a la papelera, cambió la biblioteca de lugar...). Para cada id de `ids` que esté en el archivo:
    - si está en la bandeja o en la biblioteca (misma canción), se deja;
    - si está en la papelera con su [id], vuelve a la bandeja (no hace falta bajarla otra vez);
    - si no, se saca del archivo para que yt-dlp la baje de nuevo.
    -> {"restored": [ids], "forgotten": [ids]}"""
    out = {"restored": [], "forgotten": []}
    ids = set(ids) & archived_ids(archive)
    if not ids:
        return out
    inbox_ids = {file_id(p.name) for p in audio_files(C["inbox"])}
    ids -= inbox_ids
    if not ids:
        return out
    meta = load_meta()
    coll = collection_index() if coll is None else coll
    trashed = {}
    if C["trash"].exists():
        for p in C["trash"].rglob("*"):
            i = file_id(p.name)
            if i in ids and p.suffix.lower() in AUDIO_EXT:
                trashed.setdefault(i, p)
    for i in ids:
        m = meta.get(i)
        if m and m.get("title"):
            e = meta_entry(m)
            if any(is_dup(e, c) for c in coll):
                continue
        p = trashed.get(i)
        if p:
            t = C["inbox"] / p.name
            if not t.exists():
                shutil.move(str(p), str(t))
                out["restored"].append(i)
                continue
        out["forgotten"].append(i)
    if out["forgotten"]:
        gone = set(out["forgotten"])
        lines = archive.read_text("utf-8", errors="replace").splitlines()
        archive.write_text("".join(ln + "\n" for ln in lines if ln.strip() and ln.split()[-1] not in gone), "utf-8")
    if out["restored"] or out["forgotten"]:
        say(f"Ya-bajadas sin archivo: {len(out['restored'])} recuperadas de la papelera, "
            f"{len(out['forgotten'])} se vuelven a descargar")
    return out


class Cancelled(Exception):
    pass


PROCS: set = set()          # yt-dlp en curso (para poder cancelarlos)


def run_tracked(cmd, timeout=None):
    """Como run_capture, pero se puede cortar con kill_downloads() (para Cancelar). Con `timeout` (s), se corta
    al pasar ese tiempo y devuelve código 124."""
    kw = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}
    pr = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                          errors="replace", **kw)
    PROCS.add(pr)
    try:
        try:
            out, err = pr.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            pr.kill()
            out, err = pr.communicate()
            return subprocess.CompletedProcess(cmd, 124, out, (err or "") + f"\nsin respuesta en {timeout:.0f} s")
    finally:
        PROCS.discard(pr)
    return subprocess.CompletedProcess(cmd, pr.returncode, out, err)


def kill_downloads():
    for pr in list(PROCS):
        try:
            pr.kill()
        except Exception:
            pass


PROGRESS_TAG = "[djhub]"
URL_PROCS: dict = {}       # url -> proceso yt-dlp (para cancelar una sola canción)
CANCELLED_URLS: set = set()


def cancel_url(u: str) -> bool:
    """Cancela la descarga de una sola canción (en curso o en espera)."""
    CANCELLED_URLS.add(u)
    pr = URL_PROCS.get(u)
    if pr:
        try:
            pr.kill()
        except Exception:
            pass
    return True


def download_urls(urls: list, archive: Path, workers: int | None = None, on_start=None, on_done=None, cancel=None,
                  on_progress=None):
    """Descarga varias URLs en paralelo (un yt-dlp por cancion, N a la vez). Comparten el archivo de ya-bajadas.
    on_start(url) / on_done(url, errores, log) / on_progress(url, fraccion, velocidad_Bps, eta_s) avisan el avance.
    cancel(): True = parar todo. cancel_url(url) para una sola."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    n = max(1, int(workers or C["cfg"].get("parallel_downloads", 5)))
    urls = [u for u in urls if u]
    if not urls:
        return
    cancel = cancel or (lambda: False)
    tmpdir = Path(tempfile.gettempdir()) / "organizar_musica_tmp"   # fragmentos fuera de la carpeta de musica
    tmpdir.mkdir(exist_ok=True)
    tpl = (PROGRESS_TAG + " %(progress.downloaded_bytes)s;%(progress.total_bytes)s;%(progress.total_bytes_estimate)s;"
           "%(progress.speed)s;%(progress.eta)s")
    base = ["-f", "bestaudio[ext=m4a]/bestaudio", "--ignore-errors", "--embed-metadata", "--no-warnings",
            "--newline", "--progress", "--progress-template", "download:" + tpl, "--progress-delta", "0.7",
            "--windows-filenames", "--download-archive", str(archive), "--retries", "10", "--no-overwrites",
            "-P", f"home:{C['inbox']}", "-P", f"temp:{tmpdir}", "-o", "%(title).150s [%(id)s].%(ext)s"]

    def num(x):
        try:
            return float(x)
        except (TypeError, ValueError):
            return None

    def one(u):
        if cancel() or u in CANCELLED_URLS:
            CANCELLED_URLS.discard(u)
            return u, ["CANCELADA"], ""
        if on_start:
            on_start(u)
        kw = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}
        pr = subprocess.Popen(ytdlp_cmd() + base + [u], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, encoding="utf-8", errors="replace", bufsize=1, **kw)
        PROCS.add(pr)
        URL_PROCS[u] = pr
        log = []
        try:
            for ln in pr.stdout:
                ln = ln.rstrip()
                if ln.startswith(PROGRESS_TAG):
                    parts = ln[len(PROGRESS_TAG):].strip().split(";")
                    if on_progress and len(parts) == 5:
                        done_b, total, est, speed, eta = (num(x) for x in parts)
                        tot = total or est
                        on_progress(u, (done_b / tot) if done_b and tot else None, speed, eta)
                    continue
                log.append(ln)
            pr.wait()
        finally:
            PROCS.discard(pr)
            URL_PROCS.pop(u, None)
        if cancel() or u in CANCELLED_URLS:
            CANCELLED_URLS.discard(u)
            return u, ["CANCELADA"], "\n".join(log[-80:])
        errs = [ln for ln in log if ln.startswith("ERROR")]
        if pr.returncode not in (0, None) and not errs:
            errs = [f"ERROR: yt-dlp terminó con código {pr.returncode}"]
        return u, errs, "\n".join(log[-80:])

    say(f"Descargando {len(urls)} canciones, {min(n, len(urls))} a la vez (si se corta, vuelve a correr el mismo comando)...")
    done = 0
    with ThreadPoolExecutor(max_workers=n) as ex:
        futs = [ex.submit(one, u) for u in urls]
        try:
            for f in as_completed(futs):
                u, errs, log = f.result()
                done += 1
                if on_done:
                    on_done(u, errs, log)
                for e in errs[:1]:
                    say(f"  {e[:160]}")
                if done % 10 == 0 or done == len(urls):
                    say(f"  procesadas {done}/{len(urls)}")
        except KeyboardInterrupt:
            for f in futs:
                f.cancel()
            kill_downloads()
            raise


def search_one(sc: dict) -> dict:
    """Busca el equivalente de una cancion en YouTube (ver core/youtube.py). level: exacta | otra_version | dudosa | ninguna"""
    from djhub.core import youtube
    return youtube.search(sc)


def search_equivalents(failed: list) -> list:
    out = []
    for sc in failed:
        r = search_one(sc)
        tag = ("ok" if r["level"] == "exacta" else "aceptada con marca") if r["pick"] else             ("sin candidatos" if r["level"] == "ninguna" else "dudoso (a revision)")
        say(f"  YT {tag}: {sc.get('artist', '')} {sc['title']}".replace("  ", " ", 1))
        out.append(r)
    return out


def queue_yt_review(review: list, r: dict):
    sc = r["sc"]
    add_review(review, {"type": "yt", "sc_id": sc["id"], "artist": sc.get("artist", ""), "title": sc["title"],
                        "duration": round(sc.get("duration") or 0), "url": sc.get("url", ""),
                        "playlist": sc.get("playlist", ""), "level": r.get("level", ""),
                        "candidatos": [{"yt_id": c["yt_id"], "titulo": c["titulo"], "canal": c["canal"], "dur": c["dur"],
                                        "otra_version": not c["exact"]} for c in r["cands"][:3]]})


def download_equivalents(picks: list, workers=None) -> list:
    """picks: [(meta_soundcloud, yt_id)]. Descarga y deja el mapeo para nombrar. -> ids bajados"""
    if not picks:
        return []
    meta = load_meta()
    for sc, y in picks:
        meta[y] = {**sc, "source": "youtube", "sc_dur": sc.get("duration")}
    save_meta(meta)
    ya = C["cfgdir"] / "descargadas_yt.txt"
    verify_archive(ya, [y for _, y in picks])
    download_urls(["https://www.youtube.com/watch?v=" + y for _, y in picks], ya, workers)
    got = archived_ids(ya)
    return [y for _, y in picks if y in got]


# ---------------------------------------------------------- etapas de playlist
def session_path() -> Path:
    return C["cfgdir"] / "session.json"


def stage_list(sources: list, name: str | None = None) -> dict:
    """Etapa 1: lista las canciones y lee sus metadatos (incluidas las con DRM). Guarda la sesion."""
    urls, flat, pname, url_ids, fallos = [], {}, name, {}, []
    for src in [x.strip() for x in sources if x and x.strip()]:
        if Path(src).is_file():
            urls += [u.strip() for u in Path(src).read_text("utf-8").splitlines() if u.strip()]
            pname = pname or Path(src).stem
            continue
        say(f"Listando {src} ...")
        r = run_tracked(ytdlp_cmd() + ["--flat-playlist", "--dump-single-json", "--ignore-no-formats-error",
                                       "--no-warnings", src])   # sin esto, una canción suelta con DRM da "null"
        try:
            j = json.loads(r.stdout)
        except Exception:
            j = None
        if not isinstance(j, dict):        # p. ej. una canción con DRM: yt-dlp responde "null"
            err = (r.stderr or "").strip().splitlines()
            fallos.append(re.sub(r"^ERROR:\s*(\[[^\]]*\]\s*)?", "", err[-1] if err else "sin respuesta")[:200])
            say(f"  ! yt-dlp no pudo leer {src}: {fallos[-1]}")
            continue
        if "entries" in j:
            entries = [e for e in j["entries"] or [] if e]
        else:                              # una sola canción: su "url" es el stream, no la página
            entries = [{**j, "url": j.get("webpage_url") or src}]
        urls += [e.get("url") or e.get("webpage_url") for e in entries if e.get("url") or e.get("webpage_url")]
        flat.update({str(e.get("id")): e for e in entries})
        url_ids.update({(e.get("url") or e.get("webpage_url")): str(e.get("id")) for e in entries
                        if e.get("url") or e.get("webpage_url")})
        pname = pname or j.get("title")
        if j.get("playlist_count") and j["playlist_count"] != len(entries):
            say(f"  ! la playlist dice {j['playlist_count']} canciones pero se listaron {len(entries)}")
    urls = list(dict.fromkeys(urls))
    if not urls:
        die("No se encontraron canciones en ese link" + (f" (yt-dlp: {fallos[-1]})" if fallos else ""))
    pname = safe_name(pname or "playlist")
    work = C["work"] / pname
    work.mkdir(parents=True, exist_ok=True)
    (work / "urls.txt").write_text("\n".join(urls), "utf-8")
    say("Leyendo metadatos...")
    r = run_tracked(ytdlp_cmd() + ["--dump-json", "--skip-download", "--ignore-errors", "--ignore-no-formats-error",
                                   "--no-warnings", "-a", str(work / "urls.txt")])
    tracks = {}
    for ln in r.stdout.splitlines():
        try:
            d = json.loads(ln)
            tracks[str(d["id"])] = meta_from_info(d)
        except Exception:
            pass
    for i, e in flat.items():  # lo que no dio metadata completa (suele ser DRM): artista = usuario de la URL
        if i not in tracks and e.get("title"):
            url = e.get("url") or ""
            slug = re.search(r"soundcloud\.com/([^/]+)/", url)
            guess = e.get("uploader") or (slug.group(1).replace("-", " ").replace("_", " ") if slug else "")
            tracks[i] = {"artist": guess, "artist_is_publisher": False, "title": e["title"],
                         "duration": e.get("duration") or 0, "artwork": "", "url": url, "source": ""}
    meta = load_meta()
    for i, t in tracks.items():
        t["id"] = i
        meta[i] = t
    save_meta(meta)
    session = {"name": pname, "urls": urls, "track_ids": list(tracks), "url_ids": url_ids}
    jsave(session_path(), session)
    say(f"{len(tracks)} canciones con metadatos ({len(urls)} links)")
    return session


def stage_failed(session: dict) -> list:
    meta = load_meta()
    done = archived_ids(C["cfgdir"] / "descargadas.txt")
    yt_done = archived_ids(C["cfgdir"] / "descargadas_yt.txt")
    ids = set(session["track_ids"])
    cands = {k: v for k, v in meta.items() if k in yt_done and v.get("id") in ids}   # equivalentes de YouTube bajados
    covered = set()
    if cands:                          # solo cuentan si siguen en la bandeja o en la biblioteca (si no, se busca de nuevo)
        inbox_ids = {file_id(p.name) for p in audio_files(C["inbox"])}
        coll = None
        for k, v in cands.items():
            if k in inbox_ids:
                covered.add(v["id"])
                continue
            coll = collection_index() if coll is None else coll
            e = meta_entry(v) if v.get("title") else None   # el equivalente puede ser otra versión: misma canción y artista
            if e and any(c["core"] == e["core"] and (not e["artists"] or not c["artists"] or e["artists"] & c["artists"])
                         for c in coll):
                covered.add(v["id"])
    return [meta[i] for i in session["track_ids"] if i in meta and i not in done and i not in covered]


def stage_download(session: dict, workers=None, dry=False) -> list:
    """Etapa 2: descarga de SoundCloud. -> lista de fallidas (DRM u otro error)"""
    if not dry:
        verify_archive(C["cfgdir"] / "descargadas.txt", session["track_ids"])
        download_urls(session["urls"], C["cfgdir"] / "descargadas.txt", workers)
    failed = stage_failed(session)
    say(f"\nListas {len(session['track_ids']) - len(failed)} de {len(session['track_ids'])}; fallidas (DRM u otro error): {len(failed)}")
    return failed


def cmd_run(args):
    setup(args.config)
    session = stage_list([args.source], args.name)
    failed = stage_download(session, args.workers, args.dry_run)
    review = load_review()
    yt_ok = 0
    if failed and not args.no_youtube and not args.dry_run:
        say("Buscando equivalentes en YouTube...")
        results = search_equivalents(failed)
        picks = [(r["sc"], r["pick"]) for r in results if r["pick"]]
        for r in results:
            if not r["pick"]:
                queue_yt_review(review, r)
        save_review(review)
        yt_ok = len(download_equivalents(picks, args.workers))
    process(dry=args.dry_run, wait=False, hard=args.hard_delete)
    say(f"\nResumen: listas {len(session['track_ids']) - len(failed)} de SoundCloud | {yt_ok} de YouTube | "
        f"{len([i for i in load_review() if i['type'] == 'yt'])} sin equivalente claro (a revision)")
    if not args.keep_work and not args.dry_run:
        shutil.rmtree(C["work"] / session["name"], ignore_errors=True)


def cmd_apply(args):
    setup(args.config)
    dec_path = Path(args.file) if args.file else C["cfgdir"] / "decisiones.json"
    if not dec_path.exists():
        die(f"No existe {dec_path}")
    dec = json.loads(dec_path.read_text("utf-8"))
    review = load_review()
    items = {i["key"]: i for i in review}
    yt, learn = [], {}
    for ans in dec.get("answers", []):
        it = items.get(ans.get("key"))
        if not it:
            say(f"  ? clave desconocida: {ans.get('key')}")
            continue
        t = it["type"]
        try:
            if t == "artist" and ans.get("artist"):
                p = Path(it["path"])
                art = fix_artist(ans["artist"])
                g = genre_by_folder(p.parent.name) or C["default_genre"]
                write_tags(p, art, it["title"], g["tag"])
                new = p.with_name(safe_name(f"{art} - {it['title']}") + p.suffix)
                if new.exists():
                    say(f"  ! ya existe {new.name}")
                    continue
                p.rename(new)
                moved_cache(p, new)
                say(f"  artista: {new.name}")
                review.remove(it)
            elif t == "genre" and ans.get("folder"):
                g = genre_by_folder(safe_name(ans["folder"]))
                p = Path(it["path"])
                a, ti = (p.stem.split(" - ", 1) if " - " in p.stem else ("", p.stem))
                write_tags(p, a, ti, g["tag"])
                dest = C["root"] / g["folder"] / p.name
                dest.parent.mkdir(exist_ok=True)
                if dest.exists() and dest != p:
                    say(f"  ! ya existe {dest.name}")
                    continue
                if dest != p:
                    shutil.move(str(p), str(dest))
                moved_cache(p, dest)   # tambien si no se movio: los tags cambiaron tamano y fecha
                try:                   # la elegiste en la revisión: no volver a recomendar otra carpeta
                    from djhub.core import catalog as _cat
                    _cat.dismiss([str(dest)])
                except Exception:
                    pass
                say(f"  genero: {p.name} -> {g['folder']}")
                review.remove(it)
                if a and ans.get("learn", True):   # aprende: la proxima vez este artista va solo a esa carpeta
                    learn.setdefault(g["folder"], []).append(a)
            elif t == "yt":
                if ans.get("yt_id"):
                    yt.append((it, ans["yt_id"]))
                else:
                    say(f"  sin equivalente: {it['artist']} - {it['title']} ({it.get('url', '')})")
                review.remove(it)
        except Exception as ex:
            say(f"  ! {t} {ans.get('key')}: {ex}")
    add = dec.get("config_add", {})
    changed = False
    for folder, arts in list((add.get("genre_artists") or {}).items()) + list(learn.items()):
        kw = C["raw"].setdefault("genre", {}).setdefault("keywords", {})
        cur = kw.setdefault(folder, [])
        for a in arts:
            for one in [x for x in re.split(r"\s*(?:,|&|\bx\b|\bfeat\.?|\bft\.?)\s*", a, flags=re.I) if len(x) > 2]:
                if norm(one) not in {norm(x) for x in cur}:
                    cur.append(one)
                    changed = True
    for k, v in (add.get("aliases") or {}).items():
        C["raw"].setdefault("aliases", {})[k] = v
        changed = True
    if changed:
        save_raw()
        say("  config.json actualizado")
    save_review(review)
    if yt:
        meta = load_meta()
        picks = [({"id": it["sc_id"], "artist": it["artist"], "artist_is_publisher": True, "title": it["title"],
                   "duration": it["duration"], "artwork": meta.get(it["sc_id"], {}).get("artwork", ""), "url": it["url"]}, y)
                 for it, y in yt]
        download_equivalents(picks)
        process(wait=False)
    if changed:
        setup(args.config)
        reclassify()


def moved_cache(old: Path, new: Path):
    """Mantiene la caché del analizador al mover/renombrar (si no, la canción se volvería a analizar)."""
    from djhub.analyzer import cache
    st = new.stat()
    cache.move(str(old), str(new), st.st_size, st.st_mtime)
    if str(old) != str(new):
        from djhub.core import listas
        listas.renombrar({str(old): str(new)})       # las listas siguen a la canción
        try:
            from djhub.core import pipeline
            pipeline.compartir_al_mover([(old, new)])    # Sharing: de carpeta no subida a subida -> a la cola
        except Exception:  # noqa: BLE001
            pass


def reclassify(dry=False):
    d = C["default_genre"]
    folder = C["root"] / d["folder"]
    n = 0
    for f in audio_files(folder, recursive=True):
        a, t = (f.stem.split(" - ", 1) if " - " in f.stem else ("", f.stem))
        dest_folder, ambiguous, why = route(a, t, {}, "")
        if dest_folder == d["folder"] or ambiguous:
            continue
        g = genre_by_folder(dest_folder)
        dest = C["root"] / dest_folder / f.name
        if dest.exists():
            continue
        say(f"  {f.name} -> {dest_folder}  ({why})")
        if not dry:
            write_tags(f, a, t, g["tag"])
            dest.parent.mkdir(exist_ok=True)
            shutil.move(str(f), str(dest))
            from djhub.core import listas
            listas.renombrar({str(f): str(dest)})
        n += 1
    say(f"Reclasificadas: {n}")
    if n and not dry:
        collection_index()


# ----------------------------------------------------------------- init/doctor
def cmd_init(args):
    p = Path(args.config) if args.config else hubcfg.config_path()
    if p.exists():
        die(f"{p} ya existe")
    root = args.root or input("Carpeta raiz de tu musica: ").strip().strip('"')
    cfg = hubcfg.example() or dict(DEFAULTS)
    cfg["music_root"] = root
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), "utf-8")
    Path(root).expanduser().mkdir(parents=True, exist_ok=True)
    say(f"Listo: {p}\nEdita 'genres', 'aliases' y 'exclude' a tu gusto.")


def cmd_doctor(args):
    ok = True
    for tool in ("ffmpeg", "ffprobe"):
        found = shutil.which(tool)
        say(f"{tool}: {found or 'NO ENCONTRADO'}")
        ok &= bool(found)
    y = shutil.which("yt-dlp")
    if not y:
        r = run_capture([sys.executable, "-m", "yt_dlp", "--version"])
        y = "python -m yt_dlp" if r.returncode == 0 else None
    say(f"yt-dlp: {y or 'NO ENCONTRADO'}")
    ok &= bool(y)
    say(f"mutagen: {mutagen.version_string}")
    say("TODO OK" if ok else "Faltan herramientas (Windows: winget install yt-dlp ffmpeg)")
    try:
        setup(args.config)
        say(f"watcher activo: {'si' if watcher_alive() else 'no'} | red aqui: {'si' if net_ok() else 'no'}")
    except SystemExit:
        pass


# ------------------------------------------------- trabajos: go / wait / watch
ALLOWED = {"run", "process", "apply", "reclassify"}
YT_NOISE = re.compile(r"^\[(download|info|youtube|youtube:tab|soundcloud|soundcloud:set|Metadata|EmbedThumbnail|ExtractAudio|ffmpeg|generic|debug)\b")


def jobs_dir() -> Path:
    d = C["cfgdir"] / "jobs"
    d.mkdir(exist_ok=True)
    return d


def watcher_alive() -> bool:
    hb = jobs_dir() / ".alive"
    return hb.exists() and time.time() - hb.stat().st_mtime < 15


def net_ok() -> bool:
    f = os.environ.get("ORGANIZAR_FORCE_NET")
    if f in ("0", "1"):
        return f == "1"
    try:
        req = urllib.request.Request("https://www.youtube.com", method="HEAD", headers={"User-Agent": "Mozilla/5.0"})
        urllib.request.urlopen(req, timeout=6)
        return True
    except Exception:
        return False


def enqueue(args_list) -> str:
    for f in jobs_dir().glob("*"):  # limpia jobs de mas de 7 dias
        if f.name != ".alive" and time.time() - f.stat().st_mtime > 7 * 86400:
            f.unlink(missing_ok=True)
    jid = datetime.datetime.now().strftime("%H%M%S") + "-" + hashlib.md5(str(time.time()).encode()).hexdigest()[:4]
    jsave(jobs_dir() / f"{jid}.json", {"args": args_list})
    return jid


def claim(jid: str) -> bool:
    try:
        os.close(os.open(str(jobs_dir() / f"{jid}.running"), os.O_CREAT | os.O_EXCL))
        return True
    except FileExistsError:
        return False


def spawn_runjob(jid: str, detached: bool):
    cmd = [sys.executable, "-m", "djhub", "organize", "--config", str(C["cfg_path"]), "_runjob", jid]
    if not detached:
        return subprocess.Popen(cmd, cwd=hubcfg.ROOT)
    kw = dict(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, close_fds=True, cwd=hubcfg.ROOT)
    if os.name == "nt":
        base = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        try:  # salir del 'job object' de la shell que lo lanzo (si no, Windows lo mata al terminar la llamada)
            return subprocess.Popen(cmd, creationflags=base | 0x01000000, **kw)  # CREATE_BREAKAWAY_FROM_JOB
        except OSError:
            return subprocess.Popen(cmd, creationflags=base, **kw)
    return subprocess.Popen(cmd, start_new_session=True, **kw)


def pid_alive(pid: int) -> bool:
    try:
        if os.name == "nt":
            out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
            return str(pid) in out
        os.kill(pid, 0)
        return True
    except (OSError, ValueError):
        return False


def cmd_runjob(args):
    setup(args.config)
    jd = jobs_dir()
    a = jload(jd / f"{args.id}.json", {}).get("args", [])
    (jd / f"{args.id}.pid").write_text(str(os.getpid()))
    code = 2
    with open(jd / f"{args.id}.log", "a", encoding="utf-8") as log:
        if not a or a[0] not in ALLOWED:
            log.write(f"comando no permitido: {a}\n")
        else:
            env = dict(os.environ, PYTHONIOENCODING="utf-8")
            code = subprocess.run([sys.executable, "-m", "djhub", "organize", "--config", str(C["cfg_path"]), *a],
                                  stdout=log, stderr=subprocess.STDOUT, env=env, cwd=hubcfg.ROOT).returncode
    (jd / f"{args.id}.done").write_text(str(code))


def follow(jid: str, timeout: int):
    jd = jobs_dir()
    log, pos_f = jd / f"{jid}.log", jd / f"{jid}.pos"
    pos = int(pos_f.read_text()) if pos_f.exists() else 0
    t0, skipped = time.time(), 0
    while True:
        done = (jd / f"{jid}.done").exists()
        if log.exists():
            with open(log, "rb") as f:
                f.seek(pos)
                chunk = f.read()
            pos += len(chunk)
            pos_f.write_text(str(pos))
            for ln in chunk.decode("utf-8", "replace").splitlines():
                if YT_NOISE.match(ln):
                    skipped += 1
                else:
                    say(ln)
        if done:
            if skipped:
                say(f"(+{skipped} lineas de yt-dlp omitidas; log completo: {log})")
            code = int((jd / f"{jid}.done").read_text() or 1)
            say(f"[job {jid} terminado, codigo {code}]")
            sys.exit(0 if code == 0 else 1)
        pidf = jd / f"{jid}.pid"
        if (jd / f"{jid}.running").exists() and not done:
            alive = pidf.exists() and pid_alive(int(pidf.read_text() or 0))
            if not alive and time.time() - t0 > 6:
                say(f"[job {jid} MURIO antes de terminar (algunas shells matan los procesos al cerrar la llamada). "
                    f"Relanza el mismo comando con --fg: continua donde quedo]")
                sys.exit(3)
        if time.time() - t0 > timeout:
            say(f"[job {jid} SIGUE CORRIENDO: llama de nuevo  python -m djhub organize wait {jid}]")
            sys.exit(124)
        time.sleep(2)


def cmd_go(args):
    setup(args.config)
    rest = args.rest
    if not rest or rest[0] not in ALLOWED:
        die(f"Uso: go <{'|'.join(sorted(ALLOWED))}> ...")
    if watcher_alive():
        jid = enqueue(rest)
        say(f"[modo watcher] job {jid}")
    elif net_ok():
        jid = enqueue(rest)
        claim(jid)
        spawn_runjob(jid, detached=not args.fg)
        say(f"[modo directo{' en primer plano' if args.fg else ''}] job {jid}")
    else:
        die("Aqui no hay red y no hay watcher activo. En tu PC (con red) deja corriendo:\n"
            "  python -m djhub organize watch\n(o ejecuta el comando tu mismo)")
    follow(jid, args.timeout)


def cmd_wait(args):
    setup(args.config)
    follow(args.id, args.timeout)


def cmd_watch(args):
    setup(args.config)
    jd = jobs_dir()
    say(f"Vigilando trabajos en {jd}  (Ctrl+C para salir)")
    cur = None
    try:
        while True:
            (jd / ".alive").write_text(str(time.time()))
            if cur and cur.poll() is not None:
                cur = None
            if cur is None:
                for jf in sorted(jd.glob("*.json")):
                    if (jd / f"{jf.stem}.done").exists() or not claim(jf.stem):
                        continue
                    say(f"Ejecutando job {jf.stem}: {jload(jf, {}).get('args')}")
                    cur = spawn_runjob(jf.stem, detached=False)
                    break
            time.sleep(2)
    except KeyboardInterrupt:
        pass
    finally:
        (jd / ".alive").unlink(missing_ok=True)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="djhub organize", description="Organizador de musica DJ sin IA")
    ap.add_argument("--config", help="ruta de config.json")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("init"); s.add_argument("--root"); s.set_defaults(f=cmd_init)
    s = sub.add_parser("doctor"); s.set_defaults(f=cmd_doctor)
    s = sub.add_parser("run"); s.add_argument("source", help="URL de playlist o archivo .txt con links")
    s.add_argument("--name"); s.add_argument("--no-youtube", action="store_true"); s.add_argument("--keep-work", action="store_true")
    s.add_argument("--dry-run", action="store_true"); s.add_argument("--hard-delete", action="store_true")
    s.add_argument("--workers", type=int, help="descargas en paralelo (por defecto parallel_downloads de la config, 5)")
    s.set_defaults(f=cmd_run)
    s = sub.add_parser("process"); s.add_argument("--dry-run", action="store_true"); s.add_argument("--no-wait", action="store_true")
    s.add_argument("--hard-delete", action="store_true"); s.add_argument("--no-covers", action="store_true")
    s.set_defaults(f=lambda a: (setup(a.config), process(a.dry_run, not a.no_wait, a.hard_delete, not a.no_covers)))
    s = sub.add_parser("apply"); s.add_argument("file", nargs="?", help="por defecto _config/decisiones.json"); s.set_defaults(f=cmd_apply)
    s = sub.add_parser("go", help="ejecuta run/process/apply/reclassify y espera (usa el watcher si hay, o corre directo)")
    s.add_argument("--timeout", type=int, default=480); s.add_argument("--fg", action="store_true", help="correr en primer plano (si tu shell mata los procesos de fondo)")
    s.add_argument("rest", nargs=argparse.REMAINDER); s.set_defaults(f=cmd_go)
    s = sub.add_parser("wait", help="sigue un job en curso"); s.add_argument("id"); s.add_argument("--timeout", type=int, default=480)
    s.set_defaults(f=cmd_wait)
    s = sub.add_parser("watch", help="deja corriendo en tu PC para que Claude pueda lanzar trabajos"); s.set_defaults(f=cmd_watch)
    s = sub.add_parser("_runjob"); s.add_argument("id"); s.set_defaults(f=cmd_runjob)
    s = sub.add_parser("reclassify"); s.add_argument("--dry-run", action="store_true")
    s.set_defaults(f=lambda a: (setup(a.config), reclassify(a.dry_run)))
    args = ap.parse_args(argv)
    args.f(args)


if __name__ == "__main__":
    main()
