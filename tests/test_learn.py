"""El clasificador aprendido usa las carpetas de la biblioteca como ejemplos."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from djhub.core import learn  # noqa: E402


def feats(bpm):
    return {"bpm": bpm, "loud_db": 40, "low_ratio_db": -5, "centroid_hz": 3000, "flatness": 0.2, "perc": 0.4, "full_ratio": 0.5}


class Learn(unittest.TestCase):
    def test_aprende_de_las_carpetas(self):
        root = Path(tempfile.gettempdir()) / "lib"
        cache = {}
        for i in range(20):    # 'Trance' de una biblioteca real = lo que MAEST llama Happy Hardcore
            cache[str(root / "Trance" / f"t{i}.m4a")] = {"genero": [{"estilo": "Happy Hardcore", "prob": 0.6}, {"estilo": "Hands Up", "prob": 0.3}], "features": feats(160)}
            cache[str(root / "Industrial" / f"i{i}.m4a")] = {"genero": [{"estilo": "Hardstyle", "prob": 0.7}, {"estilo": "Industrial", "prob": 0.3}], "features": feats(150)}
        learn._labels = lambda: ({"Happy Hardcore": 0, "Hands Up": 1, "Hardstyle": 2, "Industrial": 3}, 4)
        m = learn.build(root, ["Trance", "Industrial"], cache)
        p = learn.predict([{"estilo": "Happy Hardcore", "prob": 0.5}], feats(162), m=m)
        self.assertEqual(p["folder"], "Trance")
        self.assertGreaterEqual(p["share"], 0.9)
        p = learn.predict([{"estilo": "Hardstyle", "prob": 0.8}], feats(150), m=m)
        self.assertEqual(p["folder"], "Industrial")

    def test_el_artista_suma(self):
        root = Path(tempfile.gettempdir()) / "lib2"
        cache = {}
        for i in range(20):
            cache[str(root / "Trance" / f"t{i}.m4a")] = {"genero": [{"estilo": "Happy Hardcore", "prob": 0.6}], "features": feats(160)}
            cache[str(root / "Psytrance" / f"p{i}.m4a")] = {"genero": [{"estilo": "Psy-Trance", "prob": 0.8}], "features": feats(145)}
        for i in range(4):     # Funk Tribu suena a psy pero tú lo tienes en Trance
            cache[str(root / "Trance" / f"Funk Tribu - t{i}.m4a")] = {"genero": [{"estilo": "Psy-Trance", "prob": 0.8}], "features": feats(145)}
        learn._labels = lambda: ({"Happy Hardcore": 0, "Psy-Trance": 1}, 2)
        m = learn.build(root, ["Trance", "Psytrance"], cache)
        psy = [{"estilo": "Psy-Trance", "prob": 0.8}]
        self.assertEqual(learn.predict(psy, feats(145), m=m)["folder"], "Psytrance")
        p = learn.predict(psy, feats(145), m=m, artist="Funk Tribu & Otro - Nueva.m4a")
        self.assertEqual(p["folder"], "Trance")
        self.assertEqual(p["artista"], ("Trance", 4))
        self.assertEqual(learn.artists_of("DJ Mad Dog x AniMe feat. MC - Tema.mp3"), ["mad dog", "anime", "mc"])

    def test_sin_ejemplos_no_hay_modelo(self):
        learn._labels = lambda: ({"Techno": 0}, 1)
        self.assertIsNone(learn.build(Path("x"), ["A"], {}))


if __name__ == "__main__":
    unittest.main()
