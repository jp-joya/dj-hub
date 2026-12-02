"""Sobrescribir BPM/grid y tonalidad en VirtualDJ.

    python -m unittest discover -s tests -v
"""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from djhub.analyzer import vdj  # noqa: E402

SONG = r"D:\M\a.mp3"
XML = r"""<?xml version="1.0" encoding="UTF-8"?>
<VirtualDJ_Database Version="2026">
 <Song FilePath="D:\M\a.mp3" FileSize="1">
  <Tags Author="A" Title="T" Bpm="0.500000" Key="C" />
  <Scan Version="801" Bpm="0.500000" Phase="0.1" AltBpm="0.75" Rigid="0.5" Key="C" BeatGrid="9746[0.1:3]" />
 </Song>
</VirtualDJ_Database>
"""


class TempoTest(unittest.TestCase):
    def test_sobrescribe_bpm_grid_y_key(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, "database.xml")
            p.write_text(XML, "utf-8")
            db = vdj.VdjDatabase(p)
            self.assertTrue(db.set_tempo_key(SONG, 150.0, 0.25, "Am"))
            s = db.song(SONG)
            t, sc = s.find("Tags"), s.find("Scan")
            self.assertEqual((t.get("Bpm"), t.get("Key")), ("0.400000", "Am"))
            self.assertEqual((sc.get("Bpm"), sc.get("Phase"), sc.get("Key")), ("0.400000", "0.250000", "Am"))
            for a in ("BeatGrid", "Rigid", "AltBpm"):
                self.assertIsNone(sc.get(a))
            self.assertFalse(db.set_tempo_key(SONG, 150.0, 0.25, "Am"))   # ya estaba igual
            self.assertFalse(db.set_tempo_key(r"D:\M\no.mp3", 150.0))


if __name__ == "__main__":
    unittest.main()
