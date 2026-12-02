"""Actualización de DJ hub: comparar versiones y modo desarrollo. Sin red."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from djhub.core import app_update as au  # noqa: E402


class AppUpdate(unittest.TestCase):
    def test_versions(self):
        self.assertTrue(au.newer("1.1.0", "1.0.0"))
        self.assertTrue(au.newer("1.10.0", "1.9.0"))
        self.assertFalse(au.newer("1.0.0", "1.0.0"))
        self.assertFalse(au.newer("0.9", "1.0.0"))
        self.assertFalse(au.newer("", "1.0.0"))

    def test_dev_detection(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(au, "APP_ROOT", Path(d)):
                self.assertFalse(au.is_dev())
                (Path(d) / ".git").mkdir()
                self.assertTrue(au.is_dev())

    def test_check_and_dev_never_downloads(self):
        rel = {"tag_name": "v99.0.0", "body": "x" * 3000,
               "assets": [{"name": "DJhub-Setup.exe", "browser_download_url": "https://x/y.exe", "size": 5}]}
        with tempfile.TemporaryDirectory() as d, mock.patch.object(au, "APP_ROOT", Path(d)), \
                mock.patch.object(au, "_fetch_release", return_value=rel):
            (Path(d) / ".git").mkdir()
            st = au.check(force=True)
            self.assertTrue(st["available"] and st["dev"])
            self.assertEqual((st["latest"], len(st["notes"])), ("99.0.0", 1500))
            with mock.patch.object(au.threading, "Thread") as th:
                self.assertFalse(au.download()["ok"])
                th.assert_not_called()
            self.assertFalse(au.install()["ok"])

    def _install_with(self, code):
        """install() con un instalador «descargado» falso y ShellExecuteW simulado: devuelve (resultado, mock, shutdown)."""
        with tempfile.TemporaryDirectory() as d:
            exe = Path(d) / "DJhub-Setup.exe"
            exe.write_bytes(b"x")
            shutdown = mock.Mock()
            with mock.patch.object(au, "APP_ROOT", Path(d) / "app"), mock.patch.object(au.sys, "platform", "win32"), \
                    mock.patch.dict(au.STATE, {"ready": True}), mock.patch.dict(au._asset, {"path": str(exe)}), \
                    mock.patch.object(au, "_shell_execute_runas", return_value=code) as se, \
                    mock.patch.object(au.time, "sleep"), \
                    mock.patch.object(au.threading, "Thread", side_effect=lambda target, daemon: mock.Mock(start=target)):
                r = au.install(shutdown=shutdown)
            return r, se, shutdown, str(exe)

    def test_install_elevated_ok(self):
        r, se, shutdown, exe = self._install_with(42)
        self.assertTrue(r["ok"])
        se.assert_called_once()
        self.assertEqual(se.call_args[0][0], exe)
        self.assertIn("/VERYSILENT", se.call_args[0][1])
        shutdown.assert_called_once()          # cierra la app para que el instalador pueda reemplazar archivos

    def test_install_uac_cancelled_keeps_app(self):
        for code in (au.SE_ERR_ACCESSDENIED, au.ERROR_CANCELLED):
            r, se, shutdown, _ = self._install_with(code)
            self.assertFalse(r["ok"])
            self.assertIn("administrador", r["error"])
            shutdown.assert_not_called()       # la app sigue abierta

    def test_install_other_error(self):
        r, _, shutdown, _ = self._install_with(2)
        self.assertFalse(r["ok"])
        self.assertIn("código 2", r["error"])
        shutdown.assert_not_called()

    def test_check_network_error(self):
        with mock.patch.object(au, "_fetch_release", side_effect=OSError("sin red")):
            st = au.check(force=True)
        self.assertIn("sin red", st["error"])


if __name__ == "__main__":
    unittest.main()
