"""Guía «DJ huh?»: un HTML autónomo que se actualiza solo desde GitHub (rama `guia`) sin esperar un release.

La guía puede venir de internet, así que se sirve desde su propio puerto (otro origen que la app) y nunca
conoce el token de sesión. Este módulo no importa el servidor de la app."""
from __future__ import annotations

import os
import re
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from djhub import config

URL = "https://raw.githubusercontent.com/jp-joya/dj-hub/guia/huh.html"
INCLUIDA = Path(__file__).resolve().parent.parent / "ui" / "static" / "huh.html"
MAX_BYTES = 2 * 1024 * 1024
CADA = 4 * 60          # algo menos que los 5 min de la interfaz: si fueran iguales, se saltaría vueltas por milisegundos
PUERTO = 8766

CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline' https://fonts.googleapis.com; "
       "font-src https://fonts.gstatic.com; img-src data:; connect-src 'none'; base-uri 'none'; form-action 'none'; "
       "frame-ancestors http://127.0.0.1:*")

_META = re.compile(rb'<meta\s+name=["\']djhuh-version["\']\s+content=["\'](\d{1,12})["\']', re.I)
_lock = threading.Lock()
_est = {"etag": "", "ultima": 0.0}


def _url() -> str:
    return os.environ.get("DJHUB_GUIA_URL") or URL


def _descargada() -> Path:
    return config.data_dir() / "huh.html"


def version(data: bytes) -> int:
    m = _META.search(data[:20000] if data else b"")
    return int(m.group(1)) if m else 0


def _leer(p: Path):
    try:
        b = p.read_bytes()
        if len(b) > MAX_BYTES:
            return None
        b.decode("utf-8")
        v = version(b)
        return (b, v) if v else None
    except (OSError, UnicodeDecodeError):
        return None


def actual() -> tuple[bytes, int]:
    """La guía de mayor versión entre la incluida y la descargada (si empatan, la incluida)."""
    inc = _leer(INCLUIDA) or (b"", 0)
    des = _leer(_descargada())
    if des and des[1] > inc[1]:
        return des
    return inc


def revisar(force: bool = False) -> bool:
    """Baja la guía de GitHub si es más nueva. Devuelve True si guardó una versión nueva. Nunca lanza."""
    if os.environ.get("DJHUB_NOUPDATE"):
        return False
    if not _lock.acquire(blocking=False):
        return False
    try:
        if not force and time.time() - _est["ultima"] < CADA:
            return False
        _est["ultima"] = time.time()
        headers = {"User-Agent": "dj-hub"}
        if _est["etag"]:
            headers["If-None-Match"] = _est["etag"]
        try:
            with urllib.request.urlopen(urllib.request.Request(_url(), headers=headers), timeout=6) as r:
                data = r.read(MAX_BYTES + 1)
                etag = r.headers.get("ETag") or ""
        except urllib.error.HTTPError:
            return False                                   # 304, 404…: nada que hacer
        if len(data) > MAX_BYTES:
            return False
        data.decode("utf-8")
        v = version(data)
        if not v or v <= actual()[1]:
            _est["etag"] = etag
            return False
        dest = _descargada()
        tmp = dest.with_suffix(".tmp")
        tmp.write_bytes(data)
        config.reemplazar(tmp, dest)
        _est["etag"] = etag
        return True
    except Exception:  # noqa: BLE001  (red, disco, codificación: la guía incluida siempre sirve)
        return False
    finally:
        _lock.release()


class _G(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if (self.headers.get("Host") or "").split(":")[0] != "127.0.0.1":
            return self._fin(403, b"forbidden", "text/plain")
        if self.path.split("?")[0] != "/":
            return self._fin(404, b"not found", "text/plain")
        self._fin(200, actual()[0], "text/html")

    def _fin(self, code, data, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)
        self.end_headers()
        try:
            self.wfile.write(data)
        except (ConnectionError, OSError):
            pass


def servir(puerto: int = PUERTO) -> int:
    """Levanta el servidor de la guía en 127.0.0.1 (hilo daemon) y devuelve su puerto."""
    srv = None
    for p in (puerto, 0):
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", p), _G)
            break
        except OSError:
            continue
    if srv is None:
        raise OSError("sin puerto para la guía")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv.server_address[1]
