"""Guía «DJ huh?»: versión, descarga con validaciones, servidor propio (sin token) y /api/huh. Sin salir a internet."""
import os
os.environ.setdefault("DJHUB_SIN_AVISOS", "1")
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from djhub.core import huh  # noqa: E402
from djhub.ui import server  # noqa: E402


def pagina(v, extra=""):
    meta = f'<meta name="djhuh-version" content="{v}">' if v is not None else ""
    return f"<!doctype html><html><head>{meta}</head><body>guía {v} {extra}</body></html>".encode("utf-8")


class Falso(BaseHTTPRequestHandler):
    """Servidor «GitHub» de mentira: cuerpo y código los fija la prueba."""
    cuerpo, codigo, hits, etag, ultimo_inm = b"", 200, 0, '"e1"', None

    def log_message(self, *a):
        pass

    def do_GET(self):
        type(self).hits += 1
        type(self).ultimo_inm = self.headers.get("If-None-Match")
        if type(self).ultimo_inm == type(self).etag and type(self).codigo == 200:
            self.send_response(304)
            self.end_headers()
            return
        self.send_response(type(self).codigo)
        self.send_header("ETag", type(self).etag)
        self.send_header("Content-Length", str(len(type(self).cuerpo)))
        self.end_headers()
        self.wfile.write(type(self).cuerpo)


def get(url, host=None):
    req = urllib.request.Request(url, headers={"Host": host} if host else {})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"DJHUB_DATA": str(Path(self.tmp.name) / "data")})
        self.env.start()
        os.environ.pop("DJHUB_NOUPDATE", None)
        huh._est.update(etag="", ultima=0.0)
        self.inc = Path(self.tmp.name) / "incluida.html"
        self.inc.write_bytes(pagina(100))
        self.p_inc = mock.patch.object(huh, "INCLUIDA", self.inc)
        self.p_inc.start()
        Falso.cuerpo, Falso.codigo, Falso.hits, Falso.etag, Falso.ultimo_inm = pagina(200), 200, 0, '"e1"', None
        self.fake = ThreadingHTTPServer(("127.0.0.1", 0), Falso)
        threading.Thread(target=self.fake.serve_forever, daemon=True).start()
        os.environ["DJHUB_GUIA_URL"] = f"http://127.0.0.1:{self.fake.server_address[1]}/huh.html"

    def tearDown(self):
        self.fake.shutdown()
        self.fake.server_close()
        self.p_inc.stop()
        self.env.stop()
        os.environ.pop("DJHUB_GUIA_URL", None)
        self.tmp.cleanup()

    def descargada(self):
        return huh._descargada()


class Versiones(Base):
    def test_incluida_real_tiene_version(self):
        self.p_inc.stop()
        try:
            self.assertGreater(huh.version(huh.INCLUIDA.read_bytes()), 0)
        finally:
            self.p_inc.start()

    def test_sin_meta_es_cero(self):
        self.assertEqual(huh.version(pagina(None)), 0)
        self.assertEqual(huh.version(b""), 0)

    def test_gana_la_mayor(self):
        self.descargada().write_bytes(pagina(150))
        self.assertEqual(huh.actual()[1], 150)
        self.descargada().write_bytes(pagina(50))
        self.assertEqual(huh.actual()[1], 100)

    def test_empate_gana_la_incluida(self):
        self.descargada().write_bytes(pagina(100, "otra"))
        self.assertNotIn(b"otra", huh.actual()[0])

    def test_descargada_danada_se_ignora(self):
        for malo in (b"\xff\xfe\x00basura", pagina(None), b"<meta name=\"djhuh-version\" content=\"999\">\xff"):
            self.descargada().write_bytes(malo)
            self.assertEqual(huh.actual()[1], 100)


class Revisar(Base):
    def test_guarda_mas_nueva(self):
        self.assertTrue(huh.revisar(force=True))
        self.assertEqual(huh.actual()[1], 200)
        self.assertFalse(self.descargada().with_suffix(".tmp").exists())

    def test_no_guarda_vieja_ni_igual(self):
        for v in (50, 100):
            Falso.cuerpo = pagina(v)
            self.assertFalse(huh.revisar(force=True))
        self.assertFalse(self.descargada().exists())

    def test_no_guarda_sin_meta_ni_grande_ni_404(self):
        Falso.cuerpo = pagina(None)
        self.assertFalse(huh.revisar(force=True))
        Falso.cuerpo = pagina(300, "x" * (huh.MAX_BYTES + 10))
        self.assertFalse(huh.revisar(force=True))
        Falso.cuerpo, Falso.codigo = pagina(300), 404
        self.assertFalse(huh.revisar(force=True))
        Falso.cuerpo, Falso.codigo = b"\xff\xfe" + pagina(300), 200
        self.assertFalse(huh.revisar(force=True))
        self.assertFalse(self.descargada().exists())

    def test_sin_red_no_rompe(self):
        os.environ["DJHUB_GUIA_URL"] = "http://127.0.0.1:1/huh.html"   # puerto sin nadie escuchando
        self.assertFalse(huh.revisar(force=True))

    def test_limite_de_5_min_y_force(self):
        huh.revisar()
        self.assertEqual(Falso.hits, 1)
        huh.revisar()
        self.assertEqual(Falso.hits, 1)
        huh.revisar(force=True)
        self.assertEqual(Falso.hits, 2)
        huh._est["ultima"] -= huh.CADA + 1
        huh.revisar()
        self.assertEqual(Falso.hits, 3)

    def test_etag(self):
        Falso.cuerpo = pagina(100)
        huh.revisar(force=True)
        huh.revisar(force=True)
        self.assertEqual(Falso.ultimo_inm, '"e1"')

    def test_noupdate_no_sale(self):
        os.environ["DJHUB_NOUPDATE"] = "1"
        self.assertFalse(huh.revisar(force=True))
        self.assertEqual(Falso.hits, 0)


class ServidorGuia(Base):
    def setUp(self):
        super().setUp()
        self.puerto = huh.servir(0)
        self.base = f"http://127.0.0.1:{self.puerto}"

    def test_raiz_200_con_csp(self):
        c, h, b = get(self.base + "/?app=1&v=1#x")
        self.assertEqual(c, 200)
        self.assertIn("frame-ancestors http://127.0.0.1:*", h["Content-Security-Policy"])
        self.assertIn("connect-src 'none'", h["Content-Security-Policy"])
        self.assertEqual(h["X-Content-Type-Options"], "nosniff")
        self.assertEqual(h["Referrer-Policy"], "no-referrer")
        self.assertEqual(h["Cache-Control"], "no-store")
        self.assertEqual(b, self.inc.read_bytes())

    def test_otras_rutas_404(self):
        for r in ("/api/huh", "/api/state", "/tokens.css", "/index.html"):
            self.assertEqual(get(self.base + r)[0], 404, r)

    def test_otro_host_403(self):
        self.assertEqual(get(self.base + "/", host="localhost")[0], 403)
        self.assertEqual(get(self.base + "/", host="evil.example")[0], 403)

    def test_no_contiene_el_token(self):
        self.assertNotIn(server.TOKEN.encode(), get(self.base + "/")[2])


class ApiHuh(Base):
    def setUp(self):
        super().setUp()
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        self.p = mock.patch.object(server, "HUH_PUERTO", 8766)
        self.p.start()

    def tearDown(self):
        self.p.stop()
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def llamar(self, ruta, token=True, post=False):
        h = {"X-Token": server.TOKEN} if token else {}
        req = urllib.request.Request(self.base + ruta, data=b"{}" if post else None, headers=h, method="POST" if post else "GET")
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_exige_token(self):
        self.assertEqual(self.llamar("/api/huh", token=False)[0], 403)
        self.assertEqual(self.llamar("/api/huh/revisar", token=False, post=True)[0], 403)

    def test_estado_y_revisar(self):
        c, j = self.llamar("/api/huh")
        self.assertEqual((c, j), (200, {"url": "http://127.0.0.1:8766/", "version": 100}))
        self.assertEqual(Falso.hits, 0)                       # GET no sale a la red
        c, j = self.llamar("/api/huh/revisar", post=True)
        self.assertEqual(j["version"], 200)

    def test_sin_servidor_url_vacia(self):
        with mock.patch.object(server, "HUH_PUERTO", 0):
            self.assertEqual(self.llamar("/api/huh")[1]["url"], "")


if __name__ == "__main__":
    unittest.main()
