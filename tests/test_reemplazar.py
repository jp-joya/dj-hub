"""Guardado atómico en Windows: si el destino está ocupado un instante («Acceso denegado»), se reintenta."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from djhub import config as hubcfg  # noqa: E402


class Reemplazar(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.src, self.dst = d / "a.tmp", d / "a.json"
        self.src.write_text("nuevo", "utf-8")
        self.dst.write_text("viejo", "utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_reintenta_si_el_destino_esta_ocupado(self):
        real = hubcfg.os.replace
        fallos = [PermissionError(5, "Acceso denegado")] * 3

        def replace(a, b):
            if fallos:
                raise fallos.pop()
            real(a, b)
        with mock.patch.object(hubcfg.os, "replace", side_effect=replace), mock.patch("time.sleep"):
            hubcfg.reemplazar(self.src, self.dst)
        self.assertEqual(self.dst.read_text("utf-8"), "nuevo")

    def test_si_sigue_ocupado_se_ve_el_error(self):
        with mock.patch.object(hubcfg.os, "replace", side_effect=PermissionError(5, "Acceso denegado")), \
                mock.patch("time.sleep"):
            with self.assertRaises(PermissionError):
                hubcfg.reemplazar(self.src, self.dst)


if __name__ == "__main__":
    unittest.main()
