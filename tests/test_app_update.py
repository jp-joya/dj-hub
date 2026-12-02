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

    def test_check_network_error(self):
        with mock.patch.object(au, "_fetch_release", side_effect=OSError("sin red")):
            st = au.check(force=True)
        self.assertIn("sin red", st["error"])


if __name__ == "__main__":
    unittest.main()
