"""Familias de género por padre de Discogs (Rock---Hardcore no es Electronic---Hardcore), géneros no
electrónicos, y lo aprendido de la biblioteca: lo que no se parece a nada no se manda a una carpeta."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from djhub.core import genres as G  # noqa: E402
from djhub.core import learn, links  # noqa: E402
from djhub.core import organizer as om  # noqa: E402

S = G.settings({})


def est(estilo, genero="Electronic", prob=0.8):
    return {"estilo": estilo, "genero": genero, "prob": prob}


class Familias(unittest.TestCase):
    def test_el_padre_distingue_hardcore(self):
        self.assertEqual(G.family_of_style(S, "Rock", "Hardcore"), "Rock")
        self.assertEqual(G.family_of_style(S, "Electronic", "Hardcore"), "Hardcore")
        self.assertEqual(G.family_of_style(S, "Rock", "Industrial"), "Rock")
        self.assertEqual(G.family_of_style(S, "Electronic", "Industrial"), "Hard Techno")
        self.assertEqual(G.decide([est("Hardcore", "Rock", 0.6)], "", S)["family"], "Rock")
        self.assertEqual(G.decide([est("Hardcore", "Electronic", 0.6)], "", S)["family"], "Hardcore")

    def test_sin_genero_se_busca_por_el_nombre(self):
        # análisis viejos sin el padre: como siempre
        self.assertEqual(G.family_of_style(S, None, "Hardcore"), "Hardcore")
        self.assertEqual(G.decide([{"estilo": "Hard Techno", "prob": 0.7}], "", S)["family"], "Hard Techno")

    def test_las_electronicas_de_siempre_siguen_mapeando(self):
        for fam, estilos in G.FAMILIES.items():
            for e in estilos:
                if "---" not in e:
                    self.assertEqual(G.family_of_style(S, "Electronic", e), fam, e)
                    self.assertEqual(G.family_of_style(S, None, e), fam, e)
        self.assertEqual(G.family_of_style(S, "Funk / Soul", "Disco"), "House")   # antes caía en House por su nombre

    def test_familias_nuevas(self):
        casos = [("Latin", "Reggaeton", "Reggaeton"), ("Reggae", "Dancehall", "Reggaeton"),
                 ("Reggae", "Reggae-Pop", "Reggaeton"), ("Hip Hop", "Boom Bap", "Hip Hop"),
                 ("Hip Hop", "Trap", "Hip Hop"), ("Latin", "Salsa", "Salsa"), ("Latin", "Cumbia", "Cumbia"),
                 ("Pop", "Europop", "Pop"), ("Rock", "Punk", "Rock"), ("Electronic", "Ambient", "Ambient"),
                 ("Electronic", "Drone", "Ambient"), ("Electronic", "Dark Ambient", "Ambient")]
        for g, e, f in casos:
            self.assertEqual(G.family_of_style(S, g, e), f, (g, e))
        self.assertEqual(G.family_of_style(S, "Jazz", "Swing"), "")

    def test_palabra_clave_reggaeton(self):
        d = G.decide([], "Bad Bunny - Reggaetón viejo", S)
        self.assertEqual(d["family"], "Reggaeton")

    def test_playlists_nuevas(self):
        def gen(nombre, carpetas=()):
            return links.genre_from_name(nombre, list(carpetas), list(S["families"]), S["keywords"], S["style_to_family"])
        self.assertEqual(gen("Salsa"), "Salsa")
        self.assertEqual(gen("Hip Hop 90s"), "Hip Hop")
        self.assertEqual(gen("Rock en español"), "Rock")
        self.assertEqual(gen("Mi Pop"), "Pop")
        self.assertEqual(gen("Cumbia"), "Cumbia")
        self.assertEqual(gen("Reggaeton"), "Reggaeton")
        self.assertEqual(gen("Ambient"), "Ambient")
        self.assertEqual(gen("Salsa Cubana 2026", ["Salsa Cubana"]), "Salsa Cubana")   # la carpeta que ya tienes gana
        self.assertEqual(gen("psytrance"), "Psytrance")                                # lo de siempre

    def test_la_config_manda(self):
        S2 = G.settings({"genre": {"families": {"Rock": ["Punk"]}}})
        self.assertEqual(G.family_of_style(S2, "Rock", "Punk"), "Rock")
        self.assertEqual(G.family_of_style(S2, "Rock", "Grunge"), "")


class Aprendido(unittest.TestCase):
    def _modelo(self):
        idx = {"Electronic---Trance": 0, "Electronic---Techno": 1, "Latin---Reggaeton": 2, "Rock---Hardcore": 3,
               "Electronic---Hardcore": 4, "Trance": 0, "Techno": 1, "Reggaeton": 2, "Hardcore": 4}
        feats = {"bpm": 140, "loud_db": 40, "low_ratio_db": -5, "centroid_hz": 3000, "flatness": 0.2, "perc": 0.4,
                 "full_ratio": 0.5}
        root = Path(tempfile.gettempdir()) / "lib_familias"
        cache = {}
        for i in range(20):
            cache[str(root / "Trance" / f"t{i}.m4a")] = {"genero": [est("Trance")], "features": feats}
            cache[str(root / "Techno" / f"k{i}.m4a")] = {"genero": [est("Techno")], "features": feats}
        for i in range(3):     # un artista que ya tienes en Trance, suene a lo que suene
            cache[str(root / "Trance" / f"Daddy Yankee - x{i}.m4a")] = {"genero": [est("Trance")], "features": feats}
        with mock.patch.object(learn, "_labels", return_value=(idx, 5)):
            m = learn.build(root, ["Trance", "Techno"], cache)
        return m, feats

    def test_no_se_parece_a_nada_no_hay_prediccion(self):
        m, feats = self._modelo()
        regga = [est("Reggaeton", "Latin", 0.9)]
        self.assertIsNone(learn.predict(regga, feats, m=m))
        self.assertIsNone(learn.predict(regga, feats, m=m, artist="Otro - Tema"))
        # lo que sí se parece, responde
        self.assertEqual(learn.predict([est("Trance", prob=0.9)], feats, m=m)["folder"], "Trance")

    def test_el_artista_fuerte_decide(self):
        m, feats = self._modelo()
        p = learn.predict([est("Reggaeton", "Latin", 0.9)], feats, m=m, artist="Daddy Yankee - Gasolina")
        self.assertEqual(p["folder"], "Trance")
        self.assertTrue(p["artista_fuerte"])
        self.assertEqual(sorted(p["carpetas"]), ["Techno", "Trance"])

    def test_dos_canciones_del_artista_no_bastan(self):
        m, feats = self._modelo()
        m["artists"]["otro"] = {"Trance": 2}
        self.assertIsNone(learn.predict([est("Reggaeton", "Latin", 0.9)], feats, m=m, artist="Otro - Tema"))

    def test_indice_por_genero_y_estilo(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "maest_labels.json").write_text(json.dumps(
                {"0": "Electronic---Hardcore", "1": "Rock---Hardcore", "2": "Electronic---Techno"}), "utf-8")
            with mock.patch.dict(os.environ, {"DJHUB_DATA": d}):
                idx, n = learn._labels()
        self.assertEqual(n, 3)
        self.assertNotEqual(idx["Electronic---Hardcore"], idx["Rock---Hardcore"])
        self.assertEqual(idx["Hardcore"], 0)          # el estilo solo (sin género) es el electrónico
        v_rock = learn._vec([est("Hardcore", "Rock")], idx, n)
        v_elec = learn._vec([est("Hardcore", "Electronic")], idx, n)
        v_sin = learn._vec([{"estilo": "Hardcore", "prob": 0.8}], idx, n)
        self.assertEqual(int(np.argmax(v_rock)), 1)
        self.assertEqual(int(np.argmax(v_elec)), 0)
        self.assertEqual(int(np.argmax(v_sin)), 0)


class Ruta(unittest.TestCase):
    def _route(self, **p):
        base = {"folder": "Trance", "share": 0.9, "top": [("Trance", 0.9)], "n": 50, "artista": None,
                "artista_fuerte": False, "carpetas": ["Trance", "Techno"]}
        cfg = mock.patch.dict(om.C, {"genre": S, "default_genre": {"folder": "Sin clasificar"}}, clear=False)
        with cfg, mock.patch("djhub.core.learn.predict", return_value={**base, **p}):
            return om.route("A", "B", {}, "A - B.mp3", [est("House", prob=0.8)], {"bpm": 124})

    def test_house_sin_carpeta_con_ejemplos_va_a_revision(self):
        folder, dudoso, why = self._route()
        self.assertEqual((folder, dudoso), ("House", True))
        self.assertIn("House", why)

    def test_con_carpeta_con_ejemplos_va_directo(self):
        self.assertEqual(self._route(carpetas=["Trance", "House"])[:2], ("Trance", False))

    def test_el_artista_fuerte_manda_aunque_no_haya_carpeta(self):
        self.assertEqual(self._route(artista_fuerte=True)[:2], ("Trance", False))


if __name__ == "__main__":
    unittest.main()
