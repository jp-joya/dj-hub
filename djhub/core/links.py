"""Limpieza de links pegados (SoundCloud / YouTube) y género desde el nombre de la playlist."""
from __future__ import annotations

import html
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

LINK = re.compile(r"https?://\S+", re.I)


def clean_url(url: str) -> str:
    """Quita lo que sobra: ?si=, utm_*, #fragmentos. En YouTube conserva solo v= y list=."""
    u = html.unescape((url or "").strip()).strip("<>\"'")
    if not u:
        return ""
    parts = urlsplit(u)
    host = parts.netloc.lower()
    if "youtube.com" in host or "youtu.be" in host or "music.youtube.com" in host:
        keep = [(k, v) for k, v in parse_qsl(parts.query) if k in ("v", "list")]
        return urlunsplit((parts.scheme or "https", parts.netloc, parts.path, urlencode(keep), ""))
    path = parts.path.rstrip("/") if parts.path not in ("", "/") else parts.path
    return urlunsplit((parts.scheme or "https", parts.netloc, path, "", ""))


def split_links(text: str) -> list[str]:
    """Varios links pegados (uno por línea, separados por espacio o coma) -> lista limpia sin repetidos."""
    out = [clean_url(m.group(0).rstrip(",;")) for m in LINK.finditer(text or "")]
    return list(dict.fromkeys(u for u in out if u))


def playlist_slug(url: str) -> str:
    m = re.search(r"/sets/([^/?#]+)", url or "")
    return m.group(1).replace("-", " ") if m else ""


def genre_from_name(name: str, folders: list[str], families: list[str], keywords: dict, styles: dict | None = None) -> str:
    """'psytrance', 'Hard Techno 2026', 'mis-schranz' -> carpeta de ese género, o '' si no se reconoce."""
    from djhub.core.youtube import words
    w = words(name)
    if not w:
        return ""
    text = " " + " ".join(w) + " "
    # carpetas y familias por nombre exacto de palabras (la más larga primero: "hard techno" antes que "techno")
    names = sorted(set(folders) | set(families), key=lambda x: -len(words(x)))
    for n in names:
        nw = words(n)
        if nw and (" " + " ".join(nw) + " ") in text:
            return n
        if nw and "".join(nw) in w:                       # "hardtechno", "psytrance"
            return n
    for style, fam in sorted((styles or {}).items(), key=lambda x: -len(x[0])):   # estilos: "industrial" -> Hard Techno
        sw = words(style)
        if sw and ((" " + " ".join(sw) + " ") in text or "".join(sw) in w):
            return fam
    for fam, kws in keywords.items():
        for k in kws:
            kw = words(k)
            if len(kw) and (" " + " ".join(kw) + " ") in text and len("".join(kw)) > 3:
                return fam
    return ""
