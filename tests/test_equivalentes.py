"""Equivalentes de YouTube: regla del umbral, marca persistente y acciones de confirmar/rechazar (sin red)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from djhub.analyzer import cache as acache  # noqa: E402
from djhub.analyzer import library  # noqa: E402
from djhub.core import equivalentes, missing, youtube  # noqa: E402
from djhub.core import organizer as om  # noqa: E402

SC = {"id": "sc1", "artist": "", "artist_is_publisher": False, "title": "Foo - Bar", "duration": 200,
      "url": "https://soundcloud.com/x", "playlist": "Lista"}
# título completo, pero otro canal y 60 s de diferencia: no es exacta ni probable
FAR = [{"id": "ytFar000001", "title": "Bar", "channel": "Otro canal", "duration": 260.0}]


def search(cfg_extra=None, cands=FAR):
    cfg = {**om.DEFAULTS, **(cfg_extra or {})}
    return youtube.search(SC, cfg=cfg, searcher=lambda q, n: cands, music_searcher=None)


class Umbral(unittest.TestCase):
    def test_sobre_el_umbral_baja_con_marca(self):
        r = search({"yt_umbral": 4})
        self.assertEqual(r["pick"], "ytFar000001")
        self.assertNotEqual(r["level"], "exacta")
        mk = equivalentes.mark_for(SC, r)
        self.assertEqual((mk["yt_id"], mk["sc_title"], mk["sc_dur"]), ("ytFar000001", "Foo - Bar", 200))
        self.assertTrue(mk["nivel"] and mk["motivo"])

    def test_bajo_el_umbral_va_a_revision(self):
        r = search({"yt_umbral": 99})
        self.assertIsNone(r["pick"])
        self.assertTrue(r["cands"])
        self.assertIsNone(equivalentes.mark_for(SC, r))

    def test_exacta_entra_sin_marca(self):
        ok = [{"id": "ytOk0000001", "title": "Foo - Bar", "channel": "Foo - Topic", "duration": 200.0}]
        r = search({"yt_umbral": 99}, ok)
        self.assertEqual((r["pick"], r["level"]), ("ytOk0000001", "exacta"))
        self.assertIsNone(equivalentes.mark_for(SC, r))

    def test_sin_candidatos_ninguna(self):
        r = search(cands=[])
        self.assertEqual((r["level"], r["pick"]), ("ninguna", None))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self._env = mock.patch.dict(os.environ, {"DJHUB_DATA": str(t / "data")})
        self._env.start()
        (t / "Music" / "Techno").mkdir(parents=True)
        (t / "_config").mkdir()
        self._cfg = mock.patch.dict(om.C, {"root": t / "Music", "trash": t / "_papelera", "cfgdir": t / "_config"})
        self._cfg.start()
        self._ci = mock.patch.object(om, "collection_index")
        self._ci.start()
        self.song = t / "Music" / "Techno" / "Foo - Bar.m4a"
        self.song.write_bytes(b"x")
        self.eq = {"yt_id": "ytFar000001", "sc_artist": "Foo", "sc_title": "Bar", "sc_dur": 200, "nivel": "dudosa",
                   "motivo": "puntaje 5", "sc_id": "sc1", "sc_url": "u", "playlist": "Lista"}

    def tearDown(self):
        self._ci.stop()
        self._cfg.stop()
        self._env.stop()
        self.tmp.cleanup()


class Marca(Base):
    def test_se_escribe_sin_analisis_y_con_analisis(self):
        equivalentes.write_mark(self.song, self.eq)
        self.assertEqual(acache.load()[str(self.song)]["equivalente"]["yt_id"], "ytFar000001")
        acache.put(str(self.song), {"bpm": 150})
        equivalentes.write_mark(self.song, self.eq)
        v = acache.load()[str(self.song)]
        self.assertEqual((v["bpm"], v["equivalente"]["nivel"]), (150, "dudosa"))

    def test_sobrevive_al_reanalisis(self):
        r = {"bpm": 151, "cues": []}
        library.carry_over({"equivalente": self.eq, "bpm": 150}, r)
        self.assertEqual(r["equivalente"], self.eq)
        r2 = {"bpm": 151}
        library.carry_over({"bpm": 150}, r2)
        self.assertNotIn("equivalente", r2)


class Acciones(Base):
    def _revision(self):
        review = []
        om.queue_yt_review(review, {"sc": SC, "level": "dudosa", "cands": [
            {"yt_id": "ytFar000001", "titulo": "Bar", "canal": "Otro", "dur": 260.0, "exact": False}]})
        om.save_review(review)
        return review[0]["key"]

    def test_pendientes_lista_revision_y_bajadas(self):
        key = self._revision()
        equivalentes.write_mark(self.song, self.eq)
        p = equivalentes.pendientes_equivalentes()
        self.assertEqual([x["key"] for x in p["por_confirmar"]], [key])
        self.assertEqual(p["por_confirmar"][0]["yt_id"], "ytFar000001")
        self.assertEqual([x["path"] for x in p["bajadas"]], [str(self.song)])
        self.assertEqual(p["bajadas"][0]["yt_id"], "ytFar000001")

    def test_rechazar_pendiente_va_a_faltantes(self):
        key = self._revision()
        self.assertTrue(equivalentes.rechazar_pendiente(key))
        self.assertEqual(om.load_review(), [])
        self.assertEqual([i["id"] for i in missing.load()], ["sc1"])
        self.assertEqual(missing.load()[0]["status"], "pendiente")

    def test_confirmar_pendiente_baja_el_candidato(self):
        key = self._revision()
        from djhub.core import pipeline
        with mock.patch.object(pipeline, "apply_youtube") as ay:
            equivalentes.confirmar_pendiente(pipeline.Run("x"), key)
        self.assertEqual(ay.call_args[0][1], [{"key": key, "yt_id": "ytFar000001"}])
        self.assertIsNone(equivalentes.confirmar_pendiente(pipeline.Run("x"), "nope"))

    def test_confirmar_bajada_quita_la_marca(self):
        acache.put(str(self.song), {"bpm": 150})
        equivalentes.write_mark(self.song, self.eq)
        self.assertTrue(equivalentes.confirmar_bajada(str(self.song)))
        self.assertNotIn("equivalente", acache.load()[str(self.song)])
        self.assertFalse(equivalentes.confirmar_bajada(str(self.song)))

    def test_rechazar_bajada_papelera_y_faltantes(self):
        equivalentes.write_mark(self.song, self.eq)
        self.assertTrue(equivalentes.rechazar_bajada(str(self.song)))
        self.assertFalse(self.song.exists())
        self.assertTrue(list(Path(self.tmp.name, "_papelera").rglob("Foo - Bar.m4a")))
        self.assertEqual([i["id"] for i in missing.load()], ["sc1"])
        self.assertEqual(equivalentes.pendientes_equivalentes()["bajadas"], [])
        self.assertFalse(equivalentes.rechazar_bajada(str(self.song)))


if __name__ == "__main__":
    unittest.main()
