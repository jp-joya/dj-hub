"""Hardcore/Hardstyle solo con tempos que les corresponden."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from djhub.core import genres  # noqa: E402


class Tempo(unittest.TestCase):
    def setUp(self):
        self.S = genres.settings({})

    def test_hardcore_lento_va_a_hard_techno(self):
        d = genres.decide([{"estilo": "Hardcore", "prob": 0.6}], "", self.S, bpm=135)
        self.assertEqual(d["family"], "Hard Techno")

    def test_hardcore_de_verdad_se_queda(self):
        d = genres.decide([{"estilo": "Hardcore", "prob": 0.6}], "", self.S, bpm=175)
        self.assertEqual(d["family"], "Hardcore")

    def test_medio_tempo_detectado(self):
        d = genres.decide([{"estilo": "Gabber", "prob": 0.6}], "", self.S, bpm=95)
        self.assertEqual(d["family"], "Hardcore")

    def test_happy_hardcore_lento_es_hands_up(self):
        d = genres.decide([{"estilo": "Happy Hardcore", "prob": 0.6}], "", self.S, bpm=150)
        self.assertEqual(d["family"], "Hands Up")


if __name__ == "__main__":
    unittest.main()
