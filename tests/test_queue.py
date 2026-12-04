"""Cola única: Biblioteca, descargas y otros trabajos corren en serie y en orden."""
import os
os.environ.setdefault("DJHUB_SIN_AVISOS", "1")   # sin avisos reales de Windows al probar
import threading
import unittest
from unittest import mock

from djhub.core import catalog, pipeline
from djhub.ui import server


class ColaUnicaTest(unittest.TestCase):
    def setUp(self):
        server.A.queue.clear()
        server.A.qworker = None
        self.orden = []

    def test_orden_y_estados(self):
        gate = threading.Event()

        def fake_process(R, paths, steps, target=None):
            gate.wait(5)               # mantiene ocupado al worker mientras se encola lo demás
            self.orden.append(("biblioteca", list(paths)))

        def fake_pipeline_run(R, urls, steps=None, dest="", pname=""):
            self.orden.append(("descarga", list(urls)))

        with mock.patch.object(catalog, "process", fake_process), \
                mock.patch.object(pipeline, "run", fake_pipeline_run):
            r1 = server.start_library({"paths": ["a.mp3", "b.mp3"], "steps": ["nombre"]})
            while server.A.queue[0]["status"] != "procesando":
                threading.Event().wait(0.01)
            r2 = server.enqueue_job("faltantes", "Faltantes: x", lambda R: self.orden.append(("faltantes", [])))
            server.enqueue(["https://x/y"], "playlist")
            self.assertTrue(r1["ok"] and r2["ok"])
            self.assertEqual(r2["position"], 1)
            # trabajo idéntico en espera se rechaza
            k = (("z",), ())
            self.assertTrue(server.enqueue_job("biblioteca", "z", lambda R: self.orden.append(("z", [])), key=k)["ok"])
            self.assertFalse(server.enqueue_job("biblioteca", "z", lambda R: None, key=k)["ok"])
            self.assertTrue(server.A.busy)
            gate.set()
            server.A.qworker.join(10)
            while server.A.queue_busy:
                server.A.qworker.join(10)
        self.assertEqual([o[0] for o in self.orden], ["biblioteca", "faltantes", "descarga", "z"])
        self.assertTrue(all(q["status"] == "lista" for q in server.A.queue), [q["status"] for q in server.A.queue])
        self.assertFalse(server.A.busy)


class PlaylistsVisiblesTest(unittest.TestCase):
    """Descarga solo lista las playlists que pegó el usuario; lo que inicia la app se ve dentro de ellas."""

    def setUp(self):
        server.A.queue.clear()
        server.A.qseq = 0

    def _item(self, kind, label, status, tracks, pname=""):
        R = pipeline.Run(label)
        for key, st in tracks:
            R.add(key, "A", key, playlist=pname or label)
            R.set(key, st)
        server.A.qseq += 1
        server.A.queue.append({"id": server.A.qseq, "urls": [], "label": label, "steps": None, "dest": "", "pname": pname,
                               "kind": kind, "fn": None, "key": None, "preset": None, "status": status,
                               "added": 0, "run": R})
        return server.A.qseq

    def test_reintento_marca_la_original_como_procesando(self):
        orig = self._item("descarga", "Mi playlist", "lista", [("a", pipeline.DONE), ("b", pipeline.ERROR)])
        self._item("reintento", "Reintento: Mi playlist", "procesando", [("b", pipeline.WORKING)], pname="Mi playlist")
        pls = server.playlist_state()
        self.assertEqual([p["id"] for p in pls], [orig])
        self.assertEqual(pls[0]["status"], "procesando")
        self.assertEqual({t["key"]: t["status"] for t in pls[0]["run"]["tracks"]},
                         {"a": pipeline.DONE, "b": pipeline.WORKING})
        self.assertEqual(len(server.queue_state()), 2)       # la cola interna no cambia

    def test_sin_original_una_entrada_por_playlist(self):
        self._item("reintentar", "Reintentar en YouTube", "procesando", [("a", pipeline.WORKING)], pname="Uno")
        R = server.A.queue[-1]["run"]
        R.add("b", "A", "b", playlist="Dos")
        R.add("c", "A", "c", playlist="Uno")
        pls = server.playlist_state()
        self.assertEqual({p["label"]: len(p["run"]["tracks"]) for p in pls}, {"Uno": 2, "Dos": 1})
        self.assertTrue(all(p["status"] == "procesando" and p["virtual"] for p in pls))

    def test_otros_trabajos_no_son_playlists(self):
        self._item("biblioteca", "3 canciones procesándose", "procesando", [("x", pipeline.WORKING)])
        self._item("sharing", "Bajar 2 canciones de Sharing", "en cola", [])
        self._item("nuevas", "Nuevas", "en cola", [])
        self.assertEqual(server.playlist_state(), [])
        d = self._item("descarga", "Pegada", "en cola", [])
        self.assertEqual([p["id"] for p in server.playlist_state()], [d])


if __name__ == "__main__":
    unittest.main()
