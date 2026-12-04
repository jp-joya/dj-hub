"""Lo que no bajó de SoundCloud pero ya tiene un equivalente de YouTube solo cuenta si sigue en disco."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from djhub.core import organizer as om  # noqa: E402

SC = {"id": "111", "artist": "Artista", "title": "Tema (Extended Mix)", "duration": 280}
META = {"111": SC, "ytAAAAAAAAA": {**SC, "source": "youtube", "sc_dur": 280}}


class EquivalenteEnDisco(unittest.TestCase):
    def fallidas(self, coleccion):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "inbox").mkdir()
            (d / "descargadas_yt.txt").write_text("youtube ytAAAAAAAAA\n", "utf-8")
            C = {**om.C, "cfgdir": d, "inbox": d / "inbox", "cfg": {**om.DEFAULTS, **om.C.get("cfg", {})}}
            with mock.patch.object(om, "C", C), mock.patch.object(om, "load_meta", return_value=META), \
                 mock.patch.object(om, "collection_index", return_value=coleccion):
                return [x["id"] for x in om.stage_failed({"track_ids": ["111"]})]

    def test_otra_version_en_la_biblioteca_cuenta(self):
        self.assertEqual(self.fallidas([{"core": "tema", "ver": "", "dur": 208, "artists": {"artista"}}]), [])

    def test_si_la_borraste_se_busca_de_nuevo(self):
        self.assertEqual(self.fallidas([]), ["111"])

    def test_otra_cancion_no_cuenta(self):
        self.assertEqual(self.fallidas([{"core": "otro", "ver": "", "dur": 280, "artists": {"artista"}}]), ["111"])


if __name__ == "__main__":
    unittest.main()
