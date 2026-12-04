"""Mide el buscador de equivalentes de YouTube: el actual (solo yt-dlp) contra el nuevo (YouTube Music + respaldo).
No descarga nada; sí usa la red (una consulta por intento y fuente).

    python tests/medir_equivalentes.py lista.txt [--salida DIR] [--grabar tests/fixtures/equivalentes.json]

lista.txt: una canción por línea, «Artista - Título» (el mismo TXT que exporta Faltantes).
Escribe en DIR (por defecto, la carpeta del TXT): medicion.md (tabla) y medicion.json (detalle).
Con --grabar guarda los resultados crudos de ambas fuentes por consulta, para repetir la medición sin red.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from djhub.core import missing, youtube  # noqa: E402
from djhub.core import organizer as om  # noqa: E402


def _recorder(fn, store: dict):
    """Memoiza por consulta y guarda lo crudo. Si la fuente falla, el error se propaga (y no se guarda)."""
    def run(q, n):
        if q not in store:
            store[q] = fn(q, n)
        return store[q]
    return run


def _best(r: dict | None):
    c = (r or {}).get("cands") or []
    return c[0] if c else None


def _cell(c):
    if not c:
        return "-"
    d = c.get("dur")
    return f"{c['titulo']} [{c['canal']}] {int(d) // 60}:{int(d) % 60:02d}" if d else f"{c['titulo']} [{c['canal']}]"


def _short(c: dict | None, level: str, extra=None) -> dict:
    if not c:
        return {"nivel": level}
    return {"nivel": level, "yt_id": c["yt_id"], "titulo": c["titulo"], "canal": c["canal"], "dur": c["dur"],
            "puntaje": c["score"], "fuente": c.get("fuente", ""), "topic": c.get("topic", False),
            "album": c.get("album", ""), **(extra or {})}


def measure(songs: list[dict], ytdlp, ytm, cfg: dict, progress=print) -> list[dict]:
    rows = []
    for i, s in enumerate(songs, 1):
        sc = {"id": f"med{i}", "artist": "", "title": f"{s['artist']} - {s['title']}", "duration": 0}
        row = {"n": i, "cancion": f"{s['artist']} - {s['title']}"}
        for key, kw in (("actual", {"music_searcher": None}), ("nuevo", {"music_searcher": ytm})):
            try:
                r = youtube.search(sc, cfg=cfg, searcher=ytdlp, **kw)
                row[key] = _short(_best(r), r["level"])
            except youtube.SearchError as e:
                row[key] = {"nivel": "ERROR", "error": str(e)}
        a, n = row["actual"], row["nuevo"]
        row["dif_dur"] = (n["dur"] - a["dur"]) if a.get("dur") and n.get("dur") else None
        progress(f"{i}/{len(songs)} {row['cancion']}: actual={a['nivel']} nuevo={n['nivel']} ({n.get('fuente', '')})")
        rows.append(row)
    return rows


def table(rows: list[dict]) -> str:
    def esc(x):
        return str(x).replace("|", "/")

    def cell(d):
        if "error" in d:
            return "ERROR: " + d["error"][:40], "-", "-"
        if "yt_id" not in d:
            return "-", d["nivel"], "-"
        dur = f" {int(d['dur']) // 60}:{int(d['dur']) % 60:02d}" if d.get("dur") else ""
        return f"{d['titulo']} [{d['canal']}]{dur}", d["nivel"], d["puntaje"]
    out = ["| # | Canción | Actual | Nivel | Pts | Nuevo | Nivel | Pts | Fuente | Δ dur (s) |",
           "|--:|---|---|---|--:|---|---|--:|---|--:|"]
    for r in rows:
        a, n = cell(r["actual"]), cell(r["nuevo"])
        dd = "" if r["dif_dur"] is None else f"{r['dif_dur']:+.0f}"
        out.append("| " + " | ".join(esc(x) for x in (r["n"], r["cancion"], *a, *n, r["nuevo"].get("fuente", ""), dd)) + " |")
    return "\n".join(out) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("txt")
    ap.add_argument("--salida", help="carpeta de salida (por defecto, la del TXT)")
    ap.add_argument("--grabar", metavar="FIXTURE", help="guarda los resultados crudos por consulta en este JSON")
    a = ap.parse_args(argv)
    om.C.setdefault("cfg", dict(om.DEFAULTS))
    cfg = dict(om.DEFAULTS)
    songs = missing.read_txt(a.txt)
    if not songs:
        sys.exit("El TXT no tiene líneas «Artista - Título».")
    raw = {"ytdlp": {}, "ytmusic": {}}
    ytdlp, ytm = _recorder(youtube.ytsearch, raw["ytdlp"]), _recorder(youtube.ytmusic_search, raw["ytmusic"])
    rows = measure(songs, ytdlp, ytm, cfg)
    out = Path(a.salida) if a.salida else Path(a.txt).resolve().parent
    out.mkdir(parents=True, exist_ok=True)
    (out / "medicion.md").write_text(table(rows), "utf-8")
    (out / "medicion.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), "utf-8")
    if a.grabar:
        Path(a.grabar).write_text(json.dumps({"canciones": songs, **raw}, ensure_ascii=False, indent=1), "utf-8")
    print(f"\nListo: {out / 'medicion.md'}")


if __name__ == "__main__":
    main()
