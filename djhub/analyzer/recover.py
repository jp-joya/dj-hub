"""Recupera análisis de una caché vieja (o de un backup) para canciones que se movieron o renombraron.

    python -m djhub recuperar <analisis-viejo.json> [--simular]

Empareja cada entrada vieja con un archivo actual de la biblioteca: mismo nombre, o mismo
artista/título normalizados, y duración parecida (±2 s). El audio no cambia al mover o reescribir
tags, así que el análisis sigue siendo válido: se guarda con la ruta, tamaño y fecha actuales.
Nunca pisa una entrada que ya exista (por ejemplo, algo editado a mano).
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from djhub.analyzer import cache as acache


def _split(stem: str):
    return stem.split(" - ", 1) if " - " in stem else ("", stem)


def recover(old_path: Path, simulate=False, log=print) -> dict:
    from djhub.core import organizer as om
    if not om.C:
        om.setup()
    root = om.C["root"]
    old = json.loads(Path(old_path).read_text("utf-8"))
    current = acache.load()
    have = {os.path.normcase(k) for k in current}
    files = [p for f in om.music_folders() for p in om.audio_files(root / f, recursive=True)]
    files += om.audio_files(om.C["inbox"])
    by_name, by_core = {}, {}
    for p in files:
        if os.path.normcase(str(p)) in have:
            continue
        by_name.setdefault(p.name.casefold(), []).append(p)
        a, t = _split(p.stem)
        e = om.make_entry(a, t, 0)
        by_core.setdefault((e["core"], e["ver"]), []).append(p)
    found, used, skipped = {}, set(), 0
    for k, v in old.items():
        if not v.get("cues") and not v.get("bpm"):
            continue
        op = Path(k)
        if os.path.normcase(k) in have:
            skipped += 1
            continue
        if op.exists() and os.path.normcase(k) not in have:
            cands = [op]
        else:
            cands = by_name.get(op.name.casefold()) or []
            if not cands:
                a, t = _split(op.stem)
                e = om.make_entry(a, t, 0)
                cands = by_core.get((e["core"], e["ver"])) or []
        cands = [c for c in cands if str(c) not in used]
        dur = v.get("duracion") or 0
        match = None
        for c in cands:
            if not dur:
                match = c
                break
            d = om.read_info(c)["duration"]
            if abs(d - dur) <= 2:
                match = c
                break
        if not match:
            continue
        used.add(str(match))
        st = match.stat()
        found[str(match)] = {**v, "size": st.st_size, "mtime": st.st_mtime}
    missing = sum(1 for p in files if str(p) not in found and os.path.normcase(str(p)) not in have)
    log(f"Recuperables: {len(found)} · ya tenían análisis: {len(have)} · siguen sin análisis: {missing}")
    if found and not simulate:
        acache.merge(found)
        log("Guardado en la caché (hay copia previa en data/backups).")
    return {"recovered": len(found), "still_missing": missing}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="djhub recuperar")
    ap.add_argument("archivo", help="analisis.json viejo o un backup de data/backups")
    ap.add_argument("--simular", action="store_true")
    a = ap.parse_args(argv)
    recover(Path(a.archivo), a.simular)
    return 0
