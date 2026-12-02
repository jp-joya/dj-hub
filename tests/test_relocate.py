"""Pruebas de mover-rutas y de la carpeta de trabajo separada.

    python -m unittest discover -s tests -v
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from djhub import config as hubcfg  # noqa: E402
from djhub.analyzer.relocate import _mapper  # noqa: E402


class RelocateTest(unittest.TestCase):
    def test_mapper_prueba_destinos_en_orden(self):
        with tempfile.TemporaryDirectory() as d:
            new, base = Path(d, "DJ", "Music"), Path(d, "DJ")
            (new / "Techno").mkdir(parents=True)
            (new / "Techno" / "a.mp3").write_bytes(b"x")
            (base / "_papelera").mkdir()
            (base / "_papelera" / "b.mp3").write_bytes(b"x")
            old = os.path.join(d, "Music")
            m = _mapper(old, [str(new), str(base)])
            self.assertEqual(m(os.path.join(old, "Techno", "a.mp3")), str(new / "Techno" / "a.mp3"))
            self.assertEqual(m(os.path.join(old, "_papelera", "b.mp3")), str(base / "_papelera" / "b.mp3"))
            self.assertIsNone(m(os.path.join(old, "Techno", "no-existe.mp3")))
            self.assertIsNone(m(os.path.join(d, "Musica", "a.mp3")))

    def test_base_dir(self):
        self.assertEqual(hubcfg.base_dir({"music_root": "X:/M"}), Path("X:/M"))
        self.assertEqual(hubcfg.base_dir({"music_root": "X:/M", "base_dir": "X:/B"}), Path("X:/B"))


if __name__ == "__main__":
    unittest.main()
