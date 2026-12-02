"""El XML de rekordbox que genera DJ hub se lee de vuelta para saber qué falta importar."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from djhub import exporters


class RbXmlTest(unittest.TestCase):
    def test_rutas_del_xml(self):
        d = Path(tempfile.mkdtemp())
        song = d / "Música" / "Artista - Tema (Extended Mix).mp3"
        song.parent.mkdir()
        song.write_bytes(b"x")
        xml = d / "rekordbox.xml"
        xml.write_text(f'<DJ_PLAYLISTS><COLLECTION><TRACK Location="{exporters.location(song)}"/></COLLECTION></DJ_PLAYLISTS>', "utf-8")
        with mock.patch.object(exporters, "rekordbox_path", lambda raw: xml):
            paths = exporters.xml_paths({})
        self.assertIn(os.path.normcase(os.path.normpath(str(song.resolve()))), paths)


if __name__ == "__main__":
    unittest.main()
