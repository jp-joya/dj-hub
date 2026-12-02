"""Catalogar género no debe deshacer carpetas elegidas a mano; la selección vacía no procesa todo."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from djhub.core import pipeline  # noqa: E402
from djhub.analyzer import cache as acache  # noqa: E402
from djhub.core import catalog  # noqa: E402
from djhub.core import organizer as om  # noqa: E402


class CatalogGenre(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["DJHUB_DATA"] = os.path.join(self.tmp.name, "data")
        self.root = Path(self.tmp.name, "Music")
        for f in ("Techno", "Hard Techno"):
            (self.root / f).mkdir(parents=True)
        self.cfg = mock.patch.dict(om.C, {"root": self.root, "genre": {"fallback": "Sin clasificar"},
                                          "default_genre": {"folder": "Sin clasificar"}}, clear=False)
        self.cfg.start()
        # la ruta siempre dice "Hard Techno" con seguridad
        self.patches = [mock.patch.object(om, n, **kw) for n, kw in {
            "route": {"return_value": ("Hard Techno", False, "")},
            "read_info": {"return_value": {"title": "", "duration": 1}},
            "load_review": {"return_value": []}, "save_review": {}, "collection_index": {},
            "write_tags": {}, "moved_cache": {},
            "genre_by_folder": {"return_value": {}},
        }.items()]
        for p in self.patches:
            p.start()
        self.notify = mock.patch.object(pipeline, "notify_done")
        self.notify.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.notify.stop()
        self.cfg.stop()
        os.environ.pop("DJHUB_DATA", None)
        self.tmp.cleanup()

    def _track(self, name, **extra):
        p = self.root / "Techno" / f"{name}.mp3"
        p.write_bytes(b"x")
        v = {"genero": [{"estilo": "x", "prob": 1.0}], "bpm": 150, "cues": [], **extra}
        return p, v

    def _process(self, paths, cache):
        R = pipeline.Run("t")
        analyzer = mock.MagicMock()
        with mock.patch.object(catalog, "_cache", return_value=cache), \
                mock.patch("djhub.analyzer.track.Analyzer", return_value=analyzer):
            catalog.process(R, [str(p) for p in paths], ["genero"])
        return R

    def test_no_mueve_carpeta_ok_ni_manual(self):
        p1, v1 = self._track("A - uno", carpeta_ok="Techno")
        p2, v2 = self._track("B - dos", manual={"carpeta": True})
        self._process([p1, p2], {str(p1): v1, str(p2): v2})
        self.assertTrue(p1.exists() and p2.exists())

    def test_mueve_si_hay_sugerencia(self):
        p, v = self._track("C - tres")
        self._process([p], {str(p): v})
        self.assertTrue((self.root / "Hard Techno" / p.name).exists())

    def test_solo_toca_las_rutas_dadas(self):
        p1, v1 = self._track("A - uno")
        p2, v2 = self._track("B - dos")
        self._process([p1], {str(p1): v1, str(p2): v2})
        self.assertFalse(p1.exists())
        self.assertTrue(p2.exists())

    def test_edit_carpeta_marca_manual(self):
        p, v = self._track("D - cuatro")
        acache.merge({str(p): v})
        r = catalog.edit(str(p), {"folder": "Hard Techno"})
        self.assertTrue(r["ok"])
        nv = acache.load()[r["path"]]
        self.assertEqual(nv["carpeta_ok"], "Hard Techno")
        self.assertTrue(nv["manual"]["carpeta"])

    def test_delete_moves_to_trash(self):
        p, v = self._track("A - B")
        acache.put(str(p), v)
        outside = Path(self.tmp.name, "fuera.mp3")
        outside.write_bytes(b"x")
        trash = Path(self.tmp.name, "_papelera")
        with mock.patch.dict(om.C, {"trash": trash}):
            r = catalog.delete([str(p), str(outside)])
        self.assertTrue(r["ok"])
        self.assertEqual(r["deleted"], 1)
        self.assertEqual(len(r["errors"]), 1)
        self.assertFalse(p.exists())
        self.assertTrue(outside.exists())
        self.assertEqual([f.name for f in trash.rglob("*.mp3")], ["A - B.mp3"])
        self.assertNotIn(str(p), acache.load())


if __name__ == "__main__":
    unittest.main()
