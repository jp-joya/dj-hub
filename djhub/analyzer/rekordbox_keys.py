"""Usar la tonalidad que calculó rekordbox (ajuste `analyzer.key_source = "rekordbox"`).

Lee la biblioteca de rekordbox (master.db) desde una copia temporal, sin modificarla, con
pyrekordbox. Si una canción no está analizada en rekordbox, se usa la key propia de DJ hub.
Lo que edites a mano en DJ hub siempre gana.
"""
from __future__ import annotations

import os
import re
import shutil
import tempfile
import threading
import unicodedata
from pathlib import Path

_lock = threading.Lock()
_cache = {"key": None, "map": {}, "byname": {}, "paths": set(), "names": set(), "error": ""}


def master_db() -> Path | None:
    for base in (os.environ.get("APPDATA", ""), str(Path.home() / "Library" / "Pioneer")):
        p = Path(base) / "Pioneer" / "rekordbox" / "master.db" if base else None
        if p and p.exists():
            return p
    return None


def _norm_name(path: str) -> str:
    st = os.path.splitext(os.path.basename(path))[0]
    st = re.sub(r"\s*\[[A-Za-z0-9_-]{6,20}\]$", "", st)
    st = unicodedata.normalize("NFKD", st)
    return re.sub(r"[\W_]+", "", "".join(c for c in st if not unicodedata.combining(c)).casefold())


def load() -> dict:
    """-> {"map": {ruta: camelot}, "byname": {nombre: camelot}, "error": ""} (en caché hasta que cambie master.db)."""
    from djhub.analyzer.key import camelot_from_name
    db = master_db()
    if not db:
        return {"map": {}, "byname": {}, "paths": set(), "names": set(), "error": "No encontré la biblioteca de rekordbox en este PC"}
    key = db.stat().st_mtime
    with _lock:
        if _cache["key"] == key:
            return _cache
        tmp = Path(tempfile.mkdtemp(prefix="djhub-rb-")) / "master.db"
        try:
            shutil.copy2(db, tmp)                     # copia: no se toca la de rekordbox (ni si está abierto)
            import logging
            logging.getLogger("pyrekordbox").setLevel(logging.ERROR)
            from pyrekordbox import MasterDatabase
            mdb = MasterDatabase(path=str(tmp))
            mp, names, allp, alln = {}, {}, set(), set()
            for c in mdb.get_content():
                if not c.FolderPath:
                    continue
                path = c.FolderPath.replace("/", os.sep)
                allp.add(os.path.normcase(path))
                alln.add(_norm_name(path))
                cam = camelot_from_name(c.Key.ScaleName) if c.Key else ""
                if not cam:
                    continue
                mp[os.path.normcase(path)] = cam
                names.setdefault(_norm_name(path), set()).add(cam)
            mdb.close()
            _cache.update(key=key, map=mp, byname={k: next(iter(v)) for k, v in names.items() if len(v) == 1},
                          paths=allp, names=alln, error="")
        except Exception as e:  # noqa: BLE001
            _cache.update(key=key, map={}, byname={}, paths=set(), names=set(), error=f"No pude leer rekordbox: {e}")
        finally:
            shutil.rmtree(tmp.parent, ignore_errors=True)
        return _cache


def camelot_for(path: str) -> str:
    d = load()
    return d["map"].get(os.path.normcase(str(path))) or d["byname"].get(_norm_name(str(path)), "")


def in_collection(path) -> bool:
    """¿La canción está en la colección de rekordbox? (por ruta o, si la moviste, por nombre)"""
    d = load()
    return os.path.normcase(str(path)) in d["paths"] or _norm_name(str(path)) in d["names"]


def available() -> bool:
    return master_db() is not None


def enabled(raw: dict) -> bool:
    return (raw.get("analyzer") or {}).get("key_source") == "rekordbox"


def apply(path, v: dict, raw: dict) -> dict:
    """Devuelve el análisis con la key de rekordbox (si el ajuste está activo, rekordbox la tiene y no
    la editaste a mano). Marca de dónde salió en key['fuente']."""
    if not enabled(raw) or "key" in ((v or {}).get("manual") or {}):
        return v
    cam = camelot_for(path)
    if not cam:
        return v
    from djhub.core.catalog import _camelot_to_name
    return {**(v or {}), "key": {**((v or {}).get("key") or {}), "camelot": cam, "key": _camelot_to_name(cam), "fuente": "rekordbox"}}
