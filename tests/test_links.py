"""Limpieza de links y género desde el nombre de la playlist."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from djhub.core import genres, links  # noqa: E402


class Links(unittest.TestCase):
    def test_quita_parametros_de_soundcloud(self):
        u = ("https://soundcloud.com/juan-joya-930744244/sets/psytrance?si=f122180a575645f585e02526b42c3248"
             "&amp;utm_source=clipboard&amp;utm_medium=text&amp;utm_campaign=social_sharing")
        self.assertEqual(links.clean_url(u), "https://soundcloud.com/juan-joya-930744244/sets/psytrance")

    def test_youtube_conserva_v_y_list(self):
        self.assertEqual(links.clean_url("https://www.youtube.com/watch?v=abc123DEF45&si=xx&t=30&list=PL1"),
                         "https://www.youtube.com/watch?v=abc123DEF45&list=PL1")

    def test_varios_links(self):
        t = "https://soundcloud.com/a/sets/techno?si=1\nhttps://soundcloud.com/a/sets/psytrance, https://soundcloud.com/a/sets/techno"
        self.assertEqual(links.split_links(t), ["https://soundcloud.com/a/sets/techno", "https://soundcloud.com/a/sets/psytrance"])

    def test_genero_desde_playlist(self):
        S = genres.settings({})
        fam, kw = list(S["families"]), S["keywords"]
        self.assertEqual(links.genre_from_name("psytrance", [], fam, kw), "Psytrance")
        self.assertEqual(links.genre_from_name("Hard Techno 2026", [], fam, kw), "Hard Techno")
        self.assertEqual(links.genre_from_name("hardtechno", [], fam, kw), "Hard Techno")
        self.assertEqual(links.genre_from_name("schranz", [], fam, kw), "Schranz")
        self.assertEqual(links.genre_from_name("mis favoritas", [], fam, kw), "")
        self.assertEqual(links.genre_from_name("Industrial", [], fam, kw, S["style_to_family"]), "Hard Techno")
        self.assertEqual(links.genre_from_name("HardGroove", ["HardGroove", "Trance"], fam, kw), "HardGroove")
        self.assertEqual(links.playlist_slug("https://soundcloud.com/x/sets/speed-garage"), "speed garage")


if __name__ == "__main__":
    unittest.main()
