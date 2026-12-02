"""Deshacer borrar/mover: ida y vuelta, y nunca pisa archivos."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from djhub.core import catalog  # noqa: E402
from djhub.core import organizer as om  # noqa: E402


class Undo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["DJHUB_DATA"] = os.path.join(self.tmp.name, "data")
        self.root = Path(self.tmp.name, "Music")
        (self.root / "Techno").mkdir(parents=True)
        self.f = self.root / "Techno" / "A - B.mp3"
        self.f.write_bytes(b"x")
        Path(self.tmp.name, "_config").mkdir()
        self.cfg = mock.patch.dict(om.C, {"root": self.root, "trash": Path(self.tmp.name, "_papelera"), "cfgdir": Path(self.tmp.name, "_config")}, clear=False)
        self.cfg.start()
        self.ci = mock.patch.object(om, "collection_index")
        self.ci.start()

    def tearDown(self):
        self.ci.stop()
        self.cfg.stop()
        self.tmp.cleanup()

    def test_round_trip(self):
        r = catalog.delete([str(self.f)])
        self.assertEqual(r["deleted"], 1)
        trash = Path(r["moved"][str(self.f)])
        self.assertTrue(trash.is_file() and not self.f.exists())
        u = catalog.undo(r["moved"])
        self.assertEqual((u["restored"], u["skipped"]), (1, []))
        self.assertTrue(self.f.is_file() and not trash.exists())

    def test_trash_outside_library_and_untrusted_source(self):
        r = catalog.delete([str(self.f)])
        trash = Path(r["moved"][str(self.f)])
        self.assertFalse(trash.resolve().is_relative_to(self.root.resolve()))
        self.assertEqual(catalog.undo(r["moved"])["restored"], 1)
        evil = Path(self.tmp.name, "otro.mp3")           # ni biblioteca ni papelera: no se toca
        evil.write_bytes(b"y")
        u = catalog.undo({str(self.root / "Techno" / "z.mp3"): str(evil)})
        self.assertEqual((u["restored"], evil.exists()), (0, True))

    def test_analysis_survives_delete_and_undo(self):
        from djhub.analyzer import cache as acache
        entry = {"bpm": 150.0, "energia": 8, "key": {"camelot": "8A"}, "cues": [{"slot": 1, "nombre": "Intro", "pos": 1.0}], "version": 1}
        acache.update(lambda c: c.__setitem__(str(self.f), dict(entry)))
        r = catalog.delete([str(self.f)])
        self.assertNotIn(str(self.f), acache.load())          # fuera del análisis activo mientras está en la papelera
        self.assertEqual(catalog.undo(r["moved"])["restored"], 1)
        got = acache.load()[str(self.f)]
        self.assertEqual((got["bpm"], got["energia"], got["key"], got["cues"]), (150.0, 8, {"camelot": "8A"}, entry["cues"]))
        self.assertEqual(om.jload(Path(self.tmp.name, "_config", "papelera_analisis.json"), {"x": 1}), {})

    def test_no_overwrite(self):
        r = catalog.delete([str(self.f)])
        self.f.write_bytes(b"nuevo")
        u = catalog.undo(r["moved"])
        self.assertEqual(u["restored"], 0)
        self.assertEqual(len(u["skipped"]), 1)
        self.assertEqual(self.f.read_bytes(), b"nuevo")
        self.assertTrue(Path(r["moved"][str(self.f)]).is_file())

    def test_outside_library_and_missing(self):
        out = Path(self.tmp.name, "otro.mp3")
        out.write_bytes(b"y")
        u = catalog.undo({str(self.root / "Techno" / "z.mp3"): str(out), str(self.f): str(Path(self.tmp.name, "_papelera", "no.mp3"))})
        self.assertEqual(u["restored"], 0)
        self.assertEqual(len(u["skipped"]), 2)
        self.assertTrue(out.exists())


if __name__ == "__main__":
    unittest.main()
