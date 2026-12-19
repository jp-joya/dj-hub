"""«Revisar carpeta de género»: solo aparecen canciones con una carpeta sugerida, «Dejar aquí» se recuerda
(también en subcarpetas) y la lista cuenta lo mismo que la tabla."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from djhub.analyzer import cache as acache  # noqa: E402
from djhub.analyzer import rekordbox_keys as rbk  # noqa: E402
from djhub.analyzer.library import ANALYSIS_VERSION  # noqa: E402
from djhub.core import catalog  # noqa: E402
from djhub.core import organizer as om  # noqa: E402


class RevisarCarpeta(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["DJHUB_DATA"] = os.path.join(self.tmp.name, "data")
        self.root = Path(self.tmp.name, "Music")
        for f in ("Techno", "Hard Techno", "Sin clasificar"):
            (self.root / f).mkdir(parents=True)
        self.cfg = mock.patch.dict(om.C, {"root": self.root, "raw": {}, "cfg": {}, "cfgdir": Path(self.tmp.name, "cfg"), "genre": {"fallback": "Sin clasificar"},
                                          "default_genre": {"folder": "Sin clasificar"}}, clear=False)
        self.cfg.start()
        self.patches = [mock.patch.object(om, "route", return_value=("Hard Techno", False, "")),
                        mock.patch.object(om, "music_folders", return_value=["Techno", "Hard Techno", "Sin clasificar"]),
                        mock.patch.object(om, "read_info", return_value={"title": "", "duration": 1}),
                        mock.patch.object(om, "genre_by_folder", return_value={}), mock.patch.object(om, "write_tags"),
                        mock.patch.object(om, "collection_index"),
                        mock.patch.object(catalog, "_vdj_paths", return_value=None),
                        mock.patch.object(catalog, "_vdj_keys", return_value={}),
                        mock.patch.object(rbk, "enabled", return_value=False),
                        mock.patch.object(rbk, "available", return_value=False),
                        mock.patch.object(acache, "relink", return_value=0)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.cfg.stop()
        os.environ.pop("DJHUB_DATA", None)
        self.tmp.cleanup()

    def _track(self, folder, name, sub="", genero=True, **extra):
        d = self.root / folder / sub if sub else self.root / folder
        d.mkdir(parents=True, exist_ok=True)
        p = d / f"{name}.mp3"
        p.write_bytes(b"x")
        v = {"version": ANALYSIS_VERSION, "size": 1, "bpm": 150, "cues": [], **extra}
        if genero:
            v["genero"] = [{"estilo": "x", "prob": 1.0}]
        acache.merge({str(p): v})
        return p

    def _rows(self):
        with mock.patch.object(catalog, "_cache", side_effect=acache.load):
            data = catalog.scan()
        return {r["name"]: r for r in data["tracks"]}, data["counts"]

    def test_sin_genero_no_entra_en_la_lista(self):
        # analizada sin género (modelo apagado): no hay carpeta que sugerir, así que no hay nada que revisar
        self._track("Techno", "A - sin genero", genero=False)
        self._track("Techno", "B - con genero")
        rows, counts = self._rows()
        self.assertEqual(rows["A - sin genero"]["suggested"], "")
        self.assertEqual(rows["B - con genero"]["suggested"], "Hard Techno")
        self.assertEqual(counts["genero_distinto"], 1)

    def test_dejar_aqui_se_recuerda(self):
        p = self._track("Techno", "C - tres")
        self.assertEqual(catalog.dismiss([str(p)]), 1)
        rows, counts = self._rows()
        self.assertEqual(rows["C - tres"]["suggested"], "")
        self.assertEqual(counts["genero_distinto"], 0)

    def test_dejar_aqui_en_subcarpeta(self):
        # la carpeta de género es la de primer nivel, no la subcarpeta inmediata
        p = self._track("Techno", "D - cuatro", sub="Peak")
        self.assertEqual(catalog.dismiss([str(p)]), 1)
        self.assertEqual(acache.load()[str(p)]["carpeta_ok"], "Techno")
        rows, _ = self._rows()
        self.assertEqual(rows["D - cuatro"]["suggested"], "")

    def test_dejar_aqui_ruta_vieja_no_cuenta(self):
        self.assertEqual(catalog.dismiss([str(self.root / "Techno" / "no existe.mp3")]), 0)

    def test_mover_a_la_sugerida_no_vuelve(self):
        p = self._track("Techno", "E - cinco")
        r = catalog.edit(str(p), {"folder": "Hard Techno"})
        self.assertTrue(r["ok"])
        rows, counts = self._rows()
        self.assertEqual(rows["E - cinco"]["folder"], "Hard Techno")
        self.assertEqual(rows["E - cinco"]["suggested"], "")
        self.assertEqual(counts["genero_distinto"], 0)

    def test_mover_a_otra_carpeta_no_vuelve(self):
        # el usuario elige otra carpeta distinta de la sugerida: no se le vuelve a sugerir
        p = self._track("Sin clasificar", "F - seis")
        r = catalog.edit(str(p), {"folder": "Techno"})
        self.assertTrue(r["ok"])
        rows, _ = self._rows()
        self.assertEqual(rows["F - seis"]["suggested"], "")

    def test_procesar_sin_genero_no_la_mueve(self):
        # el paso «género» no hace nada sin género: por eso esa fila nunca debe ofrecerse
        p = self._track("Techno", "G - siete", genero=False)
        self.assertEqual(catalog._suggest_folder(p, acache.load()[str(p)], "Techno"), "")


if __name__ == "__main__":
    unittest.main()
