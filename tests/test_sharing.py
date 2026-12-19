"""Sharing (motor): cifrado, índice, almacenamiento, Cloudflare y el flujo completo contra una carpeta como nube.

Sin red y sin tocar `data/` ni `config/` reales: cada prueba usa carpetas temporales.
"""
import os
os.environ.setdefault("DJHUB_SIN_AVISOS", "1")   # sin avisos reales de Windows al probar
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from djhub.analyzer import cache  # noqa: E402
from djhub.sharing import cloudflare as cfm  # noqa: E402
from djhub.sharing import index as idx  # noqa: E402
from djhub.sharing import secrets as sec  # noqa: E402
from djhub.sharing import sync  # noqa: E402
from djhub.sharing.storage import AccesoDenegado, LocalStorage, R2Storage, StorageError  # noqa: E402

SAMPLE = ROOT / "tests" / "fixtures" / "sample.m4a"


# ------------------------------------------------------------------- secretos
class Secretos(unittest.TestCase):
    def test_cifrado_ida_y_vuelta(self):
        k = sec.nueva_clave()
        for datos in (b"", b"hola", os.urandom(1000)):
            self.assertEqual(sec.decrypt(k, sec.encrypt(k, datos)), datos)
        obj = {"key": "k", "secret": "ñandú", "rol": "producer"}
        self.assertEqual(sec.decrypt_json(k, sec.encrypt_json(k, obj)), obj)

    def test_no_repite_el_cifrado(self):
        k = sec.nueva_clave()
        self.assertNotEqual(sec.encrypt(k, b"igual"), sec.encrypt(k, b"igual"))

    def test_detecta_manipulacion_y_clave_equivocada(self):
        k = sec.nueva_clave()
        blob = bytearray(sec.encrypt(k, b"datos secretos"))
        for i in (1, 20, len(blob) - 1):                       # nonce, cuerpo, mac
            malo = bytearray(blob)
            malo[i] ^= 1
            with self.assertRaises(sec.ManipuladoError):
                sec.decrypt(k, bytes(malo))
        with self.assertRaises(sec.ManipuladoError):
            sec.decrypt(sec.nueva_clave(), bytes(blob))
        with self.assertRaises(sec.ManipuladoError):
            sec.decrypt(k, b"corto")
        with self.assertRaises(sec.ManipuladoError):
            sec.decrypt_json(k, "no-es-base64-valido!!")

    def test_clave_desde_token(self):
        self.assertEqual(sec.clave_desde_token("abc"), hashlib.sha256(b"abc").digest())

    def test_proteger_ida_y_vuelta(self):
        obj = {"key": "id", "secret": "s3cr3t", "admin_token": "t"}
        t = sec.protect_json(obj)
        self.assertNotIn("s3cr3t", t)
        self.assertEqual(sec.unprotect_json(t), obj)
        self.assertTrue(t.startswith("dpapi:" if sys.platform.startswith("win") else "b64:"))


# --------------------------------------------------------------------- índice
class Indice(unittest.TestCase):
    def test_recalcula_solo_si_cambia(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "a.m4a"
            f.write_bytes(b"uno")
            ix = idx.Index(Path(tmp) / "i.json")
            llamadas = []
            orig = idx.sha256_file
            idx.sha256_file = lambda p: (llamadas.append(p), orig(p))[1]
            try:
                h = ix.hash_of(f)
                self.assertEqual(h, hashlib.sha256(b"uno").hexdigest())
                ix.hash_of(f)
                self.assertEqual(len(llamadas), 1)
                ix.save()
                self.assertEqual(idx.Index(Path(tmp) / "i.json").hash_of(f), h)       # persistió
                self.assertEqual(len(llamadas), 1)
                f.write_bytes(b"dos!")
                self.assertEqual(ix.hash_of(f), hashlib.sha256(b"dos!").hexdigest())
                self.assertEqual(len(llamadas), 2)
            finally:
                idx.sha256_file = orig


# -------------------------------------------------------------- almacenamiento
class Local(unittest.TestCase):
    def test_operaciones(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = LocalStorage(Path(tmp) / "nube")
            f = Path(tmp) / "x.bin"
            f.write_bytes(b"abc" * 1000)
            vistos = []
            s.put_file("canciones/h1.m4a", f, vistos.append)
            s.put_json("analisis/h1.json", {"a": "ñ"})
            self.assertEqual(sum(vistos), 3000)
            self.assertTrue(s.exists("canciones/h1.m4a"))
            self.assertFalse(s.exists("canciones/h2.m4a"))
            self.assertEqual(s.get_json("analisis/h1.json"), {"a": "ñ"})
            self.assertIsNone(s.get_json("analisis/nada.json"))
            self.assertEqual([o["key"] for o in s.list("canciones/")], ["canciones/h1.m4a"])
            self.assertEqual(s.list("canciones/")[0]["size"], 3000)
            d = Path(tmp) / "out" / "y.bin"
            s.get_file("canciones/h1.m4a", d)
            self.assertEqual(d.read_bytes(), f.read_bytes())
            s.delete("canciones/h1.m4a")
            s.delete("canciones/h1.m4a")                         # borrar de nuevo no falla
            self.assertEqual(s.list("canciones/"), [])

    def test_claves_peligrosas(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = LocalStorage(Path(tmp) / "nube")
            for k in ("../fuera.json", "a/../../b", "C:/x", ""):
                with self.assertRaises(StorageError):
                    s.put_json(k, {})


class R2(unittest.TestCase):
    def setUp(self):
        import boto3
        from botocore.stub import Stubber
        self.client = boto3.client("s3", endpoint_url="https://cuenta.r2.cloudflarestorage.com",
                                   aws_access_key_id="id", aws_secret_access_key="sec", region_name="auto")
        self.stub = Stubber(self.client)
        self.stub.activate()
        self.s = R2Storage("https://cuenta.r2.cloudflarestorage.com", "id", "sec", "bkt", client=self.client)

    def tearDown(self):
        self.stub.deactivate()

    def test_list_con_paginas(self):
        self.stub.add_response("list_objects_v2", {"IsTruncated": True, "NextContinuationToken": "t",
                                                   "Contents": [{"Key": "canciones/a.m4a", "Size": 5}]},
                               {"Bucket": "bkt", "Prefix": "canciones/"})
        self.stub.add_response("list_objects_v2", {"IsTruncated": False,
                                                   "Contents": [{"Key": "canciones/b.m4a", "Size": 7}]},
                               {"Bucket": "bkt", "Prefix": "canciones/", "ContinuationToken": "t"})
        self.assertEqual(self.s.list("canciones/"), [{"key": "canciones/a.m4a", "size": 5},
                                                     {"key": "canciones/b.m4a", "size": 7}])
        self.stub.assert_no_pending_responses()

    def test_json_exists_delete(self):
        self.stub.add_response("put_object", {}, {"Bucket": "bkt", "Key": "k.json", "ContentType": "application/json",
                                                  "Body": json.dumps({"a": 1}).encode()})
        self.s.put_json("k.json", {"a": 1})
        body = io.BytesIO(b'{"a": 1}')
        from botocore.response import StreamingBody
        self.stub.add_response("get_object", {"Body": StreamingBody(body, 8)}, {"Bucket": "bkt", "Key": "k.json"})
        self.assertEqual(self.s.get_json("k.json"), {"a": 1})
        self.stub.add_client_error("get_object", "NoSuchKey", http_status_code=404)
        self.assertIsNone(self.s.get_json("no.json"))
        self.stub.add_response("head_object", {}, {"Bucket": "bkt", "Key": "k.json"})
        self.assertTrue(self.s.exists("k.json"))
        self.stub.add_client_error("head_object", "404", http_status_code=404)
        self.assertFalse(self.s.exists("x"))
        self.stub.add_response("delete_object", {}, {"Bucket": "bkt", "Key": "k.json"})
        self.s.delete("k.json")
        self.stub.assert_no_pending_responses()

    def test_bajar_y_subir_archivo(self):
        from botocore.response import StreamingBody
        with tempfile.TemporaryDirectory() as tmp:
            datos = b"audio" * 100
            self.stub.add_response("get_object", {"Body": StreamingBody(io.BytesIO(datos), len(datos))},
                                   {"Bucket": "bkt", "Key": "canciones/h.m4a"})
            visto = []
            self.s.get_file("canciones/h.m4a", Path(tmp) / "d" / "h.m4a", visto.append)
            self.assertEqual((Path(tmp) / "d" / "h.m4a").read_bytes(), datos)
            self.assertEqual(sum(visto), len(datos))
            self.stub.add_response("put_object", {})
            self.s.put_file("canciones/h.m4a", Path(tmp) / "d" / "h.m4a")
            self.stub.assert_no_pending_responses()

    def test_acceso_revocado(self):
        self.stub.add_client_error("list_objects_v2", "AccessDenied", http_status_code=403)
        with self.assertRaises(AccesoDenegado):
            self.s.list("")


# ----------------------------------------------------------------- Cloudflare
class FakeCF:
    """Transporte HTTP falso: rutas -> respuestas; guarda las llamadas."""

    def __init__(self, rutas):
        self.rutas, self.llamadas = rutas, []

    def __call__(self, method, url, headers, body):
        path = url.replace(cfm.API, "")
        self.llamadas.append((method, path, headers, json.loads(body) if body else None))
        r = self.rutas.get((method, path))
        if callable(r):
            r = r(json.loads(body) if body else None)
        if r is None:
            return 404, {"success": False, "errors": [{"code": 7003, "message": "No route"}]}
        return r


def ok(result):
    return 200, {"success": True, "errors": [], "result": result}


def err(status, code, msg):
    return status, {"success": False, "errors": [{"code": code, "message": msg}], "result": None}


GRUPOS = [{"id": "g-read", "name": "Workers R2 Storage Bucket Item Read"},
          {"id": "g-write", "name": "Workers R2 Storage Bucket Item Write"}, {"id": "g-x", "name": "Otro"}]


class Cloudflare(unittest.TestCase):
    def test_creds_s3(self):
        self.assertEqual(cfm.s3_creds("tok-id", "valor"), ("tok-id", hashlib.sha256(b"valor").hexdigest()))
        self.assertEqual(cfm.endpoint("abc"), "https://abc.r2.cloudflarestorage.com")

    def test_enlace_prellenado(self):
        u = cfm.token_url("DJ hub")
        self.assertTrue(u.startswith(cfm.TOKENS_URL + "?permissionGroupKeys="))
        self.assertIn("name=DJ%20hub", u)
        self.assertIn("workers_r2", u)
        self.assertTrue(cfm.PERMISOS_LEGIBLES)

    def test_verificar_token_de_usuario(self):
        t = FakeCF({("GET", "/user/tokens/verify"): ok({"id": "u1", "status": "active"})})
        r = cfm.Cloudflare(" tok ", t).verify()
        self.assertEqual(r, {"id": "u1", "status": "active", "tipo": "usuario"})
        self.assertEqual(t.llamadas[0][2]["Authorization"], "Bearer tok")

    def test_verificar_token_de_cuenta(self):
        t = FakeCF({("GET", "/user/tokens/verify"): err(401, 1000, "Invalid API Token"),
                    ("GET", "/accounts"): ok([{"id": "acc", "name": "Mi cuenta"}]),
                    ("GET", "/accounts/acc/tokens/verify"): ok({"id": "c1", "status": "active"})})
        c = cfm.Cloudflare("tok", t)
        self.assertEqual(c.verify()["tipo"], "cuenta")
        self.assertEqual(c.cuenta, "acc")

    def test_token_invalido(self):
        t = FakeCF({("GET", "/user/tokens/verify"): err(401, 1000, "Invalid API Token"),
                    ("GET", "/accounts"): err(403, 9109, "Unauthorized")})
        with self.assertRaises(cfm.CloudflareError):
            cfm.Cloudflare("mal", t).verify()

    def test_bucket_y_r2_sin_activar(self):
        t = FakeCF({("POST", "/accounts/acc/r2/buckets"): ok({"name": "b"})})
        self.assertEqual(cfm.Cloudflare("t", t).create_bucket("acc", "b"), {"name": "b"})
        self.assertEqual(t.llamadas[0][3], {"name": "b"})
        t2 = FakeCF({("POST", "/accounts/acc/r2/buckets"): err(403, 10042, "Please enable R2")})
        with self.assertRaises(cfm.R2NoActivado) as cm:
            cfm.Cloudflare("t", t2).create_bucket("acc", "b")
        self.assertIn("dash.cloudflare.com", cm.exception.url)

    def test_token_de_bucket(self):
        t = FakeCF({("GET", "/user/tokens/permission_groups"): ok(GRUPOS),
                    ("POST", "/user/tokens"): ok({"id": "tk", "value": "valor-secreto"}),
                    ("DELETE", "/user/tokens/tk"): ok({"id": "tk"})})
        c = cfm.Cloudflare("t", t)
        r = c.create_bucket_token("acc", "bkt", True, "DJ hub bkt")
        self.assertEqual(r, {"id": "tk", "value": "valor-secreto"})
        body = next(x[3] for x in t.llamadas if x[0] == "POST")
        pol = body["policies"][0]
        self.assertEqual(pol["resources"], {"com.cloudflare.edge.r2.bucket.acc_default_bkt": "*"})
        self.assertEqual(pol["permission_groups"], [{"id": "g-write"}])
        c.create_bucket_token("acc", "bkt", False, "solo lectura")
        body = [x[3] for x in t.llamadas if x[0] == "POST"][-1]
        self.assertEqual(body["policies"][0]["permission_groups"], [{"id": "g-read"}])
        c.delete_token("tk")
        self.assertEqual(t.llamadas[-1][:2], ("DELETE", "/user/tokens/tk"))

    def test_permiso_que_no_existe(self):
        t = FakeCF({("GET", "/user/tokens/permission_groups"): ok([{"id": "x", "name": "Otro"}])})
        with self.assertRaises(cfm.CloudflareError):
            cfm.Cloudflare("t", t).permission_id(cfm.PERMISO_LEER)

    def test_espera_al_primer_uso(self):
        n, esperas = [0], []

        def probar():
            n[0] += 1
            if n[0] < 3:
                raise RuntimeError("aún no")
            return "listo"
        self.assertEqual(cfm.esperar_listo(probar, intentos=5, espera=1, sleep=esperas.append), "listo")
        self.assertEqual(esperas, [1, 1])
        with self.assertRaises(RuntimeError):
            cfm.esperar_listo(lambda: (_ for _ in ()).throw(RuntimeError("nunca")), intentos=2, sleep=lambda s: None)


# ------------------------------------------------------------------ el motor
class PC:
    """Un «PC»: su carpeta de música, sus data/ y su config/. Se activa con `with`."""

    def __init__(self, base: Path, nombre: str):
        self.base = base / nombre
        self.musica = self.base / "Musica"
        self.musica.mkdir(parents=True)
        self.env = {"DJHUB_DATA": str(self.base / "data"), "DJHUB_CONFIG": str(self.base / "config" / "config.json")}
        self.raw = {"music_root": str(self.musica), "export": {"target": "ninguno"}}

    def __enter__(self):
        self.old = {k: os.environ.get(k) for k in self.env}
        os.environ.update(self.env)
        return self

    def __exit__(self, *a):
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def cancion(self, carpeta, nombre, dur=200.0, extra=b"", bpm=150.0, registrar=True) -> Path:
        d = self.musica / carpeta
        d.mkdir(parents=True, exist_ok=True)
        p = d / f"{nombre}.m4a"
        p.write_bytes(SAMPLE.read_bytes() + extra)
        if registrar:
            st = p.stat()
            cache.merge({str(p): {"duracion": dur, "bpm": bpm, "energia": 7, "cues": [{"slot": 1, "nombre": "Intro", "pos": 1.0}],
                                  "genero": {"Techno": 1}, "key": {"key": "Am"}, "version": 3, "size": st.st_size,
                                  "mtime": st.st_mtime}})
        return p


class Motor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.nube = LocalStorage(self.base / "nube")
        self.avisos = []
        self.A = PC(self.base, "ana")
        self.B = PC(self.base, "beto")

    def tearDown(self):
        self.tmp.cleanup()

    def motor(self, pc, nombre, rol="manager", **raw_extra):
        conn = {"backend": "local", "rol": rol, "mi_nombre": nombre, "nombre_biblioteca": "Crew", "miembro_id": nombre}
        raw = {**pc.raw, **raw_extra}
        return sync.Sharing(raw=raw, conn=conn, storage=self.nube, aviso=lambda t, c: self.avisos.append((t, c)),
                            sleep=lambda s: None)

    def subir_todo_de_ana(self):
        with self.A:
            self.p1 = self.A.cancion("Hard Techno", "Artista Uno - Tema Uno", dur=200)
            self.p2 = self.A.cancion("Psytrance", "Artista Dos - Tema Dos (Remix)", dur=300, extra=b"x")
            self.A.cancion("Propias", "Yo - Edit Propio", dur=100, extra=b"yy")                  # carpeta excluida
            self.A.cancion("_papelera", "Basura - Vieja", dur=100, extra=b"zz")                  # carpeta técnica
            self.A.cancion("Acid", "Sin Analizar - Algo", dur=100, extra=b"w", registrar=False)
            ana = self.motor(self.A, "Ana")
            n = ana.encolar_biblioteca()
            self.assertTrue(ana.esperar_subida())
            return ana, n

    def test_subir_comparar_y_aviso(self):
        ana, n = self.subir_todo_de_ana()
        self.assertEqual(n, 2)                                         # sin Propias, _papelera ni lo no analizado
        claves = [o["key"] for o in self.nube.list("")]
        self.assertEqual(len([k for k in claves if k.startswith("canciones/")]), 2)
        h1 = hashlib.sha256(self.p1.read_bytes()).hexdigest()
        meta = self.nube.get_json(f"analisis/{h1}.json")
        self.assertEqual((meta["artista"], meta["titulo"], meta["carpeta"], meta["subido_por"]),
                         ("Artista Uno", "Tema Uno", "Hard Techno", "Ana"))
        self.assertEqual((meta["bpm"], meta["energia"], meta["ext"]), (150.0, 7, ".m4a"))
        self.assertIn("Se terminó de compartir: 2", self.avisos[-1][1])
        with self.A:
            r = ana.comparar()
        self.assertEqual(r["contadores"], {"nube": 2, "en_ambos": 2, "para_bajar": 0, "solo_local": 0, "descartadas": 0})
        self.assertGreater(r["espacio_bytes"], 0)
        self.assertEqual(r["por_genero"]["Psytrance"]["en_ambos"], 1)
        json.dumps(ana.estado())                                       # serializable
        self.assertEqual(ana.estado()["subida"]["restantes"], 0)

    def test_solo_en_tu_pc_y_no_repite_subida(self):
        ana, _ = self.subir_todo_de_ana()
        with self.A:
            nueva = self.A.cancion("Acid", "Artista Tres - Tema Tres", dur=250, extra=b"nuevo")
            self.assertEqual(ana.comparar()["contadores"]["solo_local"], 1)
            self.assertEqual(ana.encolar_subida_auto([str(nueva), str(self.p1)]), 2)
            self.assertTrue(ana.esperar_subida())
            self.assertEqual(len(self.nube.list("canciones/")), 3)         # p1 ya estaba: no se duplicó
            self.assertEqual(ana.comparar()["contadores"]["solo_local"], 0)
            ana.set_ajuste("auto_compartir", False)
            self.assertEqual(ana.encolar_subida_auto([str(nueva)]), 0)

    def test_al_mover_encola_solo_de_no_subida_a_subida(self):
        with self.A:
            ana = self.motor(self.A, "Ana")
            ana.set_ajuste("excluir", ["Sin clasificar", "Propias"])
            a = self.A.cancion("Sin clasificar", "Artista Uno - Tema Uno", dur=200)
            b = self.A.cancion("Acid", "Artista Dos - Tema Dos", dur=210, extra=b"b")
            ana.pausar()                                                    # no sube de verdad: solo cuenta la cola

            def mover(origen, carpeta):
                dest = self.A.musica / carpeta / origen.name
                dest.parent.mkdir(exist_ok=True)
                origen.replace(dest)
                cache.move(str(origen), str(dest), dest.stat().st_size, dest.stat().st_mtime)
                return dest
            nb = mover(b, "Hard Techno")                                    # entre dos carpetas que se suben
            self.assertEqual(ana.al_mover([(b, nb)]), 0)
            na = mover(a, "Reggaeton")                                      # de excluida a no excluida
            self.assertEqual(ana.al_mover([(a, na)]), 1)
            self.assertEqual(ana.estado()["subida"]["restantes"], 1)
            n2 = mover(na, "Propias")                                       # hacia una excluida
            self.assertEqual(ana.al_mover([(na, n2)]), 0)
            n3 = mover(n2, "Sin clasificar")
            ana.set_ajuste("auto_compartir", False)
            n4 = mover(n3, "Reggaeton")
            self.assertEqual(ana.al_mover([(n3, n4)]), 0)                   # con compartir automático apagado

    def test_si_falla_al_guardar_el_analisis_no_se_repite_la_bajada(self):
        self.subir_todo_de_ana()
        with self.B:
            beto = self.motor(self.B, "Beto")
            hs = [f["hash"] for f in beto.comparar()["para_bajar"]]
            with mock.patch.object(cache, "merge", side_effect=PermissionError(5, "Acceso denegado")):
                res = beto.bajar(hs)
            self.assertEqual((res["bajadas"], len(res["errores"])), (0, 2))          # no corta la tanda
            res = beto.bajar(hs)                                                   # reintento: registra lo ya bajado
            self.assertEqual((res["bajadas"], res["errores"]), (2, []))
            nombres = sorted(p.name for p in (self.B.musica / "Sin clasificar").iterdir())
            self.assertEqual(nombres, ["Artista Dos - Tema Dos (Remix).m4a", "Artista Uno - Tema Uno.m4a"])   # sin «(compartida)»

    def test_bajar_descartar_y_saltar(self):
        self.subir_todo_de_ana()
        with self.B:
            beto = self.motor(self.B, "Beto")
            r = beto.comparar()
            self.assertEqual(r["contadores"]["para_bajar"], 2)
            self.assertEqual({f["carpeta"] for f in r["para_bajar"]}, {"Hard Techno", "Psytrance"})
            psy = next(f for f in r["para_bajar"] if f["carpeta"] == "Psytrance")
            self.assertEqual(beto.descartar([psy["hash"]]), 1)
            self.assertEqual(self.nube.get_json("usuarios/Beto/descartadas.json"), [psy["hash"]])
            r = beto.comparar()
            self.assertEqual((r["contadores"]["para_bajar"], r["contadores"]["descartadas"]), (1, 1))
            res = beto.bajar([f["hash"] for f in r["para_bajar"]])
            self.assertEqual((res["bajadas"], res["errores"]), (1, []))
            dest = self.B.musica / "Sin clasificar" / "Artista Uno - Tema Uno.m4a"      # por defecto, sin clasificar
            self.assertTrue(dest.is_file())
            self.assertEqual(dest.read_bytes(), self.p1.read_bytes())
            c = cache.load()[str(dest)]
            self.assertEqual((c["bpm"], c["energia"], c["compartida"], c["size"]), (150.0, 7, True, dest.stat().st_size))
            self.assertIn("version", c)
            self.assertEqual(beto.bajar([f["hash"] for f in r["para_bajar"]])["saltadas"], 1)       # ya la tengo
            r = beto.comparar()
            self.assertEqual((r["contadores"]["en_ambos"], r["contadores"]["para_bajar"]), (1, 0))
            self.assertEqual(beto.estado()["resumen"]["contadores"]["en_ambos"], 1)

    def test_listener_descarta_sin_escribir_en_la_nube(self):
        self.subir_todo_de_ana()

        class SoloLectura(LocalStorage):
            def put_json(self, key, obj):
                raise AccesoDenegado("solo lectura")
        with self.B:
            conn = {"backend": "local", "rol": "listener", "mi_nombre": "Lis", "nombre_biblioteca": "Crew", "miembro_id": "l"}
            lis = sync.Sharing(raw=self.B.raw, conn=conn, storage=SoloLectura(self.base / "nube"), aviso=lambda *a: None)
            h = lis.comparar()["para_bajar"][0]["hash"]
            lis.descartar([h])
            self.assertEqual(lis.comparar()["contadores"]["para_bajar"], 1)
            self.assertEqual(lis.encolar_subida([str(self.p1)]), 0)               # un listener no sube

    def test_repetida_con_otro_hash_cuenta_como_en_los_dos(self):
        self.subir_todo_de_ana()
        with self.B:
            # misma canción con tags distintos (otro hash), mismo artista, título y duración ±1 s
            self.B.cancion("Hard Techno", "Artista Uno - Tema Uno", dur=201, extra=b"tags")
            beto = self.motor(self.B, "Beto")
            r = beto.comparar()
            self.assertEqual((r["contadores"]["en_ambos"], r["contadores"]["para_bajar"]), (1, 1))
            res = beto.bajar([f["hash"] for f in r["en_ambos"]])
            self.assertEqual((res["bajadas"], res["saltadas"]), (0, 1))
            # otra duración: es otra versión, se baja
            h = r["en_ambos"][0]["hash"]
            self.assertEqual(sync.es_repetida(sync._entrada("A", "T", 100), sync._entrada("A", "T", 103), 2), False)
            self.assertEqual(sync.es_repetida(sync._entrada("A", "T", 100), sync._entrada("A", "T", 103), 5), True)
            self.assertTrue(h)

    def test_lo_que_tengo_en_carpetas_que_no_subo_no_se_ofrece_para_bajar(self):
        self.subir_todo_de_ana()
        with self.B:
            p = self.B.musica / "Industrial" / "Artista Uno - Tema Uno.m4a"            # la misma, en una carpeta que no sube
            p.parent.mkdir(parents=True)
            p.write_bytes(self.p1.read_bytes())
            st = p.stat()
            cache.merge({str(p): {"duracion": 200, "bpm": 150.0, "energia": 7, "version": 3,
                                  "size": st.st_size, "mtime": st.st_mtime}})
            self.B.cancion("Industrial", "Solo Mia - Excluida", dur=150, extra=b"mia")
            beto = self.motor(self.B, "Beto", sharing={"excluir": ["Industrial"]})
            r = beto.comparar()
            self.assertEqual((r["contadores"]["en_ambos"], r["contadores"]["para_bajar"], r["contadores"]["solo_local"]),
                             (1, 1, 0))                                          # lo excluido no cuenta para subir
            h1 = hashlib.sha256(self.p1.read_bytes()).hexdigest()
            self.assertEqual(beto.bajar([h1])["saltadas"], 1)                    # y no se baja repetida

    def test_nombre_ocupado_va_con_compartida(self):
        self.subir_todo_de_ana()
        with self.B:
            # mismo nombre de archivo pero otra duración: no es repetida, hay que conservar las dos
            ocupado = self.B.cancion("Sin clasificar", "Artista Uno - Tema Uno", dur=500, extra=b"otra")
            beto = self.motor(self.B, "Beto")
            h = next(f["hash"] for f in beto.comparar()["para_bajar"] if f["carpeta"] == "Hard Techno")
            res = beto.bajar([h])
            self.assertEqual(res["bajadas"], 1)
            self.assertEqual(Path(res["rutas"][0]).name, "Artista Uno - Tema Uno (compartida).m4a")
            self.assertEqual(ocupado.read_bytes(), SAMPLE.read_bytes() + b"otra")         # lo local no se tocó

    def test_descarga_danada_no_deja_archivo(self):
        self.subir_todo_de_ana()
        h1 = hashlib.sha256(self.p1.read_bytes()).hexdigest()
        (self.base / "nube" / "canciones" / f"{h1}.m4a").write_bytes(b"corrupto")
        with self.B:
            beto = self.motor(self.B, "Beto")
            res = beto.bajar([h1])
            self.assertEqual(res["bajadas"], 0)
            self.assertIn("hash", res["errores"][0]["error"])
            self.assertEqual([f for f in self.B.musica.rglob("*") if f.is_file()], [])

    def test_nombres_peligrosos_se_limpian(self):
        with self.B:
            beto = self.motor(self.B, "Beto")
            d = beto._destino({"carpeta": "../..", "artista": "a/b", "titulo": 'c:"d"?', "ext": ".m4a"}, set())
            self.assertEqual(d.parent.parent, self.B.musica)
            self.assertNotIn("..", d.relative_to(self.B.musica).parts)
            self.assertEqual(sync.limpiar_nombre("  ..  "), "Sin título")

    def test_pausa_reanudar_y_retomar(self):
        with self.A:
            p = self.A.cancion("Hard Techno", "Artista Uno - Tema Uno")
            ana = self.motor(self.A, "Ana")
            ana.pausar()
            self.assertEqual(ana.encolar_subida([str(p)]), 1)
            self.assertFalse(ana.estado()["subida"]["activa"])
            self.assertEqual(self.nube.list("canciones/"), [])
            otra = self.motor(self.A, "Ana")                                       # «reabrir la app»
            self.assertEqual(otra.estado()["subida"]["restantes"], 1)
            self.assertTrue(otra.estado()["subida"]["pausado"])
            otra.retomar()
            self.assertEqual(self.nube.list("canciones/"), [])                     # en pausa: no sube
            otra.reanudar()
            self.assertTrue(otra.esperar_subida())
            self.assertEqual(len(self.nube.list("canciones/")), 1)
            # sigue donde quedó: pendiente guardado y sin pausa
            otra.pausar()
            q = self.A.cancion("Acid", "Artista Dos - Otro Tema", dur=222, extra=b"2")
            otra.encolar_subida([str(q)])
            reabierta = self.motor(self.A, "Ana")
            reabierta.est["pausado"] = False
            reabierta.retomar()
            self.assertTrue(reabierta.esperar_subida())
            self.assertEqual(len(self.nube.list("canciones/")), 2)

    def test_error_de_red_se_reintenta_y_se_anota(self):
        with self.A:
            p = self.A.cancion("Hard Techno", "Artista Uno - Tema Uno")
            ana = self.motor(self.A, "Ana")
            fallos = {"n": 0}
            orig = self.nube.put_file

            def inestable(key, path, progress=None):
                fallos["n"] += 1
                if fallos["n"] < 3:
                    raise OSError("sin internet")
                return orig(key, path, progress)
            self.nube.put_file = inestable
            ana.encolar_subida([str(p)])
            self.assertTrue(ana.esperar_subida())
            self.assertEqual(len(self.nube.list("canciones/")), 1)             # a la tercera salió
            fallos["n"] = 100
            q = self.A.cancion("Acid", "Artista Dos - Otro Tema", dur=222, extra=b"2")
            ana.encolar_subida([str(q)])
            self.assertTrue(ana.esperar_subida())
            self.assertEqual(ana.est["errores"], {})

            def roto(key, path, progress=None):
                raise OSError("sin internet")
            self.nube.put_file = roto
            z = self.A.cancion("Acid", "Artista Tres - Tercero", dur=111, extra=b"3")
            ana.encolar_subida([str(z)])
            self.assertTrue(ana.esperar_subida())
            self.assertEqual(list(ana.est["errores"]), [str(z)])
            self.assertEqual(ana.estado()["subida"]["errores"], 1)
            self.nube.put_file = orig
            self.assertEqual(ana.reintentar_errores(), 1)
            self.assertTrue(ana.esperar_subida())
            self.assertEqual(ana.est["errores"], {})

    def test_vigilante_avisa_o_baja_solo(self):
        self.subir_todo_de_ana()
        with self.B:
            beto = self.motor(self.B, "Beto")
            r = beto.revisar()
            self.assertEqual(r["contadores"]["para_bajar"], 2)
            self.assertEqual(self.avisos[-1][1], "Hay 2 canciones nuevas para bajar")
            n = len(self.avisos)
            beto.revisar()
            self.assertEqual(len(self.avisos), n)                                  # no repite el mismo aviso
            self.assertEqual(list(self.B.musica.rglob("*.m4a")), [])               # apagado: no baja nada
            beto.set_ajuste("auto_bajar", True)
            beto.revisar()
            self.assertEqual(len(list(self.B.musica.rglob("*.m4a"))), 2)
            self.assertIn("Se bajaron 2", self.avisos[-1][1])
            self.assertEqual(beto.ultimo["contadores"]["para_bajar"], 2)           # resumen previo a bajar

    def test_acceso_revocado_en_el_vigilante(self):
        with self.B:
            beto = self.motor(self.B, "Beto")

            def negado(*a, **k):
                raise AccesoDenegado("x")
            self.nube.list = negado
            self.assertIsNone(beto.revisar())
            self.assertEqual(beto.estado()["error"], "Tu acceso fue revocado")

    def test_resumen_de_primera_subida(self):
        with self.A:
            self.A.cancion("Hard Techno", "A - Uno", dur=1)
            self.A.cancion("Propias", "A - Dos", dur=2, extra=b"1")
            ana = self.motor(self.A, "Ana")
            r = ana.resumen_subida()
            self.assertEqual((r["canciones"], r["cabe_gratis"], r["costo_mensual_usd"]), (1, True, 0))
            self.assertEqual(ana.resumen_subida(excluir=[])["canciones"], 2)

    def test_resumen_solo_faltan_no_cuenta_lo_ya_subido(self):
        ana, _ = self.subir_todo_de_ana()                              # subió Hard Techno y Psytrance; Propias queda fuera
        with self.A:
            ana.comparar(refrescar=True)                               # pone al día la copia local de la nube
            self.assertEqual(ana.resumen_subida(excluir=[])["canciones"], 3)       # sin filtro: todo lo elegible
            r = ana.resumen_subida(excluir=[], solo_faltan=True)
            self.assertEqual(r["canciones"], 1)                        # solo «Propias»; lo subido no cuenta
            self.assertEqual(list(r["por_carpeta"]), ["Propias"])
            self.assertEqual(ana.resumen_subida(solo_faltan=True)["canciones"], 0)

    def test_cambiar_carpetas_encola_solo_lo_que_falta(self):
        ana, _ = self.subir_todo_de_ana()
        with self.A:
            self.assertEqual(ana.cambiar_carpetas(["Acid"]), 1)        # se quita la exclusión de Propias
            self.assertEqual(ana.ajustes()["excluir"], ["Acid"])
            self.assertTrue(ana.esperar_subida())
            self.assertEqual(len(self.nube.list("canciones/")), 3)
            self.assertEqual(ana.cambiar_carpetas(["Acid"]), 0)        # ya no falta nada
            self.assertEqual(ana.cambiar_carpetas(["Acid", "Propias", "Psytrance"]), 0)   # excluir no borra ni encola
            self.assertEqual(len(self.nube.list("canciones/")), 3)
            self.assertEqual(ana.ajustes()["excluir"], ["Acid", "Propias", "Psytrance"])

    def test_cambiar_carpetas_listener_no_puede(self):
        with self.A:
            self.A.cancion("Hard Techno", "A - Uno", dur=1)
            lis = self.motor(self.A, "Ana", rol="listener")
            with self.assertRaises(PermissionError):
                lis.cambiar_carpetas([])
            self.assertEqual(lis.ajustes()["excluir"], ["Propias"])

    def test_ajustes_por_defecto_y_guardado(self):
        with self.A:
            conn = {"backend": "local", "rol": "manager", "mi_nombre": "Ana"}
            m = sync.Sharing(raw=None, conn=conn, storage=self.nube)
            self.assertEqual(m.ajustes()["auto_bajar"], False)
            self.assertEqual(m.ajustes()["auto_compartir"], True)
            self.assertEqual(m.ajustes()["cada_min"], 60)
            os.makedirs(self.A.base / "config")
            (self.A.base / "config" / "config.json").write_text(json.dumps({"music_root": str(self.A.musica)}))
            m.set_ajuste("auto_bajar", True)                       # escribe en la config de prueba, no en la real
            self.assertTrue(m.ajustes()["auto_bajar"])
            with self.assertRaises(KeyError):
                m.set_ajuste("otra_cosa", 1)

    def test_crear_biblioteca_guarda_conexion_cifrada(self):
        with self.A:
            t = FakeCF({("GET", "/user/tokens/verify"): ok({"id": "u", "status": "active"}),
                        ("GET", "/accounts"): ok([{"id": "acc", "name": "n"}]),
                        ("POST", "/accounts/acc/r2/buckets"): ok({}),
                        ("GET", "/user/tokens/permission_groups"): ok(GRUPOS),
                        ("POST", "/user/tokens"): ok({"id": "tk", "value": "valor"})})
            hechos = {}

            def fabrica(ep, key, secret, bucket):
                hechos.update(ep=ep, key=key, secret=secret, bucket=bucket)
                return self.nube
            conn = sync.crear_biblioteca("TOKEN-API", "Crew techno", "Ana", cf=cfm.Cloudflare("TOKEN-API", t),
                                         storage_factory=fabrica, sleep=lambda s: None)
            self.assertEqual(conn["rol"], "manager")
            self.assertTrue(conn["bucket"].startswith("djhub-crew-techno-"))
            self.assertEqual(hechos["ep"], "https://acc.r2.cloudflarestorage.com")
            self.assertEqual((hechos["key"], hechos["secret"]), ("tk", hashlib.sha256(b"valor").hexdigest()))
            self.assertEqual(self.nube.get_json("biblioteca.json")["nombre"], "Crew techno")
            miembro = self.nube.get_json(f"miembros/{conn['miembro_id']}.json")
            self.assertEqual((miembro["nombre"], miembro["rol"], miembro["token_id"]), ("Ana", "manager", "tk"))
            guardado = (self.A.base / "config" / "sharing.json").read_text("utf-8")
            self.assertNotIn("valor", guardado)
            self.assertNotIn("TOKEN-API", guardado)
            c = sync.credenciales(sync.cargar_conexion())
            self.assertEqual((c["key"], c["admin_token"], c["token_id"]), ("tk", "TOKEN-API", "tk"))

    def test_crear_biblioteca_local(self):
        with self.A:
            conn = sync.crear_biblioteca_local(self.base / "otra-nube", "Local", "Ana")
            m = sync.Sharing(raw=self.A.raw)
            self.assertTrue(m.configurado)
            self.assertEqual(m.estado()["backend"], "local")
            self.assertEqual(m.estado()["biblioteca"], "Local")
            self.assertEqual(LocalStorage(self.base / "otra-nube").get_json("biblioteca.json")["creador"], "Ana")
            self.assertEqual(conn["rol"], "manager")

    def test_subida_y_bajada_en_paralelo(self):
        with self.A:
            rutas = [self.A.cancion("Hard Techno", f"Artista {i} - Tema {i}", dur=180 + i, extra=f"p{i}".encode())
                     for i in range(10)]
            ana = self.motor(self.A, "Ana")
            self.assertEqual(ana.encolar_biblioteca(), 10)
            self.assertTrue(ana.esperar_subida())
            self.assertEqual(len(self.nube.list("canciones/")), 10)
            self.assertEqual(len(self.nube.list("analisis/")), 10)
            self.assertEqual(ana.est["errores"], {})
        with self.B:
            beto = self.motor(self.B, "Beto")
            hs = [f["hash"] for f in beto.comparar()["para_bajar"]]
            self.assertEqual(len(hs), 10)
            llamadas_merge = []
            orig_merge = cache.merge

            def contar_merge(entries):
                llamadas_merge.append(len(entries))
                return orig_merge(entries)

            with mock.patch("djhub.analyzer.cache.merge", side_effect=contar_merge):
                res = beto.bajar(hs)
            self.assertEqual((res["bajadas"], res["errores"]), (10, []))
            self.assertEqual(len(res["rutas"]), 10)
            self.assertEqual(llamadas_merge, [10])                   # agrupa en lote en vez de 10 reescrituras
            self.assertEqual(beto.comparar()["contadores"]["para_bajar"], 0)
            self.assertEqual(len(rutas), 10)

    def test_sin_configurar(self):
        with self.A:
            m = sync.Sharing(raw=self.A.raw, conn=None)
            if sync.cargar_conexion() is None:
                self.assertFalse(m.configurado)
                self.assertEqual(m.encolar_subida(["x"]), 0)
                self.assertFalse(m.estado()["configurado"])
                with self.assertRaises(RuntimeError):
                    m.comparar()


if __name__ == "__main__":
    unittest.main()
