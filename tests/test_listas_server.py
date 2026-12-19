"""Listas en el servidor: GET /api/listas y POST /api/listas/* (helpers y servidor real en un puerto libre).

Música falsa en una carpeta temporal; `_config/listas.json` y el análisis son de prueba. Nada toca la biblioteca real.
"""
import os
os.environ.setdefault("DJHUB_SIN_AVISOS", "1")   # sin avisos reales de Windows al probar
import json
import sys
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from djhub import exporters  # noqa: E402
from djhub.core import listas  # noqa: E402
from djhub.core import organizer as om  # noqa: E402
from djhub.ui import server  # noqa: E402


class ListasServidor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        os.environ["DJHUB_DATA"] = str(base / "data")
        self.root = base / "Music"
        self.cache = {}
        for carpeta, nombre, sub in [("Techno", "Zeta - Uno", "Peak"), ("Techno", "Alfa - Dos", "Acid"),
                                     ("Acid", "Beta - Tres", "Acid"), ("Psy", "Gama - Cuatro", "Full On"),
                                     ("Psy", "Sin - Analizar", "")]:
            p = self.root / carpeta / (nombre + ".mp3")
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"x")
            if sub:
                self.cache[str(p)] = {"cues": [1], "subgenero_manual": sub}
        (base / "_config").mkdir()
        self.old_ok = server.A.config_ok
        self.pat = [mock.patch.dict(om.C, {"root": self.root, "cfgdir": base / "_config"}, clear=False),
                    mock.patch.object(om, "music_folders", lambda: ["Acid", "Psy", "Techno"]),
                    mock.patch.object(exporters, "load_cache", lambda: dict(self.cache))]
        for p in self.pat:
            p.start()
        server.A.config_ok = True
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.puerto = self.srv.server_address[1]

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        server.A.config_ok = self.old_ok
        for p in self.pat:
            p.stop()
        self.tmp.cleanup()

    def ruta(self, carpeta, nombre):
        return str(self.root / carpeta / (nombre + ".mp3"))

    def nombres(self, item):
        return [Path(p).stem for p in item["rutas"]]

    def test_listar_con_conteos(self):
        d = server.listas_estado()
        self.assertEqual({c["nombre"]: c["n"] for c in d["carpetas"]}, {"Acid": 1, "Psy": 2, "Techno": 2})
        self.assertEqual({s["nombre"]: s["n"] for s in d["subgeneros"]}, {"Acid": 2, "Full On": 1, "Peak": 1})
        self.assertEqual(d["listas"], [])

    def test_guardar_repetido_y_vista(self):
        r = server.listas_api("guardar", {"nombre": "Hard", "carpetas": ["Techno"], "subgeneros": ["Full On"]})
        self.assertTrue(r["ok"])
        self.assertEqual(r["lista"]["total"], 3)
        self.assertEqual(self.nombres(r["lista"]), ["Gama - Cuatro", "Alfa - Dos", "Zeta - Uno"])
        dup = server.listas_api("guardar", {"nombre": "hard"})
        self.assertFalse(dup["ok"])
        self.assertEqual(dup["error"], "Ya hay una lista con ese nombre")
        self.assertFalse(server.listas_api("guardar", {"nombre": " "})["ok"])
        v = server.listas_api("vista", {"carpetas": ["Acid"], "subgeneros": ["Acid"], "agregadas": [], "sacadas": []})
        self.assertEqual(v, {"ok": True, "n": 2})                      # Beta (carpeta y subgénero) + Alfa
        self.assertEqual(len(listas.cargar()), 1)                      # la vista no guarda nada

    def test_agregar_sacar_y_no_encontradas(self):
        id = server.listas_api("guardar", {"nombre": "Mix", "carpetas": ["Acid"]})["lista"]["id"]
        gama, zeta = self.ruta("Psy", "Gama - Cuatro"), self.ruta("Techno", "Zeta - Uno")
        r = server.listas_api("agregar", {"id": id, "rutas": [gama, zeta]})
        self.assertEqual((r["ok"], r["lista"]["total"]), (True, 3))
        # sacar una de la regla la deja en «sacadas»; sacar una a mano la quita de «agregadas»
        r = server.listas_api("sacar", {"id": id, "rutas": [self.ruta("Acid", "Beta - Tres"), gama]})
        self.assertEqual(self.nombres(r["lista"]), ["Zeta - Uno"])
        self.assertEqual(r["lista"]["sacadas"], [self.ruta("Acid", "Beta - Tres")])
        self.assertEqual(r["lista"]["agregadas"], [zeta])
        # una canción a mano que ya no está en disco se avisa
        Path(zeta).unlink()
        item = next(x for x in server.listas_estado()["listas"] if x["id"] == id)
        self.assertEqual((item["total"], item["no_encontradas"]), (0, [zeta]))
        self.assertFalse(server.listas_api("agregar", {"id": "nope", "rutas": [gama]})["ok"])

    def test_borrar_no_toca_musica(self):
        id = server.listas_api("guardar", {"nombre": "Temp", "carpetas": ["Techno"]})["lista"]["id"]
        self.assertTrue(server.listas_api("borrar", {"id": id})["ok"])
        self.assertFalse(server.listas_api("borrar", {"id": id})["ok"])
        self.assertEqual(len(list((self.root / "Techno").glob("*.mp3"))), 2)
        self.assertEqual(server.listas_estado()["listas"], [])

    def test_endpoints_http(self):
        def post(ruta, body):
            req = urllib.request.Request(f"http://127.0.0.1:{self.puerto}{ruta}", json.dumps(body).encode(),
                                         {"X-Token": server.TOKEN, "Content-Type": "application/json"})
            return json.loads(urllib.request.urlopen(req).read())
        r = post("/api/listas/guardar", {"nombre": "Web", "carpetas": ["Psy"]})
        self.assertTrue(r["ok"])
        req = urllib.request.Request(f"http://127.0.0.1:{self.puerto}/api/listas", headers={"X-Token": server.TOKEN})
        d = json.loads(urllib.request.urlopen(req).read())
        self.assertEqual([(x["nombre"], x["total"]) for x in d["listas"]], [("Web", 2)])

    def test_paquete_con_lista_vacia_no_exporta_todo(self):
        id = server.listas_api("guardar", {"nombre": "Vacía"})["lista"]["id"]
        r = server.share_job("paquete", {"lista": id})
        self.assertEqual(r, {"ok": False, "error": "Esa lista no tiene canciones"})


if __name__ == "__main__":
    unittest.main()
