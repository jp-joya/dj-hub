"""Mover la biblioteca de carpeta sin perder análisis ni datos de VirtualDJ.

    python -m djhub mover-rutas <carpeta_vieja> <destino> [<destino2> ...] [--simular]

Cambia el prefijo de las rutas en la caché de análisis (`data/analisis.json`) y en el
`database.xml` de VirtualDJ (BPM, cues, historial) y en sus carpetas favoritas. Para cada ruta
vieja prueba los destinos en orden y usa el primero donde el archivo exista. Ejemplo (música
movida a D:\\DJ\\Musica y _papelera/_Tools a D:\\DJ):

    python -m djhub mover-rutas D:\\Musica D:\\DJ\\Musica D:\\DJ

Lo que no se encuentre en ningún destino se deja igual. Hace copia antes de escribir.
"""
from __future__ import annotations

import argparse
import os
import xml.etree.ElementTree as ET
from pathlib import Path

from djhub import config as hubcfg
from djhub.analyzer import cache as acache
from djhub.analyzer import vdj


def _mapper(old: str, targets: list[str], exists=os.path.exists):
    old_n = os.path.normcase(os.path.normpath(old)).rstrip("\\/")

    def new_path(p: str) -> str | None:
        pn = os.path.normcase(os.path.normpath(p))
        if not (pn == old_n or pn.startswith(old_n + os.sep)):
            return None
        rest = os.path.normpath(p)[len(old_n):].lstrip("\\/")
        for t in targets:
            cand = os.path.join(t, rest) if rest else t
            if exists(cand):
                return cand
        return None
    return new_path


def relocate(old: str, targets: list[str], simulate=False, vdj_db: str = "", log=print) -> dict:
    new_path = _mapper(old, targets)
    res = {"analisis": 0, "virtualdj": 0, "sin_destino": 0, "carpetas_vdj": 0}

    def fix_cache(c):
        for k in list(c):
            n = new_path(k)
            if n and os.path.normcase(n) != os.path.normcase(k) and n not in c:
                c[n] = c.pop(k)
                res["analisis"] += 1
    if simulate:
        fix_cache(acache.load())
    else:
        acache.update(fix_cache)

    db = vdj_db or vdj.database_for(targets[0], (hubcfg.load_raw({}).get("analyzer") or {}).get("virtualdj_db", ""))
    if db and os.path.exists(db):
        if not simulate and vdj.virtualdj_running():
            log("VirtualDJ está abierto: ciérralo y vuelve a correr esto para actualizar su base.")
        else:
            d = vdj.VdjDatabase(db)
            for s in d.root.findall("Song"):
                fp = s.get("FilePath", "")
                n = new_path(fp)
                if n:
                    s.set("FilePath", n)
                    res["virtualdj"] += 1
                elif os.path.normcase(fp).startswith(os.path.normcase(old.rstrip("\\/")) + os.sep):
                    res["sin_destino"] += 1
            if res["virtualdj"] and not simulate:
                d.save()
            for f in (Path(db).parent / "Folders").glob("*.vdjfolder"):
                t = ET.parse(f)
                el = t.getroot()
                n = new_path(el.get("path", "")) if el.tag == "FavoriteFolder" else None
                if n:
                    el.set("path", n)
                    res["carpetas_vdj"] += 1
                    if not simulate:
                        t.write(f, encoding="UTF-8", xml_declaration=True)
    log(("Simulación: " if simulate else "") + ", ".join(f"{k} {v}" for k, v in res.items()))
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(prog="djhub mover-rutas", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("vieja")
    ap.add_argument("destinos", nargs="+")
    ap.add_argument("--vdj", default="", help="ruta a database.xml de VirtualDJ")
    ap.add_argument("--simular", action="store_true")
    a = ap.parse_args(argv)
    relocate(a.vieja, a.destinos, a.simular, a.vdj)
    return 0
