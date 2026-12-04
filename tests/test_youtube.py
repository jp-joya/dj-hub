"""Pruebas del matching de YouTube con casos que antes fallaban.

    python -m unittest discover -s tests -v
"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from djhub.core import organizer as om  # noqa: E402
from djhub.core import youtube  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import legacy_matcher  # noqa: E402

CASES = json.loads((ROOT / "tests" / "fixtures" / "youtube_cases.json").read_text("utf-8"))["casos"]
CFG = {**om.DEFAULTS}


def _fake(res):
    return lambda q, n: res if isinstance(res, list) else res.get(q, [])


def fake_searcher(case):
    if case.get("falla"):
        def fail(q, n):
            raise youtube.SearchError("sin red")
        return fail
    return _fake(case["resultados"])


def fake_music(case):
    """Buscador de YouTube Music falso: solo si el caso trae `ytmusic` (si no, esa fuente no se usa)."""
    if "ytmusic" not in case:
        return None
    if case.get("falla"):
        return fake_searcher(case)
    return _fake(case["ytmusic"])


class YouTubeMatching(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        om.C.setdefault("cfg", CFG)

    def test_nuevo_matching_acierta(self):
        for case in CASES:
            with self.subTest(case["nombre"]):
                kw = dict(cfg=CFG, searcher=fake_searcher(case), music_searcher=fake_music(case))
                if case["esperado"].get("error"):
                    with self.assertRaises(youtube.SearchError):
                        youtube.search(case["sc"], **kw)
                    continue
                log = []
                r = youtube.search(case["sc"], log=log, **kw)
                if case["esperado"].get("fuente"):
                    self.assertEqual(log[0]["fuente"], case["esperado"]["fuente"])
                self.assertEqual(r["level"], case["esperado"]["level"], r["cands"])
                self.assertEqual(r["pick"], case["esperado"]["pick"])
                if case["esperado"].get("primer_candidato"):
                    self.assertEqual(r["cands"][0]["yt_id"], case["esperado"]["primer_candidato"])

    def test_el_matching_anterior_fallaba(self):
        """Los casos con match esperado no se resolvían solos con la lógica anterior."""
        for case in CASES:
            if case.get("legacy") is False or not (case["esperado"]["pick"] or case["esperado"].get("primer_candidato")):
                continue
            with self.subTest(case["nombre"]):
                res = case["resultados"] if isinstance(case["resultados"], list) else next(iter(case["resultados"].values()))
                old = legacy_matcher.search(case["sc"], res)
                self.assertNotEqual(old["pick"], case["esperado"]["pick"] or case["esperado"]["primer_candidato"])

    def test_registro_de_busqueda(self):
        log = []
        youtube.search(CASES[0]["sc"], cfg=CFG, searcher=fake_searcher(CASES[0]), log=log)
        self.assertTrue(log and log[0]["intentos"] and "motivo" in log[0]["intentos"][0]["resultados"][0])

    def test_ytmusic_falla_pero_ytdlp_responde(self):
        def boom(q, n):
            raise youtube.SearchError("sin red")
        r = youtube.search(CASES[0]["sc"], cfg=CFG, searcher=fake_searcher(CASES[0]), music_searcher=boom)
        self.assertEqual(r["level"], CASES[0]["esperado"]["level"])

    def test_normalizacion(self):
        self.assertEqual(youtube.words("GIØ x HUMAN ERROR"), ["gio", "x", "human", "error"])
        self.assertEqual(youtube.artist_list("GIØ x HUMAN ERROR"), [["gio"], ["human", "error"]])
        self.assertEqual(youtube.artist_list("A，B、C ＆ D"), [["a"], ["b"], ["c"], ["d"]])
        self.assertEqual(youtube.channel_name({"channel": "Vukomire - Topic"}), "Vukomire")


if __name__ == "__main__":
    unittest.main()
