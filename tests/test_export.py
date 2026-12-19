"""Pruebas de exportación (rekordbox) y del paquete para compartir.

    python -m unittest discover -s tests -v
"""
import json
import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from djhub import exporters  # noqa: E402

ANALYSIS = {"duracion": 200.0, "bpm": 150.0, "grid": {"periodo": 0.4, "anchor": -1.3}, "energia": 7, "key": {"key": "Am"},
            "cues": [{"slot": 1, "nombre": "Intro", "pos": 0.3}, {"slot": 4, "nombre": "Drop 1", "pos": 64.3}],
            "features": {}, "version": 2}


class Export(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "Mi Musica"
        (self.root / "Hard Techno").mkdir(parents=True)
        self.song = self.root / "Hard Techno" / "Artista & Otro - Tema (Edit).mp3"
        self.song.write_bytes(b"\0" * 2048)
        os.environ["DJHUB_DATA"] = str(Path(self.tmp.name) / "data")
        exporters.save_cache({str(self.song): {**ANALYSIS, "size": 2048}})
        self.raw = {"music_root": str(self.root)}

    def tearDown(self):
        os.environ.pop("DJHUB_DATA", None)
        self.tmp.cleanup()

    def test_primer_compas_positivo(self):
        self.assertAlmostEqual(exporters.first_downbeat(ANALYSIS), 0.3, places=3)   # -1.3 + 1.6

    def test_rekordbox_xml(self):
        out = exporters.export_rekordbox(self.raw, log=lambda *a: None)
        t = ET.parse(out).getroot().find("COLLECTION/TRACK")
        self.assertEqual(t.get("Artist"), "Artista & Otro")
        self.assertEqual(t.get("Genre"), "Hard Techno")
        self.assertIn("Mi%20Musica/Hard%20Techno/Artista%20%26%20Otro", t.get("Location"))
        self.assertTrue(t.get("Location").startswith("file://localhost/"))
        hot = [m for m in t.findall("POSITION_MARK") if m.get("Num") != "-1"]
        self.assertEqual([(m.get("Num"), m.get("Name")) for m in hot], [("0", "Intro"), ("3", "Drop 1")])
        self.assertEqual(t.find("TEMPO").get("Bpm"), "150.00")

    def test_rekordbox_sin_formatos_que_no_admite(self):
        opus = self.root / "Hard Techno" / "Artista - Otro tema.opus"
        opus.write_bytes(b"\0" * 1024)
        exporters.save_cache({str(opus): {**ANALYSIS, "size": 1024}})
        notas, registro = [], []
        out = exporters.export_rekordbox(self.raw, log=registro.append, nota=notas.append)
        coll = ET.parse(out).getroot().find("COLLECTION")
        self.assertEqual(coll.get("Entries"), "1")
        self.assertTrue(coll.find("TRACK").get("Location").endswith(".mp3"))
        self.assertEqual(notas, ["1 canción quedó fuera: rekordbox no admite su formato"])
        self.assertTrue(any(opus.name in x for x in registro))
        pack = exporters.export_pack(self.raw, out=Path(self.tmp.name) / "o.zip", audio=False, log=lambda *a: None)
        with zipfile.ZipFile(pack) as z:
            self.assertNotIn(b".opus", z.read("rekordbox.xml"))
            self.assertIn(b".opus", z.read("virtualdj.xml"))      # VirtualDJ sí lo lee

    def test_paquete_sin_djhub_e_importar(self):
        pack = exporters.export_pack(self.raw, out=Path(self.tmp.name) / "p.zip", audio=True, log=lambda *a: None)
        with zipfile.ZipFile(pack) as z:
            names = set(z.namelist())
            for f in ("rekordbox.xml", "virtualdj.xml", "instalar-virtualdj.bat", "instalar-rekordbox.bat", "LEEME.txt",
                      "manifest.json", "Musica/Hard Techno/Artista & Otro - Tema (Edit).mp3"):
                self.assertIn(f, names)
            self.assertIn(b"__CARPETA__", z.read("virtualdj.xml"))
            self.assertIn(b'Bpm="0.400000"', z.read("virtualdj.xml"))      # VirtualDJ usa el BPM de DJ hub
            self.assertIn(b'Key="Am"', z.read("virtualdj.xml"))
            self.assertEqual(json.loads(z.read("manifest.json"))["tracks"][0]["analysis"]["key"], {"key": "Am"})
            self.assertEqual(json.loads(z.read("manifest.json"))["format"], exporters.PACK_FORMAT)
        other = Path(self.tmp.name) / "amigo"
        other.mkdir()
        res = exporters.import_pack({"music_root": str(other)}, pack, log=lambda *a: None)
        self.assertEqual(res["importadas"], 1)
        self.assertTrue((other / "Hard Techno" / self.song.name).exists())
        self.assertIn(str(other / "Hard Techno" / self.song.name), exporters.load_cache())


if __name__ == "__main__":
    unittest.main()
