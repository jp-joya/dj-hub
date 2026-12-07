"""Índice local de hashes (`data/sharing_index.json`): {ruta: {size, mtime, hash}}.

El hash es el SHA-256 del contenido del archivo y se recalcula solo si cambian el tamaño o la fecha.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from pathlib import Path

from djhub import config as hubcfg

CHUNK = 1 << 20


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while True:
            b = f.read(CHUNK)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


class Index:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else hubcfg.data_dir() / "sharing_index.json"
        self.lock = threading.RLock()
        self.data: dict = {}
        self.dirty = 0
        try:
            self.data = json.loads(self.path.read_text("utf-8")) if self.path.exists() else {}
        except (OSError, ValueError):
            self.data = {}                      # es solo una caché: se vuelve a calcular

    def hash_of(self, ruta) -> str:
        p = Path(ruta)
        st = p.stat()
        k = str(p)
        with self.lock:
            e = self.data.get(k)
            if e and e.get("size") == st.st_size and e.get("mtime") == st.st_mtime:
                return e["hash"]
        h = sha256_file(p)                      # fuera del candado: puede tardar
        with self.lock:
            self.data[k] = {"size": st.st_size, "mtime": st.st_mtime, "hash": h}
            self.dirty += 1
        return h

    def set(self, ruta, h: str):
        """Registra un hash ya conocido (por ejemplo, de lo que se acaba de bajar)."""
        p = Path(ruta)
        st = p.stat()
        with self.lock:
            self.data[str(p)] = {"size": st.st_size, "mtime": st.st_mtime, "hash": h}
            self.dirty += 1

    def forget(self, ruta):
        with self.lock:
            if self.data.pop(str(ruta), None) is not None:
                self.dirty += 1

    def save(self):
        with self.lock:
            if not self.dirty:
                return
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False), "utf-8")
            hubcfg.reemplazar(tmp, self.path)
            self.dirty = 0
