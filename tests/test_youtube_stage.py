"""Flujo de lo que no baja de SoundCloud: YouTube (bajar / por confirmar) y, lo último, Faltantes. Sin red."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from djhub.core import equivalentes, missing, pipeline, youtube  # noqa: E402
from djhub.core import organizer as om  # noqa: E402


def sc(i):
    return {"id": i, "artist": "", "title": f"Artista - Tema {i}", "duration": 200, "url": f"https://sc/{i}",
            "reason": "protegida (DRM)", "playlist": "Lista", "playlist_folder": "Schranz"}


RESULTADOS = {
    "baja": {"pick": "ytBaja00001", "level": "exacta", "cands": [{"yt_id": "ytBaja00001", "titulo": "t", "canal": "c", "dur": 200, "exact": True}]},
    "duda": {"pick": None, "level": "dudosa", "cands": [{"yt_id": "ytDuda00001", "titulo": "t", "canal": "c", "dur": 260, "exact": False}]},
    "nada": {"pick": None, "level": "ninguna", "cands": []},
}


class YoutubeStage(unittest.TestCase):
    def correr(self, ids, error=None, bajadas=("ytBaja00001",), alcanza=True):
        R = pipeline.Run()
        for i in ids:
            R.add(i, "", f"Tema {i}")
        review, faltan, salen, otra = [], [], [], []
        self.salen, self.otra = salen, otra

        def buscar(s, log=None, cancel=None):
            if error:
                raise youtube.SearchError(error)
            return {"sc": s, **RESULTADOS[s["id"]]}
        with mock.patch.object(youtube, "search", side_effect=buscar), mock.patch.object(youtube, "alcanzable", return_value=alcanza), \
             mock.patch.object(missing, "add", side_effect=lambda scs, *a, **k: faltan.extend(scs) or len(scs)), \
             mock.patch.object(missing, "remove", side_effect=lambda ids: salen.extend(ids) or len(ids)), \
             mock.patch.object(equivalentes, "agregar_reintentos", side_effect=otra.extend), \
             mock.patch.object(om, "load_meta", return_value={}), mock.patch.object(om, "save_meta"), \
             mock.patch.object(om, "jsave"), mock.patch.object(om, "verify_archive"), \
             mock.patch.object(om, "download_urls"), mock.patch.object(om, "archived_ids", return_value=set(bajadas)), \
             mock.patch.object(om, "C", {"cfgdir": Path(".")}):
            got = pipeline.youtube_stage(R, [{"failed": [sc(i) for i in ids]}], review)
        return R, got, review, faltan

    def test_cada_una_a_su_lugar(self):
        R, got, review, faltan = self.correr(["baja", "duda", "nada"])
        self.assertEqual([s["id"] for s, _ in got], ["baja"])
        self.assertEqual([r["sc_id"] for r in review], ["duda"])                 # por confirmar en Equivalentes
        self.assertEqual([f["id"] for f in faltan], ["nada"])                    # solo lo que no está en YouTube
        self.assertEqual(faltan[0]["playlist_folder"], "Schranz")
        self.assertIn("Por confirmar", R.tracks["duda"]["step"])
        self.assertIn("Faltantes", R.tracks["nada"]["step"])
        self.assertEqual(sorted(self.salen), ["baja", "duda"])                   # salen de Faltantes si estaban

    def test_busqueda_fallida_espera_reintentar(self):
        R, got, review, faltan = self.correr(["baja", "duda"], error="sin red")
        self.assertEqual((got, review, faltan), ([], [], []))                    # no van a Faltantes
        self.assertEqual(sorted(s["id"] for s in self.otra), ["baja", "duda"])
        self.assertIn("Reintentar", R.tracks["baja"]["step"])

    def test_sin_youtube_no_busca_una_por_una(self):
        R, got, review, faltan = self.correr(["baja", "duda"], error="no debería llegar", alcanza=False)
        self.assertEqual((got, review, faltan), ([], [], []))
        self.assertEqual(len(self.otra), 2)
        self.assertTrue(any("VPN" in n for n in R.notes))

    def test_descarga_fallida_espera_reintentar(self):
        R, got, review, faltan = self.correr(["baja"], bajadas=())
        self.assertEqual((got, faltan), ([], []))
        self.assertEqual([s["id"] for s in self.otra], ["baja"])


class ListaReintentos(unittest.TestCase):
    def test_agregar_tomar_y_pasar_a_faltantes(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d, mock.patch.object(om, "C", {"cfgdir": Path(d)}):
            equivalentes.agregar_reintentos([sc("a"), sc("b")])
            equivalentes.agregar_reintentos([sc("a")])                         # no repite
            self.assertEqual(len(equivalentes.reintentos()), 2)
            self.assertEqual(len(equivalentes.tomar_reintentos()), 2)
            self.assertEqual(equivalentes.reintentos(), [])
            equivalentes.agregar_reintentos([sc("c")])
            añadidas = []
            with mock.patch.object(missing, "add", side_effect=lambda scs, *a, **k: añadidas.extend(scs)):
                self.assertEqual(equivalentes.reintentos_a_faltantes(), 1)
            self.assertEqual([x["id"] for x in añadidas], ["c"])
            self.assertEqual(equivalentes.reintentos(), [])


class EsperanVpn(unittest.TestCase):
    def bajar(self, errores, cubiertas=()):
        """download_stage con yt-dlp simulado: `errores` = {id: [mensajes]}. -> (sesión, lista de espera)"""
        ids = list(errores)
        espera = []
        meta = {i: sc(i) for i in ids}
        session = {"name": "Lista", "track_ids": ids, "urls": [f"https://sc/{i}" for i in ids],
                   "url_ids": {f"https://sc/{i}": i for i in ids}}

        def descargar(urls, archive, workers, started, finished, **kw):
            for u in urls:
                finished(u, errores[session["url_ids"][u]], "")
        R = pipeline.Run()
        with mock.patch.object(om, "stage_list", return_value=session), mock.patch.object(om, "load_meta", return_value=meta), \
             mock.patch.object(om, "save_meta"), mock.patch.object(om, "verify_archive", return_value={"restored": [], "forgotten": []}), \
             mock.patch.object(om, "archived_ids", return_value=set()), mock.patch.object(om, "download_urls", side_effect=descargar), \
             mock.patch.object(om, "stage_failed", return_value=[v for k, v in meta.items() if k not in cubiertas]), \
             mock.patch.object(pipeline, "_inbox_file", return_value=None), \
             mock.patch.object(missing, "remove"), \
             mock.patch.object(equivalentes, "agregar_esperan_vpn", side_effect=espera.extend), \
             mock.patch("djhub.core.history.add"), mock.patch.object(om, "C", {"cfgdir": Path(".")}):
            s = pipeline.download_stage(R, "https://sc/lista", dest="Schranz")
        return R, s, espera

    def test_geo_espera_la_vpn_y_drm_va_a_youtube(self):
        R, s, espera = self.bajar({"geo": ["ERROR: not available in your country"], "drm": ["ERROR: DRM protected"],
                                   "raro": ["ERROR: algo"], "borrada": ["ERROR: This track is not available"]})
        self.assertEqual([x["id"] for x in espera], ["geo"])
        self.assertEqual(sorted(x["id"] for x in s["failed"]), ["borrada", "drm", "raro"])      # geo no va a YouTube
        self.assertEqual(R.tracks["geo"]["stage"], "vpn")
        self.assertIn("VPN", R.tracks["geo"]["step"])
        self.assertEqual(R.tracks["drm"]["stage"], "youtube")


    def test_ya_bajada_de_youtube_antes_no_queda_colgada(self):
        R, s, espera = self.bajar({"drm": ["ERROR: DRM protected"]}, cubiertas={"drm"})
        self.assertEqual(s["failed"], [])
        self.assertEqual(R.tracks["drm"]["status"], pipeline.SKIPPED)
        self.assertIn("Ya la tienes", R.tracks["drm"]["step"])


class ListaEsperanVpn(unittest.TestCase):
    def test_agregar_tomar_y_pasar_a_faltantes(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d, mock.patch.object(om, "C", {"cfgdir": Path(d)}):
            equivalentes.agregar_esperan_vpn([sc("a"), sc("b")])
            equivalentes.agregar_esperan_vpn([sc("a")])
            self.assertEqual(len(equivalentes.esperan_vpn()), 2)
            self.assertEqual(equivalentes.reintentos(), [])                      # lista aparte de la de YouTube
            self.assertEqual(len(equivalentes.tomar_esperan_vpn()), 2)
            self.assertEqual(equivalentes.esperan_vpn(), [])
            equivalentes.agregar_esperan_vpn([sc("c")])
            añadidas = []
            with mock.patch.object(missing, "add", side_effect=lambda scs, *a, **k: añadidas.extend(scs)):
                self.assertEqual(equivalentes.esperan_vpn_a_faltantes(), 1)
            self.assertEqual([x["id"] for x in añadidas], ["c"])
            self.assertEqual(equivalentes.esperan_vpn(), [])


class FuenteCaida(unittest.TestCase):
    def test_fuente_que_falla_no_se_reintenta_en_cada_consulta(self):
        llamadas = []

        def caida(q, n):
            llamadas.append(q)
            raise youtube.SearchError("sin red")
        with mock.patch.object(om, "C", {"cfg": {}}):
            with self.assertRaises(youtube.SearchError):
                youtube.search({"id": "x", "artist": "Artista", "title": "Tema (Extended Mix)", "duration": 300},
                               cfg={}, searcher=caida, music_searcher=caida)
        self.assertEqual(len(llamadas), 2)                                       # una por fuente, no una por consulta


if __name__ == "__main__":
    unittest.main()
