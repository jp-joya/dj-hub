"""BPM según el género: el grid prefiere ~145 y marca reggaeton de 90 como 180; con el rango de su familia se
pliega. La electrónica no cambia. Lo editado a mano y la tonalidad de VirtualDJ se respetan."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJHUB_SIN_AVISOS", "1")

from djhub.analyzer import cache as acache  # noqa: E402
from djhub.analyzer import library, structure, vdj  # noqa: E402
from djhub.core import catalog, pipeline  # noqa: E402
from djhub.core import genres as G  # noqa: E402
from djhub.core import organizer as om  # noqa: E402

S = G.settings({})
SR = 22050
REGGAETON, HIPHOP = G.RANGOS_BPM["Reggaeton"], G.RANGOS_BPM["Hip Hop"]
# semicorcheas 0-15: (bombo, caja)
PATRONES = {"dembow": ([0, 4, 8, 12], [3, 6, 11, 14]), "hiphop": ([0, 7, 10], [4, 12]),
            "house": ([0, 4, 8, 12], [4, 12])}


def ritmo(bpm, patron, dur=110, semilla=0):
    """Audio sintético: bombo + caja + hats (el ruido cambia en cada golpe), con un hueco de 8 compases sin bombo."""
    rng = np.random.default_rng(semilla)

    def kick():
        t = np.arange(int(.22 * SR)) / SR
        return np.sin(2 * np.pi * (50 * t + 25 * (1 - np.exp(-t * 30)) / 10)) * np.exp(-t * 14)

    def snare():
        t = np.arange(int(.12 * SR)) / SR
        return .5 * rng.normal(size=t.size) * np.exp(-t * 30)

    def hat():
        t = np.arange(int(.04 * SR)) / SR
        return .12 * np.diff(rng.normal(size=t.size), prepend=0) * np.exp(-t * 90)
    bombo, caja = PATRONES[patron]
    y = np.zeros(int((dur + 15) * SR))
    t, bars = .3, int(dur / (240 / bpm))
    for b in range(bars):
        q = 60 / bpm / 4
        lleno = not (bars // 3 <= b < bars // 3 + 8)
        for i in range(16):
            for toca, f in ((lleno and i in bombo, kick), (i in caja, snare), (i % 2 == 0, hat)):
                if toca:
                    w = f()
                    a = int((t + i * q) * SR)
                    y[a:a + w.size] += w[:y.size - a]
        t += 16 * q
    return (y / np.abs(y).max() * .8).astype(np.float32)


class Familia(unittest.TestCase):
    def test_por_carpeta(self):
        self.assertEqual(G.tempo_family("Reggaeton", None, S), "Reggaeton")
        # una carpeta electrónica nunca es lenta, digan lo que digan los estilos
        hh = [{"estilo": "Boom Bap", "genero": "Hip Hop", "prob": 0.9}]
        self.assertEqual(G.tempo_family("Techno", hh, S), "Techno")
        self.assertNotIn("Techno", G.RANGOS_BPM)

    def test_por_estilos_si_no_hay_carpeta_de_genero(self):
        hh = [{"estilo": "Boom Bap", "genero": "Hip Hop", "prob": 0.6}]
        for c in ("", "Sin clasificar", None):
            self.assertEqual(G.tempo_family(c, hh, S), "Hip Hop")

    def test_el_trap_no_cuenta(self):
        trap = [{"estilo": "Trap", "genero": "Hip Hop", "prob": 0.9}]
        self.assertEqual(G.tempo_family("", trap, S), "")
        mezcla = trap + [{"estilo": "Boom Bap", "genero": "Hip Hop", "prob": 0.1}]
        self.assertEqual(G.tempo_family("", mezcla, S), "")      # lo poco que queda no llega al mínimo

    def test_gana_la_familia_con_mas_probabilidad(self):
        st = [{"estilo": "Reggaeton", "genero": "Latin", "prob": 0.5}, {"estilo": "Techno", "genero": "Electronic", "prob": 0.6}]
        self.assertEqual(G.tempo_family("", st, S), "Techno")

    def test_dudoso_sin_rango(self):
        self.assertTrue(G.tempo_dudoso("Salsa", 100))
        self.assertTrue(G.tempo_dudoso("Ambient", 100))
        self.assertTrue(G.tempo_dudoso("Pop", 150))
        self.assertTrue(G.tempo_dudoso("Rock", 140))
        self.assertFalse(G.tempo_dudoso("Pop", 120))
        self.assertFalse(G.tempo_dudoso("Techno", 150))


class Pendiente(unittest.TestCase):
    V = {"bpm": 180, "genero": [{"estilo": "Reggaeton", "genero": "Latin", "prob": 0.8}]}

    def test_fuera_de_rango_sin_revisar(self):
        self.assertTrue(G.tempo_pendiente(self.V, "", S))
        self.assertTrue(G.tempo_pendiente(self.V, "Reggaeton", S))

    def test_no_en_bucle(self):
        self.assertFalse(G.tempo_pendiente({**self.V, "tempo_revisado": "Reggaeton"}, "", S))

    def test_dentro_de_rango_tambien_se_revisa(self):
        self.assertTrue(G.tempo_pendiente({**self.V, "bpm": 95}, "", S))

    def test_bpm_manual_no_se_toca(self):
        self.assertFalse(G.tempo_pendiente({**self.V, "manual": {"bpm": True}}, "", S))

    def test_electronica_no_cambia(self):
        self.assertFalse(G.tempo_pendiente(self.V, "Techno", S))
        self.assertFalse(G.tempo_pendiente({"bpm": 180, "genero": [{"estilo": "Techno", "genero": "Electronic", "prob": 0.9}]}, "", S))
        self.assertFalse(G.tempo_pendiente(None, "", S))

    def test_cambia_la_familia_se_revisa_otra_vez(self):
        v = {**self.V, "tempo_revisado": "Hip Hop"}
        self.assertTrue(G.tempo_pendiente(v, "Reggaeton", S))


class Estructura(unittest.TestCase):
    def _comprobar(self, patron, bpms, rango, semillas=(0, 1), dur=100):
        fallos = []
        for b in bpms:
            for sem in semillas:
                r = structure.analyze(ritmo(b, patron, dur, sem), rango=rango)
                if abs(r["bpm"] - b) > 1 or abs(60.0 / r["grid"]["periodo"] - b) > 1:
                    fallos.append((b, sem, r["bpm"], round(60.0 / r["grid"]["periodo"], 2)))
        self.assertEqual(fallos, [])

    def test_dembow(self):
        self._comprobar("dembow", (80, 88, 90, 95, 100, 105, 120), REGGAETON)

    def test_hiphop(self):
        self._comprobar("hiphop", (70, 80, 85, 92, 100), HIPHOP)

    def test_sin_rango_es_como_hoy(self):
        for b, patron in ((90, "dembow"), (85, "hiphop"), (124, "house")):
            y = ritmo(b, patron, 100)
            a, c = structure.analyze(y), structure.analyze(y, rango=None)
            self.assertEqual(a, c)
            self.assertFalse(a["bpm_dudoso"])
        self.assertGreater(structure.analyze(ritmo(90, "dembow", 100))["bpm"], 150)   # el defecto que se corrige

    def test_con_grid_externo(self):
        y = ritmo(90, "dembow", 100)
        r = structure.analyze(y, grid=(60.0 / 180, 0.3), rango=REGGAETON)     # VirtualDJ con el doble
        self.assertAlmostEqual(r["bpm"], 90, delta=1)
        self.assertEqual(r["grid"]["fuente"], "propio")
        r = structure.analyze(y, grid=(60.0 / 90, 0.3), rango=REGGAETON)      # VirtualDJ ya acertó: se respeta
        self.assertEqual(r["grid"]["fuente"], "externo")
        self.assertAlmostEqual(r["bpm"], 90, delta=1)

    def test_ritmo_sin_estructura_es_dudoso(self):
        y = np.random.default_rng(0).normal(size=100 * SR).astype(np.float32) * 0.1
        self.assertTrue(structure.analyze(y, rango=REGGAETON)["bpm_dudoso"])


class AjustarTempo(unittest.TestCase):
    def _r(self, bpm, **extra):
        return {"bpm": bpm, "genero": [{"estilo": "Reggaeton", "genero": "Latin", "prob": 0.8}],
                "key": {"key": "Am"}, "cues": [], **extra}

    def test_reanaliza_con_el_rango_y_conserva_genero_y_key(self):
        llamadas = []

        def rehacer(rango):
            llamadas.append(rango)
            return {"bpm": 90.0, "cues": [{"slot": 1}], "bpm_dudoso": False}
        r = library.ajustar_tempo(self._r(180), "", S, rehacer)
        self.assertEqual(llamadas, [REGGAETON])
        self.assertEqual(r["bpm"], 90.0)
        self.assertEqual(r["tempo_revisado"], "Reggaeton")
        self.assertEqual(r["key"], {"key": "Am"})
        self.assertTrue(r["genero"])
        self.assertFalse(G.tempo_pendiente(r, "", S))

    def test_dentro_del_rango_tambien_reanaliza(self):
        r = library.ajustar_tempo(self._r(126.7), "", S, lambda rg: {"bpm": 95.0, "cues": []})
        self.assertEqual(r["bpm"], 95.0)
        self.assertEqual(r["tempo_revisado"], "Reggaeton")

    def test_bpm_manual_no_se_reanaliza(self):
        v = self._r(180, manual={"bpm": True})
        r = library.ajustar_tempo(v, "", S, lambda rg: self.fail("no debía reanalizar"))
        self.assertEqual(r["bpm"], 180)

    def test_electronica_no_se_toca(self):
        r = library.ajustar_tempo(self._r(180), "Techno", S, lambda rg: self.fail("no debía reanalizar"))
        self.assertEqual(r["bpm"], 180)
        self.assertNotIn("tempo_revisado", r)
        self.assertNotIn("bpm_dudoso", r)

    def test_si_falla_el_reanalisis_se_queda_el_bpm_dudoso(self):
        def rehacer(rango):
            raise RuntimeError("x")
        r = library.ajustar_tempo(self._r(180), "", S, rehacer)
        self.assertEqual(r["bpm"], 180)
        self.assertTrue(r["bpm_dudoso"])
        self.assertNotIn("tempo_revisado", r)

    def test_familias_sin_rango_solo_se_marcan(self):
        salsa = {"bpm": 100, "genero": [{"estilo": "Salsa", "genero": "Latin", "prob": 0.8}]}
        self.assertTrue(library.ajustar_tempo(salsa, "", S, None)["bpm_dudoso"])
        pop = {"bpm": 150, "genero": [{"estilo": "Europop", "genero": "Pop", "prob": 0.8}]}
        self.assertTrue(library.ajustar_tempo(dict(pop), "", S, None)["bpm_dudoso"])
        self.assertNotIn("bpm_dudoso", library.ajustar_tempo({**pop, "bpm": 120}, "", S, None))

    def test_carpeta_de_primer_nivel(self):
        m = Path("M")
        self.assertEqual(library.top_folder(m / "Reggaeton" / "sub" / "a.mp3", m), "Reggaeton")
        self.assertEqual(library.top_folder(m / "a.mp3", m), "")


class ConservaLoManual(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["DJHUB_DATA"] = os.path.join(self.tmp.name, "data")
        self.root = Path(self.tmp.name, "Music")
        (self.root / "Reggaeton").mkdir(parents=True)
        self.cfg = mock.patch.dict(om.C, {"root": self.root, "raw": {}, "genre": S,
                                          "default_genre": {"folder": "Sin clasificar"}}, clear=False)
        self.cfg.start()
        self.patches = [mock.patch.object(om, n, **kw) for n, kw in {
            "read_info": {"return_value": {"title": "", "duration": 1}}, "load_review": {"return_value": []},
            "save_review": {}, "collection_index": {}}.items()]
        self.patches += [mock.patch.object(pipeline, "notify_done"), mock.patch.object(pipeline, "compartir_auto")]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.cfg.stop()
        os.environ.pop("DJHUB_DATA", None)
        self.tmp.cleanup()

    V = {"version": 2, "size": 1, "bpm": 180, "cues": [], "genero": [{"estilo": "Reggaeton", "genero": "Latin", "prob": 0.8}]}

    def _reanalizar(self, v):
        p = self.root / "Reggaeton" / "A - uno.mp3"
        p.write_bytes(b"x")
        analyzer = mock.MagicMock()
        guardado = {}
        analyzer.finish.return_value = {"bpm": 90.0, "cues": [{"slot": 1, "nombre": "Auto", "pos": 1.0}],
                                        "genero": self.V["genero"], "tempo_revisado": "Reggaeton",
                                        "features": {"bpm": 90.0}}
        analyzer.store.side_effect = lambda path, r: guardado.update(r)
        R = pipeline.Run("t")
        with mock.patch.object(catalog, "_cache", return_value={str(p): v}), \
                mock.patch("djhub.analyzer.track.Analyzer", return_value=analyzer):
            catalog.process(R, [str(p)], ["analisis"])
        return analyzer, guardado

    def test_lo_pendiente_se_reanaliza_con_la_carpeta(self):
        analyzer, guardado = self._reanalizar(dict(self.V))
        analyzer.submit.assert_called_once()
        self.assertEqual(analyzer.finish.call_args.args[2], "Reggaeton")
        self.assertEqual(guardado["bpm"], 90.0)

    def test_con_bpm_manual_no_esta_pendiente(self):
        analyzer, guardado = self._reanalizar({**self.V, "manual": {"bpm": True}})
        self.assertFalse(analyzer.submit.called)

    def test_lo_manual_sobrevive_al_reanalisis(self):
        manual = {"bpm": True, "tags": True, "cues": True}
        v = {**self.V, "manual": manual, "tags": ["peak"], "carpeta_ok": "Reggaeton", "compartida": True,
             "escrito_vdj": {"cues": [[1, 2.0]]}, "cues": [{"slot": 1, "nombre": "Mio", "pos": 5.0}]}
        del v["genero"]                  # reanálisis por otro motivo (falta el género)
        analyzer, guardado = self._reanalizar(v)
        analyzer.submit.assert_called_once()
        self.assertEqual(guardado["bpm"], 180)                       # el bpm manual queda
        self.assertEqual(guardado["tags"], ["peak"])
        self.assertEqual(guardado["carpeta_ok"], "Reggaeton")
        self.assertTrue(guardado["compartida"])
        self.assertEqual(guardado["cues"][0]["nombre"], "Mio")
        self.assertEqual(guardado["manual"], manual)
        self.assertEqual(guardado["escrito_vdj"], v["escrito_vdj"])


class VirtualDJ(unittest.TestCase):
    XML = """<?xml version="1.0" encoding="UTF-8"?>
<VirtualDJ_Database Version="2026">
 <Song FilePath="{a}" FileSize="1">
  <Tags Bpm="0.500000" Key="C" />
  <Scan Version="801" Bpm="0.500000" Phase="0.1" Key="C" />
 </Song>
 <Song FilePath="{b}" FileSize="1">
  <Tags Bpm="0.500000" Key="C" />
  <Scan Version="801" Bpm="0.500000" Phase="0.1" Key="C" />
 </Song>
 <Song FilePath="{c}" FileSize="1">
  <Tags Bpm="0.500000" Key="C" />
  <Scan Version="801" Bpm="0.500000" Phase="0.1" Key="C" />
 </Song>
</VirtualDJ_Database>
"""

    def test_set_tempo_key_solo_key(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, "database.xml")
            p.write_text(self.XML.format(a=r"D:\M\a.mp3", b="x", c="y"), "utf-8")
            db = vdj.VdjDatabase(p)
            self.assertTrue(db.set_tempo_key(r"D:\M\a.mp3", 150.0, 0.25, "Am", solo_key=True))
            s = db.song(r"D:\M\a.mp3")
            self.assertEqual((s.find("Tags").get("Bpm"), s.find("Tags").get("Key")), ("0.500000", "Am"))
            self.assertEqual((s.find("Scan").get("Bpm"), s.find("Scan").get("Phase"), s.find("Scan").get("Key")),
                             ("0.500000", "0.1", "Am"))
            self.assertFalse(db.set_tempo_key(r"D:\M\a.mp3", None, key="Am", solo_key=True))   # ya estaba
            self.assertFalse(db.set_tempo_key(r"D:\M\a.mp3", None))                              # sin BPM y sin solo_key

    def test_el_bpm_dudoso_no_llega_a_virtualdj_pero_la_key_si(self):
        with tempfile.TemporaryDirectory() as d:
            music = Path(d, "Music", "Reggaeton")
            music.mkdir(parents=True)
            canciones = {}
            for n in ("dudosa", "firme", "manual"):
                f = music / f"A - {n}.mp3"
                f.write_bytes(b"x")
                canciones[n] = f
            db_path = Path(d, "database.xml")
            db_path.write_text(self.XML.format(a=canciones["dudosa"], b=canciones["firme"], c=canciones["manual"]), "utf-8")
            feats = {"bpm": 100, "loud_db": 40, "low_ratio_db": -5, "centroid_hz": 3000, "flatness": 0.2,
                     "perc": 0.4, "full_ratio": 0.5}

            def entrada(bpm, **extra):
                return {"version": library.ANALYSIS_VERSION, "size": 1, "mtime": 0, "bpm": bpm, "duracion": 100,
                        "features": feats, "cues": [], "grid": {"periodo": 60.0 / bpm, "anchor": 0.2},
                        "key": {"key": "Am", "camelot": "8A"}, "genero": [], **extra}
            env = {"DJHUB_DATA": os.path.join(d, "data"), "DJHUB_CONFIG": os.path.join(d, "config.json")}
            with mock.patch.dict(os.environ, env):
                Path(d, "config.json").write_text("{}", "utf-8")
                acache.merge({str(canciones["dudosa"]): entrada(100, bpm_dudoso=True),
                              str(canciones["firme"]): entrada(100),
                              str(canciones["manual"]): entrada(100, bpm_dudoso=True, manual={"bpm": True})})
                with mock.patch.object(vdj, "virtualdj_running", return_value=False), \
                        mock.patch.object(acache, "relink", return_value=0):
                    rc = library.main(["--musica", str(Path(d, "Music")), "--vdj", str(db_path), "--solo-escribir",
                                       "--sobrescribir-bpm-key", "--sin-genero"])
            self.assertEqual(rc, 0)
            db = vdj.VdjDatabase(db_path)
            tag = lambda n: db.song(str(canciones[n])).find("Tags")   # noqa: E731
            self.assertEqual((tag("dudosa").get("Bpm"), tag("dudosa").get("Key")), ("0.500000", "Am"))   # BPM intacto, key sí
            self.assertEqual((tag("firme").get("Bpm"), tag("firme").get("Key")), ("0.600000", "Am"))
            self.assertEqual(tag("manual").get("Bpm"), "0.600000")      # el BPM lo escribiste tú: va


if __name__ == "__main__":
    unittest.main()
