"""Las listas se exportan a rekordbox (nodo «Listas»), a M3U y a «My Lists» de VirtualDJ (`MyLists` de su carpeta principal)."""
import os
import sys
import tempfile
import types
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import djhub.core  # noqa: E402
from djhub import exporters  # noqa: E402

ANALISIS = {"duracion": 200.0, "bpm": 150.0, "energia": 7, "cues": [{"slot": 1, "nombre": "Intro", "pos": 0.3}]}


class ExportListas(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.root = base / "Musica"
        (self.root / "Hard Techno").mkdir(parents=True)
        (self.root / "Acid").mkdir()
        self.a = self.root / "Hard Techno" / "Uno - Tema A.mp3"
        self.b = self.root / "Hard Techno" / "Dos - Tema B.mp3"
        self.c = self.root / "Acid" / "Tres - Tema C.mp3"
        for p in (self.a, self.b, self.c):
            p.write_bytes(b"\0" * 64)
        os.environ["DJHUB_DATA"] = str(base / "data")
        exporters.save_cache({str(p): {**ANALISIS, "size": 64} for p in (self.a, self.b, self.c)})
        self.vdj = base / "VDJ"                      # carpeta de database.xml
        self.vdj.mkdir()
        (self.vdj / "database.xml").write_text("<VirtualDJ_Database/>", "utf-8")
        self.home = base / "Home"                    # carpeta principal de VirtualDJ
        self.mylists = self.home / "MyLists"
        self.mylists.mkdir(parents=True)
        self.order = self.mylists / "order"
        self.order.write_text("Mia\n", "utf-8")
        self.mia = self.mylists / "Mia.vdjfolder"
        self.mia.write_text("mia", "utf-8")
        self.raw = {"music_root": str(self.root), "base_dir": str(base / "trabajo"),
                    "analyzer": {"virtualdj_db": str(self.vdj / "database.xml")}}
        self.listas = [({"nombre": "Warm: up?"}, [str(self.c), str(self.a)]), ({"nombre": "Peak"}, [str(self.b)])]
        self.fake = types.SimpleNamespace(cargar=lambda: [{"id": 1}], filas_desde_tracks=lambda r, t: [],
                                          resolver_todas=lambda filas: self.listas)
        self.patches = [mock.patch("djhub.analyzer.vdj.vdj_home", lambda *a, **k: self.home),
                        mock.patch.object(djhub.core, "listas", self.fake, create=True),
                        mock.patch.dict(sys.modules, {"djhub.core.listas": self.fake})]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        os.environ.pop("DJHUB_DATA", None)
        self.tmp.cleanup()

    def _vdj_files(self):
        return sorted(f.name for f in self.mylists.iterdir())

    def test_rekordbox_con_nodo_listas(self):
        out = Path(self.tmp.name) / "rb.xml"
        exporters.export_rekordbox(self.raw, out, log=lambda *_: None)
        xml = ET.parse(out).getroot()
        ids = {t.get("Name"): t.get("TrackID") for t in xml.iter("TRACK") if t.get("TrackID")}
        hub = xml.find("PLAYLISTS/NODE/NODE")
        self.assertEqual(hub.get("Name"), "DJ hub")
        self.assertEqual(hub.get("Count"), "3")          # Acid, Hard Techno y Listas
        self.assertEqual({n.get("Name") for n in hub if n.get("Type") == "1"}, {"Acid", "Hard Techno"})
        listas = [n for n in hub if n.get("Name") == "Listas"][0]
        self.assertEqual(listas.get("Type"), "0")
        pl = {n.get("Name"): [t.get("Key") for t in n] for n in listas}
        self.assertEqual(pl["Warm: up?"], [ids["Tema C"], ids["Tema A"]])
        self.assertEqual(pl["Peak"], [ids["Tema B"]])

    def test_sin_listas_no_hay_nodo(self):
        self.listas.clear()
        self.fake.cargar = lambda: []
        out = Path(self.tmp.name) / "rb.xml"
        exporters.export_rekordbox(self.raw, out, log=lambda *_: None)
        hub = ET.parse(out).getroot().find("PLAYLISTS/NODE/NODE")
        self.assertEqual(hub.get("Count"), "2")
        self.assertFalse((Path(self.raw["base_dir"]) / "_export" / "listas").exists())
        self.assertEqual(self._vdj_files(), ["Mia.vdjfolder", "order"])

    def test_m3u_y_virtualdj(self):
        r = exporters.exportar_listas(self.raw, log=lambda *_: None)
        self.assertEqual((r["listas"], r["m3u"], r["virtualdj"]), (2, 2, 2))
        carpeta = Path(self.raw["base_dir"]) / "_export" / "listas"
        self.assertEqual(sorted(f.name for f in carpeta.iterdir()), ["Peak.m3u8", "Warm_ up_.m3u8"])
        lineas = (carpeta / "Warm_ up_.m3u8").read_text("utf-8").splitlines()
        self.assertEqual(lineas, ["#EXTM3U", "#EXTINF:200,Tres - Tema C", str(self.c),
                                  "#EXTINF:200,Uno - Tema A", str(self.a)])
        self.assertEqual(self._vdj_files(), ["DJ hub - Peak.vdjfolder", "DJ hub - Warm_ up_.vdjfolder",
                                             "Mia.vdjfolder", "order"])
        f = self.mylists / "DJ hub - Warm_ up_.vdjfolder"
        crudo = f.read_bytes()
        self.assertFalse(crudo.startswith(b"\xef\xbb\xbf"))
        self.assertIn(b"\r\n", crudo)
        self.assertNotIn(b"\n", crudo.replace(b"\r\n", b""))
        self.assertIn(b"\r\n\t<song ", crudo)
        songs = ET.parse(f).getroot().findall("song")
        self.assertEqual([s.get("path") for s in songs], [str(self.c), str(self.a)])
        self.assertEqual([s.get("idx") for s in songs], ["0", "1"])
        self.assertEqual(songs[0].get("size"), "64")
        self.assertEqual((songs[0].get("songlength"), songs[0].get("bpm")), ("200.0", "150.000"))
        self.assertEqual((songs[0].get("artist"), songs[0].get("title")), ("Tres", "Tema C"))
        self.assertEqual(self.order.read_text("utf-8"), "Mia\n")
        self.assertEqual(self.mia.read_text("utf-8"), "mia")

    def test_atributos_escapados(self):
        x = exporters._vdjfolder([str(self.a.with_name('A & "B" <c>.mp3'))], {})
        song = ET.fromstring(x).find("song")
        self.assertEqual(song.get("title"), 'A & "B" <c>')
        self.assertIsNone(song.get("size"))

    def test_limpia_playlists_viejas(self):
        pl = self.vdj / "Playlists"
        pl.mkdir()
        (pl / "DJ hub - Peak.m3u").write_text("x", "utf-8")
        exporters.exportar_listas(self.raw, log=lambda *_: None)
        self.assertFalse(pl.exists())
        pl.mkdir()
        (pl / "DJ hub - Peak.m3u").write_text("x", "utf-8")
        (pl / "mia.m3u").write_text("mia", "utf-8")
        exporters.exportar_listas(self.raw, log=lambda *_: None)
        self.assertEqual([f.name for f in pl.iterdir()], ["mia.m3u"])

    def test_borra_las_que_ya_no_existen(self):
        exporters.exportar_listas(self.raw, log=lambda *_: None)
        carpeta = Path(self.raw["base_dir"]) / "_export" / "listas"
        (carpeta / "otro.txt").write_text("x", "utf-8")
        del self.listas[0]
        exporters.exportar_listas(self.raw, log=lambda *_: None)
        self.assertEqual(sorted(f.name for f in carpeta.iterdir()), ["Peak.m3u8", "otro.txt"])
        self.assertEqual(self._vdj_files(), ["DJ hub - Peak.vdjfolder", "Mia.vdjfolder", "order"])
        self.listas.clear()
        self.fake.cargar = lambda: []
        exporters.exportar_listas(self.raw, log=lambda *_: None)
        self.assertEqual(self._vdj_files(), ["Mia.vdjfolder", "order"])
        self.assertEqual([f.name for f in carpeta.iterdir()], ["otro.txt"])
        self.assertEqual(self.mia.read_text("utf-8"), "mia")

    def test_sin_home_se_salta(self):
        with mock.patch("djhub.analyzer.vdj.vdj_home", lambda *a, **k: None):
            r = exporters.exportar_listas(self.raw, log=lambda *_: None)
        self.assertEqual((r["m3u"], r["virtualdj"]), (2, 0))
        self.assertEqual(self._vdj_files(), ["Mia.vdjfolder", "order"])

    def test_crea_mylists_si_hay_listas(self):
        self.order.unlink()
        self.mia.unlink()
        self.mylists.rmdir()
        r = exporters.exportar_listas(self.raw, log=lambda *_: None)
        self.assertEqual(r["virtualdj"], 2)
        self.listas.clear()
        self.mylists.joinpath("DJ hub - Peak.vdjfolder").unlink()
        self.mylists.joinpath("DJ hub - Warm_ up_.vdjfolder").unlink()
        self.mylists.rmdir()
        exporters.exportar_listas(self.raw, log=lambda *_: None)
        self.assertFalse(self.mylists.exists())

    def test_error_no_corta(self):
        msgs = []
        self.fake.cargar = mock.Mock(side_effect=RuntimeError("roto"))
        r = exporters.exportar_listas(self.raw, log=msgs.append)
        self.assertEqual(r["listas"], 0)
        self.assertTrue(any("roto" in m for m in msgs))



class TestVdjHome(unittest.TestCase):
    """Una prueba (DJHUB_DATA) nunca apunta al VirtualDJ real; la carpeta fijada en la config sí vale."""

    def test_con_djhub_data_y_sin_config_es_none(self):
        from djhub.analyzer import vdj
        with mock.patch.dict(os.environ, {"DJHUB_DATA": "x"}):
            self.assertIsNone(vdj.vdj_home())

    def test_carpeta_fijada(self):
        from djhub.analyzer import vdj
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"DJHUB_DATA": "x"}):
            self.assertEqual(vdj.vdj_home(d), Path(d))
            self.assertIsNone(vdj.vdj_home(str(Path(d) / "no-existe")))


if __name__ == "__main__":
    unittest.main()
