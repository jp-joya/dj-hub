"""Caché de análisis (`data/analisis.json`) con escritura segura.

Antes, cada parte de la app leía el archivo, lo guardaba entero desde su propia copia y, si no lo
podía leer, seguía con una caché vacía. Al mover canciones mientras el analizador trabajaba, una
copia vieja pisaba los cambios, y una lectura fallida podía dejar el archivo casi vacío.

Ahora:
- toda escritura pasa por `update()`: candado, se relee el archivo fresco, se aplica el cambio y se
  guarda de forma atómica (nadie pisa lo que escribió otro);
- si el archivo existe pero no se puede leer, se lanza un error en vez de seguir con {} (nunca se
  guarda una caché vacía encima de una buena);
- antes de escribir se guarda una copia en `data/backups/` (como mucho una cada 10 min, se quedan 30).
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
from pathlib import Path

from djhub import config as hubcfg

LOCK = threading.RLock()
BACKUP_EVERY_S = 600
KEEP_BACKUPS = 30


class CacheError(RuntimeError):
    pass


def path() -> Path:
    return hubcfg.data_dir() / "analisis.json"


def load(p: Path | None = None) -> dict:
    """Lee la caché. Sin archivo -> {}. Archivo ilegible -> CacheError (no se sigue con una vacía)."""
    p = p or path()
    if not p.exists():
        return {}
    last = None
    for _ in range(5):                       # en Windows un reemplazo en curso puede bloquear la lectura un instante
        try:
            return json.loads(p.read_text("utf-8"))
        except (PermissionError, json.JSONDecodeError) as e:
            last = e
            time.sleep(0.2)
    raise CacheError(f"No pude leer {p}: {last}. No se toca para no perder el análisis.")


def _backup(p: Path):
    bdir = p.parent / "backups"
    bdir.mkdir(exist_ok=True)
    olds = sorted(bdir.glob("analisis-*.json"))
    if olds and time.time() - olds[-1].stat().st_mtime < BACKUP_EVERY_S:
        return
    if p.exists() and p.stat().st_size > 2:
        shutil.copy2(p, bdir / f"analisis-{time.strftime('%Y%m%d-%H%M%S')}.json")
    for old in sorted(bdir.glob("analisis-*.json"))[:-KEEP_BACKUPS]:
        try:
            old.unlink()
        except OSError:
            pass


def save(cache: dict, p: Path | None = None):
    """Guarda todo el diccionario. Úsalo solo dentro de update() o si acabas de leerlo con el candado."""
    p = p or path()
    with LOCK:
        prev = load(p) if p.exists() else {}
        if len(prev) > 20 and len(cache) < len(prev) * 0.5:
            raise CacheError(f"Se iban a borrar {len(prev) - len(cache)} análisis de golpe; no se guardó.")
        _backup(p)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
        hubcfg.reemplazar(tmp, p)


def update(fn, p: Path | None = None):
    """fn(cache) modifica la caché fresca; se guarda al salir. Devuelve lo que devuelva fn."""
    with LOCK:
        cache = load(p)
        out = fn(cache)
        save(cache, p)
        return out


def put(key: str, value: dict):
    update(lambda c: c.__setitem__(key, value))


def merge(entries: dict):
    """Agrega o reemplaza varias entradas sin tocar las demás."""
    if entries:
        update(lambda c: c.update(entries))


def move(old: str, new: str, size: int | None = None, mtime: float | None = None) -> bool:
    """La canción cambió de ruta (o de tamaño al reescribir tags): mueve su entrada."""
    def fn(c):
        key = next((k for k in c if os.path.normcase(k) == os.path.normcase(old)), None)
        if key is None:
            return False
        v = c.pop(key)
        if size is not None:
            v.update(size=size, mtime=mtime)
        c[new] = v
        return True
    return update(fn)


def relink(files, duration_of=None) -> int:
    """Canciones movidas o renombradas por fuera de la app (Explorador de Windows): su entrada quedó con la
    ruta vieja. Se reconecta si hay una sola entrada huérfana con el mismo nombre de archivo y el mismo
    tamaño (o, si cambió el tamaño por los tags, la misma duración ±2 s)."""
    def fn(c):
        have = {os.path.normcase(k) for k in c}
        orphans = {}
        for k in c:
            if not os.path.exists(k):
                orphans.setdefault(Path(k).name.casefold(), []).append(k)
        if not orphans:
            return 0
        n = 0
        for f in files:
            f = Path(f)
            if os.path.normcase(str(f)) in have:
                continue
            cands = orphans.get(f.name.casefold()) or []
            if not cands:
                continue
            st = f.stat()
            pick = next((k for k in cands if c[k].get("size") == st.st_size), None)
            if pick is None and len(cands) == 1 and duration_of and c[cands[0]].get("duracion"):
                if abs(duration_of(f) - c[cands[0]]["duracion"]) <= 2:
                    pick = cands[0]
            if pick is None:
                continue
            v = c.pop(pick)
            v.update(size=st.st_size, mtime=st.st_mtime)
            c[str(f)] = v
            cands.remove(pick)
            n += 1
        return n
    with LOCK:
        cache = load()
        n = fn(cache)
        if n:
            save(cache)
        return n
