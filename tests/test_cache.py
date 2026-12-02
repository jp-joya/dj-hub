"""La caché de análisis no debe perder entradas al mover canciones ni con lecturas fallidas."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from djhub.analyzer import cache  # noqa: E402


class Cache(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["DJHUB_DATA"] = self.tmp.name
        cache.merge({f"D:\\M\\Trance\\{i}.m4a": {"bpm": 140 + i, "cues": []} for i in range(30)})

    def tearDown(self):
        os.environ.pop("DJHUB_DATA", None)
        self.tmp.cleanup()

    def test_mover_mientras_el_analizador_guarda(self):
        snapshot = cache.load()                      # el analizador arranca con una copia
        cache.move("D:\\M\\Trance\\1.m4a", "D:\\M\\Techno\\1.m4a", 1, 1.0)   # se mueve una canción
        cache.put("D:\\M\\Nuevas\\x.m4a", {"bpm": 150})                     # el analizador guarda otra
        c = cache.load()
        self.assertIn("D:\\M\\Techno\\1.m4a", c)
        self.assertNotIn("D:\\M\\Trance\\1.m4a", c)
        self.assertEqual(len(c), len(snapshot) + 1)

    def test_archivo_ilegible_no_se_pisa(self):
        cache.path().write_text("{roto", "utf-8")
        with self.assertRaises(cache.CacheError):
            cache.put("x", {})
        self.assertEqual(cache.path().read_text("utf-8"), "{roto")

    def test_no_borra_media_caché_de_golpe(self):
        with self.assertRaises(cache.CacheError):
            cache.save({"solo": {}})
        self.assertEqual(len(cache.load()), 30)

    def test_backup(self):
        cache.put("y", {"bpm": 1})
        self.assertTrue(list((Path(self.tmp.name) / "backups").glob("analisis-*.json")))


if __name__ == "__main__":
    unittest.main()
