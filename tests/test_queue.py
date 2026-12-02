"""Cola única: Biblioteca, descargas y otros trabajos corren en serie y en orden."""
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


if __name__ == "__main__":
    unittest.main()
