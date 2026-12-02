"""Graba resultados REALES de YouTube para canciones que fallan, y los agrega a las pruebas.

    python tests/record_youtube_cases.py "Artista - Título" "Otro - Tema::245" ...   (::segundos opcional)
    python tests/record_youtube_cases.py --desde-revision     (usa la cola de revisión de tu biblioteca)

Guarda en tests/fixtures/youtube_cases.json lo que devuelve yt-dlp para cada búsqueda,
con lo que el matching eligió. Revisa el campo "esperado" de cada caso nuevo (pon el
yt_id correcto, o null) y corre las pruebas:  python -m unittest discover -s tests -v
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from djhub.core import organizer as om  # noqa: E402
from djhub.core import youtube  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "youtube_cases.json"


def main(argv):
    om.C.setdefault("cfg", dict(om.DEFAULTS))
    scs = []
    if argv and argv[0] == "--desde-revision":
        om.C.clear()
        om.setup()
        scs = [{"id": i["sc_id"], "artist": i["artist"], "artist_is_publisher": False, "title": i["title"],
                "duration": i.get("duration") or 0} for i in om.load_review() if i["type"] == "yt"]
    else:
        for a in argv:   # "Artista - Título" o "Artista - Título::245" (duración en segundos)
            title, _, dur = a.partition("::")
            scs.append({"id": title, "artist": "", "title": title, "duration": float(dur or 0)})
    if not scs:
        sys.exit(__doc__)
    data = json.loads(FIX.read_text("utf-8"))
    for sc in scs:
        P = youtube.parse_sc(sc)
        recorded = {q: youtube.ytsearch(q, 8) for q in youtube.queries(P)}
        r = youtube.search(sc, False, searcher=lambda q, n: recorded.get(q, []))
        print(f"{sc['title']}: {r['level']} -> {r['pick']}")
        for c in r["cands"][:3]:
            print(f"    {c['score']:>5}  {c['titulo']}  [{c['canal']}]  {c['dur']}s")
        data["casos"].append({"nombre": sc["title"], "origen": "grabado", "sc": sc, "resultados": recorded,
                              "esperado": {"pick": r["pick"], "level": r["level"]}})
    FIX.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
    print(f"\nGuardado en {FIX}. Revisa 'esperado' en los casos nuevos.")


if __name__ == "__main__":
    main(sys.argv[1:])
