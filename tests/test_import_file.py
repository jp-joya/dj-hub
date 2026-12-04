"""Soltar audios en la ventana: nombre saneado, sin pisar, extensión rechazada."""
import os
os.environ.setdefault("DJHUB_SIN_AVISOS", "1")   # sin avisos reales de Windows al probar
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from djhub.core import organizer as om  # noqa: E402
from djhub.ui import server  # noqa: E402


class ImportFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.inbox = Path(self.tmp.name, "Music", "Nuevas")
        self.cfg = mock.patch.dict(om.C, {"inbox": self.inbox}, clear=False)
        self.cfg.start()

    def tearDown(self):
        self.cfg.stop()
        self.tmp.cleanup()

    def put(self, name, data=b"abc"):
        return server.save_import(name, io.BytesIO(data), len(data))

    def test_sanitize(self):
        r = self.put("..\\..\\evil/Art:ist - Ti?tle.MP3")
        self.assertTrue(r["ok"])
        self.assertEqual(Path(r["path"]).parent, self.inbox)
        self.assertEqual(r["name"], "Artist - Title.mp3")

    def test_no_overwrite(self):
        a, b, c = (self.put("x.flac", d) for d in (b"1", b"22", b"333"))
        self.assertEqual([a["name"], b["name"], c["name"]], ["x.flac", "x (2).flac", "x (3).flac"])
        self.assertEqual(Path(a["path"]).read_bytes(), b"1")

    def test_rejected(self):
        for n in ("virus.exe", "noext", "a.txt"):
            self.assertFalse(self.put(n)["ok"])
        self.assertEqual(list(self.inbox.glob("*")) if self.inbox.exists() else [], [])

    def test_size_and_truncated(self):
        self.assertFalse(server.save_import("a.mp3", io.BytesIO(b""), 0)["ok"])
        self.assertFalse(server.save_import("a.mp3", io.BytesIO(b""), server.IMPORT_MAX + 1)["ok"])
        self.assertFalse(server.save_import("a.mp3", io.BytesIO(b"ab"), 5)["ok"])
        self.assertEqual(list(self.inbox.glob("*")), [])


if __name__ == "__main__":
    unittest.main()
