"""Cliente y almacenamiento de Google Drive, sobre un Drive falso en memoria (sin red)."""
import os
os.environ["DJHUB_SIN_AVISOS"] = "1"

import json
import re
import tempfile
import threading
import unittest
import urllib.parse
import urllib.request
import urllib.error
from pathlib import Path

from djhub.sharing import drive
from djhub.sharing.drive import DriveClient, DriveStorage
from djhub.sharing.storage import AccesoDenegado, StorageError

SECRETO = "SECRETO-CLIENTE-123"
REFRESH = "REFRESH-TOKEN-XYZ"
KB256 = 256 << 10


class FakeDrive:
    """Subconjunto de Drive v3 y del endpoint de tokens."""

    def __init__(self, pagina=1000):
        self._lock = threading.RLock()
        self.files = {}                 # id -> dict(name, parent, mime, data, modified, created)
        self.perms = {}                 # file_id -> [perm]
        self.sesiones = {}              # url -> dict(id|None, name, parent, data bytearray, total)
        self.n = 0
        self.root = self._nuevo("raiz", None, drive.MIME_CARPETA)
        self.pagina = pagina
        self.tokens_vigentes = set()
        self.refrescos = 0
        self.fallos = []                # cola de (status, body) a devolver antes de atender
        self.log = []
        self.revocado = False
        self.ignorar_range = False      # simula un servidor que devuelve 200 completo ignorando Range

    def _nuevo(self, name, parent, mime, data=b""):
        self.n += 1
        fid = f"id{self.n}"
        self.files[fid] = {"name": name, "parent": parent, "mime": mime, "data": bytes(data),
                           "modified": f"{self.n:012d}", "created": f"{self.n:012d}"}
        return fid

    def _tocar(self, fid):
        self.n += 1
        self.files[fid]["modified"] = f"{self.n:012d}"

    def _meta(self, fid):
        f = self.files[fid]
        return {"id": fid, "name": f["name"], "mimeType": f["mime"], "size": str(len(f["data"])),
                "modifiedTime": f["modified"], "createdTime": f["created"]}

    @staticmethod
    def _r(status, obj=None, headers=None):
        body = json.dumps(obj).encode() if obj is not None else b""
        return status, dict(headers or {}), body

    def _err(self, status, reason=""):
        return self._r(status, {"error": {"code": status, "errors": [{"reason": reason}]}})

    def __call__(self, method, url, headers, body):
        with self._lock:
            return self._atender(method, url, headers, body)

    def _atender(self, method, url, headers, body):
        self.log.append((method, url))
        u = urllib.parse.urlparse(url)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        if url.startswith(drive.TOKEN_URL):
            return self._token(urllib.parse.parse_qs((body or b"").decode()))
        if self.fallos:
            st, reason = self.fallos.pop(0)
            return self._err(st, reason)
        auth = (headers or {}).get("Authorization", "")
        if auth.removeprefix("Bearer ") not in self.tokens_vigentes:
            return self._err(401, "authError")
        if self.revocado:
            return self._err(403, "forbidden")
        p = u.path
        if p.startswith("/upload/session/"):
            return self._sesion(method, url, headers, body)
        if p.startswith("/upload/drive/v3/files"):
            return self._abrir_subida(method, p, q, headers, body)
        if p == "/drive/v3/about":
            return self._r(200, {"user": {"emailAddress": "ana@example.com", "displayName": "Ana"},
                                 "storageQuota": {"usage": "10", "limit": "100"}})
        if p == "/drive/v3/files" and method == "GET":
            return self._listar(q)
        if p == "/drive/v3/files" and method == "POST":
            d = json.loads(body)
            fid = self._nuevo(d["name"], d["parents"][0], d.get("mimeType", ""))
            return self._r(200, self._meta(fid))
        m = re.fullmatch(r"/drive/v3/files/([^/]+)(/permissions(?:/([^/]+))?)?", p)
        if not m:
            return self._err(404, "notFound")
        fid, sub, pid = m.group(1), m.group(2), m.group(3)
        if fid not in self.files:
            return self._err(404, "notFound")
        if sub:
            lst = self.perms.setdefault(fid, [])
            if method == "GET":
                return self._r(200, {"permissions": lst})
            if method == "POST":
                d = json.loads(body)
                perm = {"id": f"p{len(lst) + 1}{d['role']}", "type": d["type"], "role": d["role"],
                        "emailAddress": d["emailAddress"], "_notif": q.get("sendNotificationEmail")}
                lst.append(perm)
                return self._r(200, perm)
            if method == "DELETE":
                self.perms[fid] = [x for x in lst if x["id"] != pid]
                return self._r(204)
        if method == "DELETE":
            del self.files[fid]
            return self._r(204)
        if q.get("alt") == "media":
            data = self.files[fid]["data"]
            rng = re.fullmatch(r"bytes=(\d+)-(\d+)", (headers or {}).get("Range", ""))
            if rng and not self.ignorar_range:
                a, b = int(rng.group(1)), int(rng.group(2))
                return 206, {}, data[a:b + 1]
            return 200, {}, data
        return self._r(200, self._meta(fid))

    def _token(self, form):
        if form.get("grant_type") == ["refresh_token"]:
            if form.get("refresh_token") != [REFRESH] or form.get("client_secret") != [SECRETO]:
                return self._r(400, {"error": "invalid_grant"})
            self.refrescos += 1
            tok = f"tok{self.refrescos}"
            self.tokens_vigentes = {tok}
            return self._r(200, {"access_token": tok, "expires_in": 3600})
        self.ultimo_intercambio = form
        return self._r(200, {"access_token": "t0", "refresh_token": REFRESH, "expires_in": 3600})

    def _listar(self, q):
        qs = q["q"]
        padre = re.search(r"'((?:[^'\\]|\\.)*)' in parents", qs).group(1)
        nombre = re.search(r"name = '((?:[^'\\]|\\.)*)'", qs)
        res = [i for i, f in self.files.items() if f["parent"] == padre]
        if nombre:
            n = re.sub(r"\\(.)", r"\1", nombre.group(1))
            res = [i for i in res if self.files[i]["name"] == n]
        if f"mimeType = '{drive.MIME_CARPETA}'" in qs:
            res = [i for i in res if self.files[i]["mime"] == drive.MIME_CARPETA]
        if f"mimeType != '{drive.MIME_CARPETA}'" in qs:
            res = [i for i in res if self.files[i]["mime"] != drive.MIME_CARPETA]
        res.sort(key=lambda i: self.files[i]["modified"], reverse=True)
        ini = int(q.get("pageToken") or 0)
        pag = res[ini:ini + self.pagina]
        out = {"files": [self._meta(i) for i in pag]}
        if ini + self.pagina < len(res):
            out["nextPageToken"] = str(ini + self.pagina)
        return self._r(200, out)

    @staticmethod
    def _parse_multipart(headers, body):
        ct = next((v for k, v in (headers or {}).items() if k.lower() == "content-type"), "")
        m = re.search(r"boundary=([^\s;]+)", ct)
        assert m, f"falta boundary en {ct!r}"
        bnd = b"--" + m.group(1).encode("ascii")
        partes = [p for p in body.split(bnd) if p and not p.startswith(b"--")]
        assert len(partes) == 2
        _, meta_raw = partes[0].split(b"\r\n\r\n", 1)
        _, datos_raw = partes[1].split(b"\r\n\r\n", 1)
        if datos_raw.endswith(b"\r\n"):
            datos_raw = datos_raw[:-2]
        return json.loads(meta_raw.strip()), datos_raw

    def _abrir_subida(self, method, path, q, headers, body):
        ut = q.get("uploadType")
        if ut == "multipart":
            d, datos = self._parse_multipart(headers, body)
            fid = self._nuevo(d["name"], d["parents"][0], "application/octet-stream", datos)
            return self._r(200, self._meta(fid))
        if ut == "media" and method == "PATCH":
            fid = path.rsplit("/", 1)[-1]
            if fid not in self.files:
                return self._err(404, "notFound")
            self.files[fid]["data"] = bytes(body or b"")
            self._tocar(fid)
            return self._r(200, self._meta(fid))
        d = json.loads(body)
        mid = path.rsplit("/", 1)[-1] if method == "PATCH" else None
        url = f"https://www.googleapis.com/upload/session/{len(self.sesiones) + 1}"
        self.sesiones[url] = {"id": mid, "name": d.get("name"), "parent": (d.get("parents") or [None])[0],
                              "data": bytearray(), "total": int(headers["X-Upload-Content-Length"])}
        return 200, {"Location": url}, b""

    def _sesion(self, method, url, headers, body):
        s = self.sesiones[url]
        cr = headers["Content-Range"]
        m = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", cr)
        if cr == "bytes */0":
            ini, fin = 0, -1
        else:
            ini, fin = int(m.group(1)), int(m.group(2))
            assert ini == len(s["data"]), "trozo fuera de orden"
            assert len(body) == fin - ini + 1
            if fin + 1 < s["total"]:
                assert len(body) % KB256 == 0, "los trozos intermedios deben ser múltiplo de 256 KiB"
        s["data"] += body
        if len(s["data"]) < s["total"]:
            return 308, {"Range": f"bytes=0-{len(s['data']) - 1}"}, b""
        if s["id"]:
            self.files[s["id"]]["data"] = bytes(s["data"])
            self._tocar(s["id"])
            fid = s["id"]
        else:
            fid = self._nuevo(s["name"], s["parent"], "application/octet-stream", s["data"])
        return self._r(200, self._meta(fid))


def hacer(fake, **kw):
    c = DriveClient("cid", SECRETO, REFRESH, transport=fake, sleep=lambda s: None, **kw)
    return c, DriveStorage(c, fake.root)


class TestDriveStorage(unittest.TestCase):
    def setUp(self):
        self.fake = FakeDrive()
        self.client, self.st = hacer(self.fake, trozo=KB256)
        self.tmp = Path(tempfile.mkdtemp())

    def test_ida_y_vuelta_archivo_grande(self):
        datos = os.urandom(KB256 * 2 + 12345)
        src = self.tmp / "a.bin"
        src.write_bytes(datos)
        avance = []
        self.st.put_file("canciones/abc.m4a", src, avance.append)
        self.assertEqual(sum(avance), len(datos))
        self.assertTrue(self.st.exists("canciones/abc.m4a"))
        dst = self.tmp / "salida" / "b.bin"
        bajado = []
        self.st.get_file("canciones/abc.m4a", dst, bajado.append)
        self.assertEqual(dst.read_bytes(), datos)
        self.assertEqual(sum(bajado), len(datos))
        self.assertFalse(list(dst.parent.glob("*.part")))

    def test_archivo_vacio(self):
        src = self.tmp / "v.bin"
        src.write_bytes(b"")
        self.st.put_file("x/v.bin", src)
        dst = self.tmp / "v2.bin"
        self.st.get_file("x/v.bin", dst)
        self.assertEqual(dst.read_bytes(), b"")

    def test_json(self):
        self.assertIsNone(self.st.get_json("usuarios/ana/descartadas.json"))
        self.st.put_json("usuarios/ana/descartadas.json", {"a": "ñandú", "n": [1, 2]})
        self.assertEqual(self.st.get_json("usuarios/ana/descartadas.json"), {"a": "ñandú", "n": [1, 2]})

    def test_reemplaza_en_vez_de_duplicar(self):
        self.st.put_json("a/b.json", {"v": 1})
        self.st.put_json("a/b.json", {"v": 2})
        self.assertEqual(self.st.get_json("a/b.json"), {"v": 2})
        nombres = [f["name"] for f in self.fake.files.values() if f["name"] == "b.json"]
        self.assertEqual(len(nombres), 1)
        carpetas = [f for f in self.fake.files.values() if f["name"] == "a"]
        self.assertEqual(len(carpetas), 1)

    def test_duplicados_existentes_usa_el_mas_reciente(self):
        a = self.fake._nuevo("d", self.fake.root, drive.MIME_CARPETA)
        self.fake._nuevo("x.json", a, "application/json", b'{"v": "viejo"}')
        self.fake._nuevo("x.json", a, "application/json", b'{"v": "nuevo"}')
        self.assertEqual(self.st.get_json("d/x.json"), {"v": "nuevo"})
        self.assertEqual(len(self.st.list("d/")), 1)

    def test_list_prefijo_recursivo_y_paginacion(self):
        self.fake.pagina = 2
        for i in range(5):
            self.st.put_json(f"canciones/{i}.json", {"i": i})
        self.st.put_json("usuarios/ana/o.json", {})
        self.st.put_json("usuarios/ana/sub/p.json", {})
        self.st.put_json("usuarios/beto/o.json", {})
        self.assertEqual([x["key"] for x in self.st.list("canciones/")], [f"canciones/{i}.json" for i in range(5)])
        self.assertEqual([x["key"] for x in self.st.list("usuarios/ana/")],
                         ["usuarios/ana/o.json", "usuarios/ana/sub/p.json"])
        self.assertEqual(len(self.st.list("")), 8)
        self.assertEqual([x["key"] for x in self.st.list("canciones/3")], ["canciones/3.json"])
        self.assertEqual(self.st.list("no/existe/"), [])
        self.assertTrue(all(x["size"] > 0 for x in self.st.list("canciones/")))

    def test_delete(self):
        self.st.put_json("a/b.json", {})
        self.st.delete("a/b.json")
        self.assertFalse(self.st.exists("a/b.json"))
        self.st.delete("a/b.json")          # ya no existe: no falla
        self.assertTrue(any(f["name"] == "a" for f in self.fake.files.values()))

    def test_get_file_inexistente(self):
        with self.assertRaises(StorageError):
            self.st.get_file("no/esta.bin", self.tmp / "x")

    def test_refresco_de_token_ante_401(self):
        self.st.put_json("a.json", {"v": 1})
        self.assertEqual(self.fake.refrescos, 1)
        self.fake.tokens_vigentes = {"otro"}        # el servidor invalida el token
        self.assertEqual(self.st.get_json("a.json"), {"v": 1})
        self.assertEqual(self.fake.refrescos, 2)

    def test_refresco_por_vencimiento(self):
        t = [1000.0]
        c = DriveClient("cid", SECRETO, REFRESH, transport=self.fake, sleep=lambda s: None, clock=lambda: t[0])
        c.about()
        c.about()
        self.assertEqual(self.fake.refrescos, 1)
        t[0] += 4000
        c.about()
        self.assertEqual(self.fake.refrescos, 2)

    def test_403_es_acceso_denegado(self):
        self.fake.revocado = True
        with self.assertRaises(AccesoDenegado):
            self.st.get_json("a.json")
        with self.assertRaises(AccesoDenegado):
            self.st.put_json("a.json", {})

    def test_limite_se_reintenta_y_luego_falla_con_mensaje(self):
        self.fake.fallos = [(403, "rateLimitExceeded"), (429, ""), (503, "")]
        self.st.put_json("a.json", {"v": 1})
        self.assertEqual(self.fake.fallos, [])
        self.fake.fallos = [(403, "dailyLimitExceeded")] * 10
        with self.assertRaises(StorageError) as cm:
            self.st.get_json("a.json")
        self.assertNotIsInstance(cm.exception, AccesoDenegado)
        self.assertIn("más tarde", str(cm.exception))

    def test_sin_espacio(self):
        self.fake.fallos = [(403, "storageQuotaExceeded")]
        with self.assertRaises(StorageError) as cm:
            self.st.put_json("a.json", {})
        self.assertIn("espacio", str(cm.exception))

    def test_error_de_red_se_reintenta(self):
        calls = []

        def t(m, u, h, b):
            calls.append(1)
            if len(calls) == 3:          # tras el token y la primera búsqueda
                raise OSError("boom")
            return self.fake(m, u, h, b)
        c = DriveClient("cid", SECRETO, REFRESH, transport=t, sleep=lambda s: None)
        self.assertEqual(DriveStorage(c, self.fake.root).list(""), [])

    def test_secretos_fuera_de_los_mensajes(self):
        malo = DriveClient("cid", "otro-secreto", REFRESH, transport=self.fake, sleep=lambda s: None)
        with self.assertRaises(AccesoDenegado) as cm:
            malo.about()
        for s in (SECRETO, REFRESH, "otro-secreto", "Bearer"):
            self.assertNotIn(s, str(cm.exception))
        self.fake.revocado = True
        try:
            self.client.about()
        except StorageError as e:
            for s in (SECRETO, REFRESH, "tok1", "Bearer"):
                self.assertNotIn(s, str(e))

    def test_about_y_permisos(self):
        a = self.client.about()
        self.assertEqual((a["correo"], a["usado"], a["limite"]), ("ana@example.com", 10, 100))
        c = self.client.permiso_crear(self.fake.root, "luis@example.com", "reader")
        self.assertEqual(self.fake.perms[self.fake.root][0]["_notif"], "false")
        self.assertEqual([p["emailAddress"] for p in self.client.permisos_listar(self.fake.root)],
                         ["luis@example.com"])
        self.client.permiso_eliminar(self.fake.root, c["id"])
        self.assertEqual(self.client.permisos_listar(self.fake.root), [])
        with self.assertRaises(ValueError):
            self.client.permiso_crear(self.fake.root, "x@example.com", "owner")

    def test_nombre_con_comilla(self):
        self.st.put_json("it's/o'k.json", {"v": 1})
        self.assertEqual(self.st.get_json("it's/o'k.json"), {"v": 1})

    def test_claves_invalidas(self):
        with self.assertRaises(StorageError):
            self.st.put_json("a/../b.json", {})

    def test_trozo_invalido(self):
        with self.assertRaises(ValueError):
            DriveClient("c", "s", "r", trozo=1000)

    def test_multipart_una_peticion_y_cache_de_ids(self):
        # primero lista canciones/ y analisis/ vacías (como hace _subir_loop)
        self.st.put_json("canciones/.init", {})
        self.st.delete("canciones/.init")
        self.st.list("canciones/")
        antes = len(self.fake.log)
        src = self.tmp / "corta.m4a"
        src.write_bytes(b"audio-corto" * 100)
        visto = []
        self.st.put_file("canciones/h1.m4a", src, visto.append)
        self.assertEqual(sum(visto), src.stat().st_size)
        nuevas = self.fake.log[antes:]
        # sin GET /files de búsqueda previa y subida en 1 solo POST multipart
        self.assertEqual(len(nuevas), 1)
        self.assertIn("uploadType=multipart", nuevas[0][1])

        # reemplazar un archivo ya cacheado usa PATCH uploadType=media en 1 sola petición
        antes2 = len(self.fake.log)
        src.write_bytes(b"audio-nuevo" * 50)
        self.st.put_file("canciones/h1.m4a", src)
        nuevas2 = self.fake.log[antes2:]
        self.assertEqual(len(nuevas2), 1)
        self.assertIn("uploadType=media", nuevas2[0][1])

        # descargar desde caché salta tanto la búsqueda como GET ?fields=size
        antes3 = len(self.fake.log)
        dst = self.tmp / "bajada.m4a"
        self.st.get_file("canciones/h1.m4a", dst)
        self.assertEqual(dst.read_bytes(), src.read_bytes())
        nuevas3 = self.fake.log[antes3:]
        self.assertEqual(len(nuevas3), 1)
        self.assertIn("alt=media", nuevas3[0][1])

    def test_descarga_si_drive_ignora_range_y_devuelve_200(self):
        datos = os.urandom(KB256 * 2 + 777)
        src = self.tmp / "grande.bin"
        src.write_bytes(datos)
        self.st.put_file("canciones/g.bin", src)
        self.fake.ignorar_range = True
        dst = self.tmp / "g2.bin"
        bajado = []
        self.st.get_file("canciones/g.bin", dst, bajado.append)
        self.assertEqual(dst.read_bytes(), datos)
        self.assertEqual(sum(bajado), len(datos))

    def test_descarga_sha256_al_vuelo_y_con_200(self):
        import hashlib
        datos = os.urandom(KB256 * 2 + 555)
        esperado = hashlib.sha256(datos).hexdigest()
        src = self.tmp / "hash.bin"
        src.write_bytes(datos)
        self.st.put_file("canciones/hash.bin", src)
        dst1 = self.tmp / "h1.bin"
        self.assertEqual(self.st.get_file_sha256("canciones/hash.bin", dst1), esperado)
        self.assertEqual(dst1.read_bytes(), datos)
        self.fake.ignorar_range = True
        dst2 = self.tmp / "h2.bin"
        self.assertEqual(self.st.get_file_sha256("canciones/hash.bin", dst2), esperado)
        self.assertEqual(dst2.read_bytes(), datos)

    def test_retry_after_y_contador_de_limites(self):
        sleeps = []
        calls = [0]

        def tr(method, url, headers, body):
            if url == drive.TOKEN_URL:
                return self.fake(method, url, headers, body)
            calls[0] += 1
            if calls[0] == 1:
                return 429, {"Retry-After": "3"}, b'{"error":{"errors":[{"reason":"userRateLimitExceeded"}]}}'
            return self.fake(method, url, headers, body)

        cli = drive.DriveClient("cid", SECRETO, REFRESH, transport=tr, sleep=sleeps.append, clock=lambda: 1234.0)
        cli.about()
        self.assertEqual(sleeps, [3.0])
        self.assertEqual(cli.limites, 1)
        self.assertEqual(cli.ultimo_limite, 1234.0)


class TestOAuth(unittest.TestCase):
    def test_pkce(self):
        import base64
        import hashlib
        v, ch = drive.generar_pkce()
        esperado = base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).decode().rstrip("=")
        self.assertEqual(ch, esperado)
        self.assertGreaterEqual(len(v), 43)
        self.assertNotEqual(v, drive.generar_pkce()[0])

    def test_auth_url(self):
        url = drive.auth_url("cid", "http://127.0.0.1:5000/", "ST", "CH")
        q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(url).query).items()}
        self.assertEqual(q["code_challenge_method"], "S256")
        self.assertEqual((q["state"], q["code_challenge"], q["scope"]), ("ST", "CH", drive.SCOPE))
        self.assertEqual(q["response_type"], "code")
        self.assertNotIn("client_secret", q)

    def _navegar(self, rec, query):
        def ir():
            try:
                urllib.request.urlopen(f"{rec.redirect_uri}?{query}", timeout=5).read()
            except urllib.error.HTTPError:
                pass
        t = threading.Thread(target=ir)
        t.start()
        return t

    def test_esperar_codigo(self):
        rec = drive.crear_receptor()
        self.assertTrue(rec.redirect_uri.startswith("http://127.0.0.1:"))
        t = self._navegar(rec, "code=CODIGO&state=ST")
        self.assertEqual(drive.esperar_codigo(rec, "ST", timeout=10), "CODIGO")
        t.join()

    def test_state_distinto_se_rechaza(self):
        rec = drive.crear_receptor()
        t = self._navegar(rec, "code=CODIGO&state=OTRO")
        with self.assertRaises(StorageError):
            drive.esperar_codigo(rec, "ST", timeout=10)
        t.join()

    def test_timeout(self):
        rec = drive.crear_receptor()
        with self.assertRaises(StorageError):
            drive.esperar_codigo(rec, "ST", timeout=0.6)

    def test_intercambiar_y_renovar(self):
        fake = FakeDrive()
        j = drive.intercambiar_codigo("cid", SECRETO, "COD", "VER", "http://127.0.0.1:1/", transport=fake)
        self.assertEqual(j["refresh_token"], REFRESH)
        self.assertEqual(fake.ultimo_intercambio["code_verifier"], ["VER"])
        self.assertEqual(drive.renovar_token("cid", SECRETO, REFRESH, transport=fake)["access_token"], "tok1")
        with self.assertRaises(AccesoDenegado):
            drive.renovar_token("cid", SECRETO, "malo", transport=fake)

    def test_refresh_cifrado(self):
        from djhub.sharing import secrets as sec
        txt = drive.credenciales_drive(REFRESH)
        self.assertNotIn(REFRESH, txt)
        self.assertEqual(sec.unprotect_json(txt)["refresh_token"], REFRESH)


if __name__ == "__main__":
    unittest.main()
