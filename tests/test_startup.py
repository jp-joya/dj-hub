"""Arranque: si la carpeta de la app no se puede escribir, avisar (ventana + log) en vez de cerrarse en silencio."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from djhub import __main__ as m  # noqa: E402
from djhub import config  # noqa: E402


class Startup(unittest.TestCase):
    def test_writable_ok(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict("os.environ", {"DJHUB_DATA": str(Path(d) / "data"), "DJHUB_CONFIG": str(Path(d) / "config" / "config.json")}), \
                mock.patch.object(m, "_startup_error") as err:
            self.assertTrue(m._check_writable())
            err.assert_not_called()
            self.assertEqual(list((Path(d) / "config").iterdir()), [])   # la prueba de escritura no deja rastro

    def test_not_writable_warns(self):
        with mock.patch.object(config, "data_dir", side_effect=PermissionError(13, "Acceso denegado")), \
                mock.patch.object(m, "_startup_error") as err:
            self.assertFalse(m._check_writable())
        err.assert_called_once()
        self.assertIn("no puede escribir", err.call_args[0][0])

    def test_startup_error_logs_and_shows_box(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict("os.environ", {"LOCALAPPDATA": d}), \
                mock.patch.object(m.sys, "platform", "win32"), mock.patch("ctypes.windll", create=True) as windll:
            m._startup_error("fallo de prueba")
            self.assertIn("fallo de prueba", (Path(d) / "DJ hub" / "startup-error.log").read_text("utf-8"))
        windll.user32.MessageBoxW.assert_called_once()


if __name__ == "__main__":
    unittest.main()
