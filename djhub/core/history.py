"""Historial de descargas (`<biblioteca>/_config/historial.json`): qué se bajó, cuándo, de qué playlist
y, si falló, el error exacto y las últimas líneas de yt-dlp."""
from __future__ import annotations

import threading
import time

from djhub.core import organizer as om

LOCK = threading.Lock()
KEEP = 3000


def _path():
    return om.C["cfgdir"] / "historial.json"


def add(entry: dict):
    with LOCK:
        items = om.jload(_path(), [])
        items.append({"t": time.time(), **entry})
        om.jsave(_path(), items[-KEEP:])


def load(limit: int = 300) -> list[dict]:
    return list(reversed(om.jload(_path(), [])))[:limit]
