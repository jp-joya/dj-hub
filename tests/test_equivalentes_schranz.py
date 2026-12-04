"""Repite sin red la búsqueda de 34 canciones de schranz grabadas con tests/medir_equivalentes.py."""
import json
import unittest
from pathlib import Path

from djhub.core import organizer as om
from djhub.core import youtube

FIX = Path(__file__).parent / "fixtures" / "equivalentes_schranz.json"


def replay(store):
    def run(q, n):
        if q not in store:
            raise youtube.SearchError("consulta no grabada")
        return store[q][:n]
    return run


class SchranzGrabado(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        om.C.setdefault("cfg", dict(om.DEFAULTS))
        cls.d = json.loads(FIX.read_text("utf-8"))
        cls.cfg = dict(om.DEFAULTS)

    def buscar(self, s):
        sc = {"id": "x", "artist": "", "title": f"{s['artist']} - {s['title']}", "duration": 0}
        return youtube.search(sc, self.cfg, searcher=replay(self.d["ytdlp"]),
                              music_searcher=replay(self.d["ytmusic"]))

    def test_todas_bajan(self):
        for s in self.d["canciones"]:
            with self.subTest(s["title"]):
                self.assertTrue(self.buscar(s)["pick"])

    def test_sin_version_de_10_min(self):
        s = next(x for x in self.d["canciones"] if x["title"].startswith("Dandu Groove"))
        r = self.buscar(s)
        best = next(c for c in r["cands"] if c["yt_id"] == r["pick"])
        self.assertLessEqual(best["dur"], om.DEFAULTS["yt_dur_max_s"])


if __name__ == "__main__":
    unittest.main()
