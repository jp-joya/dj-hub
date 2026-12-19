import os
os.environ.setdefault("DJHUB_SIN_AVISOS", "1")   # sin avisos reales de Windows al probar
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from djhub.analyzer import vdj


def _touch(p: Path):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("<VirtualDJ_Database/>", encoding="utf-8")
    return str(p)


class DatabaseForTest(unittest.TestCase):
    def test_documentos_como_respaldo(self):
        with tempfile.TemporaryDirectory() as d:
            docs = Path(d) / "Docs"
            db = _touch(docs / "VirtualDJ" / "database.xml")
            with mock.patch.object(vdj, "documents_dir", return_value=str(docs)):
                self.assertEqual(vdj.database_for(Path(d) / "musica"), db)

    def test_sin_ninguna_devuelve_vacio(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(vdj, "documents_dir", return_value=str(Path(d) / "vacio")):
                self.assertEqual(vdj.database_for(Path(d) / "musica", str(Path(d) / "no.xml")), "")

    def test_configurada_antes_que_documentos(self):
        with tempfile.TemporaryDirectory() as d:
            _touch(Path(d) / "Docs" / "VirtualDJ" / "database.xml")
            conf = _touch(Path(d) / "otra" / "database.xml")
            with mock.patch.object(vdj, "documents_dir", return_value=str(Path(d) / "Docs")):
                self.assertEqual(vdj.database_for("Z:\musica", conf), conf)

    def test_documents_dir_existe(self):
        self.assertTrue(vdj.documents_dir())


class DjCheckTest(unittest.TestCase):
    def test_estados(self):
        from djhub.ui import server
        with tempfile.TemporaryDirectory() as d:
            ok = _touch(Path(d) / "database.xml")
            otro = Path(d) / "otro.xml"
            otro.write_text("<a/>", encoding="utf-8")
            self.assertEqual(server.dj_check("virtualdj", ok, d)["estado"], "detectado")
            self.assertEqual(server.dj_check("virtualdj", str(otro), d)["estado"], "invalido")
            self.assertEqual(server.dj_check("virtualdj", str(Path(d) / "no.xml"), d)["estado"], "no_encontrado")
            rb = server.dj_check("rekordbox", "", d)
            self.assertEqual(rb["estado"], "detectado")
            self.assertTrue(rb["ruta"].endswith("rekordbox.xml"))
            self.assertEqual(server.dj_check("rekordbox", "", str(Path(d) / "nada"))["estado"], "sin_configurar")
            self.assertEqual(server.dj_check("ninguno")["estado"], "sin_configurar")

    def test_rekordbox_muestra_la_ruta_donde_se_exporta(self):
        from djhub import exporters
        from djhub.ui import server
        with tempfile.TemporaryDirectory() as d:
            musica = Path(d) / "Musica"
            musica.mkdir()
            for base in ("", str(Path(d) / "trabajo")):
                raw = {"music_root": str(musica), "base_dir": base, "export": {"target": "rekordbox"}}
                esperado = str(exporters.rekordbox_path(raw))
                self.assertEqual(server.dj_state(raw, str(musica))["ruta"], esperado)
                self.assertEqual(server.dj_check("rekordbox", "", str(musica), raw)["ruta"], esperado)


if __name__ == "__main__":
    unittest.main()
