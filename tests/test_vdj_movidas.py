"""Canciones que DJ hub mueve: su ruta cambia en database.xml (no pierden cues ni historial). Sin VirtualDJ real."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from djhub.analyzer import vdj  # noqa: E402


class Movidas(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.musica = d / "musica"
        (self.musica / "Schranz").mkdir(parents=True)
        (self.musica / "Hard Techno").mkdir()
        self.vieja = self.musica / "Hard Techno" / "A - Tema.m4a"
        self.nueva = self.musica / "Schranz" / "A - Tema.m4a"
        self.nueva.write_bytes(b"x" * 1234)                       # ya se movió (y los tags cambiaron el tamaño)
        self.db = d / "database.xml"
        self.db.write_text('<?xml version="1.0" encoding="UTF-8"?>\n<VirtualDJ_Database Version="8">'
                           f'<Song FilePath="{self.vieja}" FileSize="999"><Poi Name="Drop 1" Pos="60" Num="4" /></Song>'
                           '</VirtualDJ_Database>', "utf-8")
        self.env = mock.patch.dict(os.environ, {"DJHUB_DATA": str(d / "data")})
        self.env.start()
        (d / "data").mkdir()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def registrar(self, pares, abierto=False):
        with mock.patch.object(vdj, "virtualdj_running", return_value=abierto):
            return vdj.registrar_movidas(pares, self.musica, str(self.db))

    def test_con_virtualdj_cerrado_cambia_la_ruta_y_el_tamano(self):
        self.assertEqual(self.registrar([(str(self.vieja), str(self.nueva))]), "ok")
        t = self.db.read_text("utf-8")
        self.assertIn(f'FilePath="{self.nueva}"', t)
        self.assertIn('FileSize="1234"', t)
        self.assertIn("Drop 1", t)                                   # el historial y los cues siguen
        self.assertTrue(any((self.db.parent / "backups-djhub").glob("database-*.xml")))

    def test_con_virtualdj_abierto_queda_pendiente_y_se_aplica_despues(self):
        antes = self.db.read_text("utf-8")
        self.assertEqual(self.registrar([(str(self.vieja), str(self.nueva))], abierto=True), "pendiente")
        self.assertEqual(self.db.read_text("utf-8"), antes)          # no se toca con VirtualDJ abierto
        self.assertEqual(len(vdj.pendientes()), 1)
        self.assertEqual(self.registrar([]), "ok")                   # al cerrarse
        self.assertIn(f'FilePath="{self.nueva}"', self.db.read_text("utf-8"))
        self.assertEqual(vdj.pendientes(), [])

    def test_movimientos_encadenados(self):
        intermedia = self.musica / "Hard Techno" / "otra" / "A - Tema.m4a"
        self.registrar([(str(self.vieja), str(intermedia))], abierto=True)
        self.registrar([(str(intermedia), str(self.nueva))], abierto=True)
        self.assertEqual(vdj.pendientes(), [(str(self.vieja), str(self.nueva))])

    def test_sin_base_de_virtualdj(self):
        with mock.patch.object(vdj, "database_for", return_value=""):
            self.assertEqual(vdj.registrar_movidas([("a", "b")], self.musica), "sin_vdj")


if __name__ == "__main__":
    unittest.main()
