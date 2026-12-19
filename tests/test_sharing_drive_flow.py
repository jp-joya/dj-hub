"""Sharing con Google Drive de punta a punta (motor, invitaciones y rutas del servidor) sobre un Drive falso con
varias cuentas que respeta permisos. Sin red, sin credenciales reales y sin tocar `config/` ni `data/` reales."""
import os
os.environ["DJHUB_SIN_AVISOS"] = "1"   # sin avisos reales de Windows al probar
import base64
import json
import sys
import tempfile
import time
import unittest
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from fake_drive_cuentas import FakeDriveCuentas  # noqa: E402
from test_sharing import PC  # noqa: E402
import test_sharing_server as tss  # noqa: E402

from djhub.analyzer import cache  # noqa: E402
from djhub.sharing import drive, drive_login, invites, sync  # noqa: E402
from djhub.sharing import secrets as sec  # noqa: E402
from djhub.sharing.storage import AccesoDenegado, StorageError  # noqa: E402
from djhub.ui import server  # noqa: E402

SECRETO = "SECRETO-CLIENTE-123"
ANA, BETO, CARLA = "ana@example.com", "beto@example.com", "carla@example.com"
CFG = {"client_id": "cid-prueba", "client_secret": SECRETO}


def refresh(correo):
    return "R:" + correo


def b64(d: dict) -> str:
    return "djhub2:" + base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.fake = FakeDriveCuentas()
        self.patch = mock.patch.object(drive, "transport_urllib", self.fake)
        self.patch.start()
        self.avisos = []
        self.A, self.B, self.C = (PC(self.base, n) for n in ("ana", "beto", "carla"))
        for pc in (self.A, self.B, self.C):
            pc.raw["sharing"] = {"backend": "drive", "drive": dict(CFG)}

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def motor(self, pc):
        return sync.Sharing(raw=pc.raw, aviso=lambda t, c: self.avisos.append((t, c)), sleep=lambda s: None)

    def crear(self, nombre="Crew"):
        with self.A:
            conn = sync.crear_biblioteca_drive(nombre, "Ana", refresh(ANA), ANA, raw=self.A.raw)
            return conn, self.motor(self.A)

    def unir(self, pc, codigo, nombre, correo):
        with pc:
            invites.unirse_drive(codigo, nombre, refresh(correo), correo, raw=pc.raw)
            return self.motor(pc)


class TestCrearYConexion(Base):
    def test_crear_biblioteca(self):
        conn, ana = self.crear()
        self.assertEqual((conn["backend"], conn["rol"], conn["es_creador"]), ("drive", "manager", True))
        self.assertNotIn("credenciales", conn)
        self.assertEqual(self.fake.files[conn["root_id"]]["name"], "DJ hub - Crew")
        self.assertEqual(self.fake.owner[conn["root_id"]], ANA)
        with self.A:
            guardado = (Path(os.environ["DJHUB_CONFIG"]).parent / "sharing.json").read_text("utf-8")
            c = json.loads(guardado)
            self.assertNotIn("R:" + ANA, guardado)                      # el refresh token va cifrado
            self.assertEqual(sync.credenciales(c)["refresh_token"], refresh(ANA))
            self.assertEqual(sync.credenciales(c)["correo"], ANA)
            self.assertTrue(ana.configurado)
            self.assertIsInstance(ana.storage, drive.DriveStorage)
            self.assertEqual(ana.storage.get_json("biblioteca.json")["nombre"], "Crew")
            yo = ana.miembros()[0]
            self.assertEqual((yo["rol"], yo["es_creador"], yo["correo"]), ("manager", True, ANA))

    def test_sin_client_id(self):
        self.A.raw["sharing"] = {"backend": "drive", "drive": {"client_id": "", "client_secret": ""}}
        with self.A:
            with self.assertRaises(sync.DriveNoConfigurado) as cm:
                sync.crear_biblioteca_drive("Crew", "Ana", refresh(ANA), ANA, raw=self.A.raw)
            self.assertEqual(str(cm.exception), "Falta configurar Google Drive en DJ hub")
        self.assertEqual(self.fake.log, [])                              # ni una llamada
        # con la conexión ya guardada pero sin client_id: el motor lo dice sin romperse
        self.A.raw["sharing"] = {"backend": "drive", "drive": dict(CFG)}
        self.crear()
        self.A.raw["sharing"] = {"backend": "drive"}
        with self.A:
            self.assertEqual(self.motor(self.A).error, "Falta configurar Google Drive en DJ hub")
        # en instalación real (sin DJHUB_DATA), usa el respaldo de config.example.json si config.json es vieja
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DJHUB_DATA", None)
            with mock.patch("djhub.config.example", return_value={"sharing": {"drive": dict(CFG)}}):
                self.assertEqual(sync.drive_config({"sharing": {"backend": "r2"}}), (CFG["client_id"], CFG["client_secret"]))

    def test_refresh_rotado_se_guarda(self):
        conn, _ = self.crear()
        self.fake.rotar = True
        with self.A:
            c = sync.cargar_conexion()
            st = sync.storage_de(c, self.A.raw)
            st.list("")                                                  # fuerza renovar el token
            nuevo = sync.credenciales(sync.cargar_conexion())
            self.assertTrue(nuevo["refresh_token"].endswith(":v1") or ":v" in nuevo["refresh_token"])
            self.assertEqual(nuevo["correo"], ANA)


class TestInvitaciones(Base):
    def test_codigo_sin_secretos_y_permiso(self):
        conn, ana = self.crear()
        with self.A:
            cod = ana.invitar("producer", correo="Beto@Example.com")
        self.assertTrue(cod.startswith("djhub2:"))
        d = invites.decodificar_codigo(cod)
        self.assertEqual((d["root_id"], d["rol"], d["nombre_biblioteca"]), (conn["root_id"], "producer", "Crew"))
        crudo = base64.urlsafe_b64decode(cod[7:] + "=" * (-len(cod[7:]) % 4)).decode()
        for secreto in (SECRETO, "R:", "token", "secret", "key"):
            self.assertNotIn(secreto, crudo)
        self.assertEqual(set(json.loads(crudo)), {"v", "root_id", "nombre_biblioteca", "rol", "id_invitacion"})
        perm = self.fake.perms[conn["root_id"]][0]
        self.assertEqual((perm["role"], perm["emailAddress"]), ("writer", BETO))
        self.assertTrue(any("/permissions" in u and "sendNotificationEmail=false" in u for _m, u in self.fake.log))
        with self.A:
            m = next(x for x in ana.miembros() if not x["es_creador"])
            self.assertEqual((m["rol"], m["correo"]), ("producer", BETO))
            crudo_m = ana.storage.get_json(f"miembros/{m['id']}.json")
            self.assertEqual(crudo_m["permission_id"], perm["id"])

    def test_correos_y_roles_invalidos(self):
        _, ana = self.crear()
        with self.A:
            for malo in ("", None, "sin-arroba", "a@b", "a b@c.com", "x@y.com, z@w.com"):
                with self.assertRaises(ValueError):
                    ana.invitar("listener", correo=malo)
            with self.assertRaises(ValueError):
                ana.invitar("dios", correo=BETO)
            with self.assertRaises(ValueError) as cm:
                ana.invitar("listener", correo="x@sin-google.test")
            self.assertIn("cuenta de Google", str(cm.exception))
            ana.invitar("listener", correo=BETO)
            with self.assertRaises(ValueError):                           # ya tiene acceso
                ana.invitar("producer", correo=BETO)

    def test_solo_manager_invita(self):
        conn, ana = self.crear()
        with self.A:
            cod = ana.invitar("producer", correo=BETO)
        beto = self.unir(self.B, cod, "Beto", BETO)
        with self.B:
            with self.assertRaises(PermissionError):
                beto.invitar("listener", correo=CARLA)

    def test_solo_creador_invita_si_drive_no_deja_compartir(self):
        self.fake.writers_comparten = False
        _, ana = self.crear()
        with self.A:
            cod = ana.invitar("manager", correo=BETO)
        beto = self.unir(self.B, cod, "Beto", BETO)
        with self.B:
            self.assertEqual(beto.rol, "manager")
            with self.assertRaises(PermissionError) as cm:
                beto.invitar("listener", correo=CARLA)
            self.assertEqual(str(cm.exception), "Solo quien creó la biblioteca puede invitar")

    def test_codigos_malformados(self):
        ok = {"v": 2, "root_id": "FAKE-id-0000000001", "nombre_biblioteca": "Crew", "rol": "listener",
              "id_invitacion": "0123456789ab"}
        invites.decodificar_codigo(b64(ok))
        malos = [
            {**ok, "v": 1}, {**ok, "root_id": "../etc/passwd"}, {**ok, "root_id": "corto"}, {**ok, "root_id": 5},
            {**ok, "root_id": "a" * 101}, {**ok, "id_invitacion": "XYZ"}, {**ok, "id_invitacion": "0123456789AB"},
            {**ok, "rol": "dios"}, {**ok, "rol": None}, {**ok, "nombre_biblioteca": ""},
            {**ok, "nombre_biblioteca": "x" * 101}, {**ok, "nombre_biblioteca": "a\nb"}, {**ok, "nombre_biblioteca": 3},
            {**ok, "extra": 1}, {**ok, "es_para_mi": "si"}, {**ok, "nombre": "x" * 61},
        ]
        for m in malos:
            with self.assertRaises(invites.CodigoInvalido, msg=str(m)):
                invites.decodificar_codigo(b64(m))
        for texto in ("djhub2:", "djhub2:###", "djhub2:" + "A" * 10, "djhub2:" + "A" * 5000, "otro:abc", "",
                      "djhub2:" + base64.urlsafe_b64encode(b"[1,2]").decode()):
            with self.assertRaises(invites.CodigoInvalido):
                invites.decodificar_codigo(texto)
        with self.assertRaises(invites.CodigoInvalido):                  # el unirse de Cloudflare no acepta Drive
            invites.unirse(b64(ok), "Beto")

    def test_djhub1_sigue_decodificando(self):
        d = {"v": 1, "backend": "local", "local_dir": "x", "key": "k", "secret": "s", "rol": "listener",
             "nombre_biblioteca": "Crew", "miembro_id": "m1", "clave_miembro": "c"}
        cod = "djhub1:" + base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
        self.assertEqual(invites.decodificar_codigo(cod)["nombre_biblioteca"], "Crew")


class TestCicloCompleto(Base):
    def cancion(self, nombre="Artista Uno - Tema Uno"):
        return self.A.cancion("Hard Techno", nombre, dur=200)

    def test_ciclo_completo(self):
        conn, ana = self.crear()
        root = conn["root_id"]
        with self.A:
            p1 = self.cancion()
            cod = ana.invitar("producer", correo=BETO)
            mid = invites.decodificar_codigo(cod)["miembro_id"]
            self.assertEqual(ana.encolar_biblioteca(), 1)
            self.assertTrue(ana.esperar_subida())
            self.assertEqual(len(ana.storage.list("canciones/")), 1)
            self.assertEqual(len(ana.storage.list("analisis/")), 1)

        # el invitado se une con SU cuenta
        beto = self.unir(self.B, cod, "Beto", BETO)
        self.assertEqual((beto.rol, beto.conn["backend"], beto.conn["root_id"]), ("producer", "drive", root))
        with self.B:
            r = beto.comparar()
            self.assertEqual(r["contadores"]["para_bajar"], 1)
            res = beto.bajar([f["hash"] for f in r["para_bajar"]])
            self.assertEqual((res["bajadas"], res["errores"]), (1, []))
            dest = self.B.musica / "Sin clasificar" / "Artista Uno - Tema Uno.m4a"
            self.assertEqual(dest.read_bytes(), p1.read_bytes())
            self.assertEqual(cache.load()[str(dest)]["bpm"], 150.0)
            nombres = {m["nombre"] for m in beto.miembros()}
            self.assertEqual(nombres, {"Ana", "Beto"})

        # cambio de rol: inmediato, sin gracia
        with self.A:
            r = ana.cambiar_rol(mid, "listener")
            self.assertEqual((r["rol"], r["gracia_dias"]), ("listener", 0))
            self.assertEqual(self.fake.perms[root][0]["role"], "reader")
            with self.assertRaises(ValueError):
                ana.cambiar_rol(mid, "listener")                          # ya tiene ese rol
        with self.B:
            self.assertTrue(beto.adoptar_credenciales())
            self.assertEqual(beto.rol, "listener")
            self.assertEqual(sync.cargar_conexion()["rol"], "listener")
            with self.assertRaises(AccesoDenegado):                       # ya no puede escribir
                beto.storage.put_json("usuarios/Beto/prueba.json", {})
            self.assertEqual(beto.comparar()["contadores"]["en_ambos"], 1)
        with self.A:
            ana.cambiar_rol(mid, "producer")
            self.assertEqual(self.fake.perms[root][0]["role"], "writer")
            ana.cambiar_rol(mid, "manager")                               # writer -> writer: sin tocar el permiso
            self.assertEqual(self.fake.perms[root][0]["role"], "writer")
            self.assertEqual(next(m for m in ana.miembros() if m["id"] == mid)["rol"], "manager")
            with self.assertRaises(PermissionError):
                ana.cambiar_rol(conn["miembro_id"], "listener")           # al creador no

        # revocar: el invitado pierde el acceso, incluido el caso del `parents` sin acceso (lista vacía)
        with self.A:
            ana.revocar(mid)
            self.assertEqual(self.fake.perms[root], [])
            self.assertEqual([m["id"] for m in ana.miembros()], [conn["miembro_id"]])
        with self.B:
            with self.assertRaises(AccesoDenegado) as cm:
                beto.storage.list("canciones/")                           # files.list de un padre sin acceso: []
            self.assertEqual(str(cm.exception), "Ya no tienes acceso a esta biblioteca")
            with self.assertRaises(AccesoDenegado):
                beto.storage.get_json("biblioteca.json")
            with self.assertRaises(AccesoDenegado):
                beto.storage.exists("canciones/x.m4a")
            self.assertIsNone(beto.revisar())
            self.assertEqual(beto.error, "Tu acceso fue revocado")
            self.assertTrue(any("revocado" in c for _t, c in self.avisos))

    def test_invitado_con_otra_cuenta(self):
        _, ana = self.crear()
        with self.A:
            cod = ana.invitar("listener", correo=BETO)
        with self.C:
            with self.assertRaises(invites.CodigoInvalido) as cm:
                invites.unirse_drive(cod, "Carla", refresh(CARLA), CARLA, raw=self.C.raw)
            self.assertIn("no tiene acceso", str(cm.exception))
            self.assertIsNone(sync.cargar_conexion())                     # no dejó nada guardado

    def test_invitacion_revocada_antes_de_unirse(self):
        conn, ana = self.crear()
        with self.A:
            cod = ana.invitar("listener", correo=BETO)
            ana.revocar(invites.decodificar_codigo(cod)["miembro_id"])
        with self.B:
            with self.assertRaises(invites.CodigoInvalido):
                invites.unirse_drive(cod, "Beto", refresh(BETO), BETO, raw=self.B.raw)

    def test_listener_se_une_y_no_escribe(self):
        _, ana = self.crear()
        with self.A:
            cod = ana.invitar("listener", correo=BETO)
        beto = self.unir(self.B, cod, "Beto", BETO)
        with self.B:
            self.assertFalse(beto.puede_subir())
            with self.assertRaises(AccesoDenegado):
                beto.storage.put_json("miembros/otro.json", {})
            self.assertEqual(beto.comparar()["contadores"]["para_bajar"], 0)

    def test_nombre_en_uso_y_sin_nombre(self):
        _, ana = self.crear()
        with self.A:
            cod = ana.invitar("listener", correo=BETO)
        with self.B:
            with self.assertRaises(invites.NombreEnUso):
                invites.unirse_drive(cod, "ana", refresh(BETO), BETO, raw=self.B.raw)
            with self.assertRaises(ValueError):
                invites.unirse_drive(cod, "", refresh(BETO), BETO, raw=self.B.raw)

    def test_es_para_mi_en_otro_pc(self):
        conn, ana = self.crear()
        with self.A:
            cod = ana.invitar("producer", es_para_mi=True)
            self.assertEqual(self.fake.perms.get(conn["root_id"], []), [])      # tu cuenta ya tiene acceso
        otro = self.unir(self.B, cod, None, ANA)
        with self.B:
            self.assertEqual((otro.mi_nombre, otro.rol), ("Ana", "manager"))

    def test_sesion_caducada(self):
        _, ana = self.crear()
        self.fake.refresh_invalidos.add(refresh(ANA))
        with self.A:
            ana2 = self.motor(self.A)
            with self.assertRaises(drive.SesionCaducada):
                ana2.storage.list("")
            self.assertIsNone(ana2.revisar())
            self.assertEqual(ana2.error, sync.SESION_CADUCADA)
        self.fake.refresh_invalidos.clear()
        with self.A:
            conn = sync.reconectar_drive(refresh(ANA), ANA, raw=self.A.raw)
            self.assertEqual(conn["backend"], "drive")
        with self.B:                                                       # otra cuenta sin acceso no reconecta
            sync.guardar_conexion(sync_conn(self.A))
            with self.assertRaises(AccesoDenegado):
                sync.reconectar_drive(refresh(BETO), BETO, raw=self.B.raw)


def sync_conn(pc):
    with pc:
        return sync.cargar_conexion()


# ============================================================ servidor
class ServidorDrive(tss.SharingServidor):
    def setUp(self):
        self.fake = FakeDriveCuentas()
        self.p_transport = mock.patch.object(drive, "transport_urllib", self.fake)
        self.p_transport.start()
        self.abiertas = []
        self.p_nav = mock.patch.object(server, "_abrir_navegador", lambda url: self.abiertas.append(url))
        self.p_nav.start()
        super().setUp()

    def tearDown(self):
        super().tearDown()
        self.p_nav.stop()
        self.p_transport.stop()
        server._DRIVE_LOGIN = None

    def pc(self, nombre, backend="drive", drive_cfg=CFG):
        pc = super().pc(nombre, backend)
        cfg = Path(pc.env["DJHUB_CONFIG"])
        raw = json.loads(cfg.read_text("utf-8"))
        if drive_cfg is not None:
            raw["sharing"]["drive"] = dict(drive_cfg)
        cfg.write_text(json.dumps(raw), "utf-8")
        return pc

    def login(self, correo, abrir=False):
        r = self.post("/api/sharing/drive/iniciar", {"abrir": abrir})
        self.assertTrue(r["ok"], r)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(r["url"]).query).items()}
        self.assertEqual(q["client_id"], CFG["client_id"])
        self.assertNotIn("client_secret", q)
        self.assertEqual(self.get("/api/sharing/drive/estado")["estado"], "esperando")
        url = f"{q['redirect_uri']}?code=C:{correo}&state={q['state']}"
        urllib.request.urlopen(url, timeout=5).read()
        for _ in range(100):
            e = self.get("/api/sharing/drive/estado")
            if e["estado"] != "esperando":
                return e
            time.sleep(0.05)
        self.fail("el login no terminó")

    def todo_sin_secretos(self, *respuestas):
        txt = json.dumps(respuestas)
        for s in (SECRETO, "R:" + ANA, "R:" + BETO, "refresh", "access_token"):
            self.assertNotIn(s, txt)

    def test_ciclo_por_http(self):
        self.assertEqual(self.get("/api/sharing/drive/estado"),
                         {"ok": True, "configurado": True, "estado": "inactivo", "correo": None})
        self.assertFalse(self.post("/api/sharing/drive/crear", {"nombre_bib": "Crew", "mi_nombre": "Ana"})["ok"])
        e = self.login(ANA)
        self.assertEqual((e["estado"], e["correo"]), ("listo", ANA))
        c = self.post("/api/sharing/drive/crear", {"nombre_bib": "Crew", "mi_nombre": "Ana"})
        self.assertTrue(c["ok"], c)
        self.assertEqual(c["estado"]["backend"], "drive")
        self.assertEqual(self.get("/api/sharing/drive/estado")["estado"], "inactivo")      # el login se consumió
        self.assertTrue(self.post("/api/sharing/drive/iniciar", {"abrir": False})["ok"])  # (login nuevo, sin usar)
        self.post("/api/sharing/drive/cancelar")
        self.assertEqual(self.get("/api/sharing/drive/estado")["estado"], "inactivo")
        mal = self.post("/api/sharing/drive/invitar", {"correo": "no-es-correo", "rol": "listener"})
        self.assertFalse(mal["ok"])
        inv = self.post("/api/sharing/drive/invitar", {"correo": BETO, "rol": "producer"})
        self.assertTrue(inv["ok"] and inv["codigo"].startswith("djhub2:"), inv)
        dec = self.post("/api/sharing/decodificar", {"codigo": inv["codigo"]})
        self.assertEqual((dec["backend"], dec["rol"], dec["nombre_biblioteca"]), ("drive", "producer", "Crew"))
        mid = invites.decodificar_codigo(inv["codigo"])["miembro_id"]
        miembros = self.get("/api/sharing/miembros")["miembros"]
        self.assertEqual({m["correo"] for m in miembros}, {ANA, BETO})

        # Beto: login con su cuenta y unirse
        beto = self.pc("beto")
        self.activar(beto)
        self.assertFalse(self.post("/api/sharing/drive/unirse", {"codigo": inv["codigo"], "mi_nombre": "Beto"})["ok"])
        e = self.login(BETO)
        self.assertEqual(e["correo"], BETO)
        u = self.post("/api/sharing/drive/unirse", {"codigo": inv["codigo"], "mi_nombre": "Beto"})
        self.assertTrue(u["ok"], u)
        self.assertEqual((u["estado"]["rol"], u["estado"]["backend"]), ("producer", "drive"))
        self.assertFalse(self.post("/api/sharing/drive/invitar", {"correo": CARLA, "rol": "listener"})["ok"])
        self.assertTrue(self.post("/api/sharing/comparar")["ok"])

        # Ana revoca y Beto pierde el acceso
        self.activar(self.ana)
        self.assertTrue(self.post("/api/sharing/drive/revocar", {"id": mid})["ok"])
        self.activar(beto)
        r = self.post("/api/sharing/comparar")
        self.assertFalse(r["ok"])
        self.assertEqual(r["codigo"], "revocado")
        self.todo_sin_secretos(e, c, inv, dec, miembros, u, r)

    def test_estado_con_correo_codigo_de_error_y_sin_secretos(self):
        self.login(ANA)
        self.post("/api/sharing/drive/crear", {"nombre_bib": "Crew", "mi_nombre": "Ana"})
        g = self.get("/api/sharing")
        self.assertEqual((g["correo"], g["error"], g["error_codigo"]), (ANA, None, None))
        self.assertEqual(server.get_state()["sharing"]["correo"], ANA)
        self.post("/api/sharing/comparar")
        g = self.get("/api/sharing")
        self.assertIsNone(g["comparar"]["limite_bytes"])               # sin el límite de 10 GB de Cloudflare
        self.fake.refresh_invalidos.add("R:" + ANA)
        self.activar(self.ana)
        self.assertEqual(self.post("/api/sharing/comparar")["codigo"], "drive_sesion_caducada")
        s = sync.instancia()
        s.revisar()
        g = self.get("/api/sharing")
        self.assertEqual((g["error"], g["error_codigo"]), (sync.SESION_CADUCADA, "drive_sesion_caducada"))
        s.error = "Tu acceso fue revocado"
        self.assertEqual(self.get("/api/sharing")["error_codigo"], "acceso_revocado")
        resp = [self.get("/api/sharing"), self.get("/api/sharing/miembros"), self.get("/api/sharing/drive/estado"),
                server.get_state()["sharing"]]
        self.todo_sin_secretos(*resp)
        self.assertNotIn("client_secret", json.dumps(resp))

    def test_sin_client_id(self):
        sin = self.pc("sin", drive_cfg=None)
        self.activar(sin)
        self.assertFalse(self.get("/api/sharing/drive/estado")["configurado"])
        r = self.post("/api/sharing/drive/iniciar", {"abrir": False})
        self.assertEqual((r["ok"], r["codigo"], r["error"]),
                         (False, "drive_sin_configurar", "Falta configurar Google Drive en DJ hub"))
        self.assertEqual(self.abiertas, [])

    def test_iniciar_abre_el_navegador_y_cancela_el_anterior(self):
        r = self.post("/api/sharing/drive/iniciar")
        self.assertEqual(self.abiertas, [r["url"]])
        self.assertTrue(r["url"].startswith(drive.AUTH_URL))
        self.post("/api/sharing/drive/iniciar", {"abrir": False})
        self.assertEqual(self.get("/api/sharing/drive/estado")["estado"], "esperando")

    def test_login_con_error_de_google(self):
        r = self.post("/api/sharing/drive/iniciar", {"abrir": False})
        q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(r["url"]).query).items()}
        try:
            urllib.request.urlopen(f"{q['redirect_uri']}?error=access_denied&state={q['state']}", timeout=5).read()
        except Exception:                                                # noqa: BLE001 (responde 400)
            pass
        for _ in range(100):
            e = self.get("/api/sharing/drive/estado")
            if e["estado"] != "esperando":
                break
            time.sleep(0.05)
        self.assertEqual(e["estado"], "error")
        self.assertEqual(e["error"], "Se canceló el inicio de sesión con Google")
        self.assertFalse(self.post("/api/sharing/drive/crear", {"nombre_bib": "X", "mi_nombre": "Y"})["ok"])

    def test_entradas_invalidas(self):
        self.login(ANA)
        for cuerpo in ({}, {"nombre_bib": 5, "mi_nombre": "Ana"}, {"nombre_bib": "x" * 101, "mi_nombre": "Ana"},
                       {"nombre_bib": "Crew", "mi_nombre": ""}):
            self.assertFalse(self.post("/api/sharing/drive/crear", cuerpo)["ok"], cuerpo)
        self.assertEqual(self.get("/api/sharing/drive/estado")["estado"], "listo")      # un error no gasta el login
        self.assertTrue(self.post("/api/sharing/drive/crear", {"nombre_bib": "Crew", "mi_nombre": "Ana"})["ok"])
        for cuerpo in ({"correo": 5, "rol": "listener"}, {"rol": "listener"}, {"correo": BETO, "rol": "dios"}):
            self.assertFalse(self.post("/api/sharing/drive/invitar", cuerpo)["ok"], cuerpo)
        self.assertFalse(self.post("/api/sharing/drive/nada")["ok"])
        self.assertFalse(self.get("/api/sharing/drive/nada")["ok"])

    def test_reconectar(self):
        self.login(ANA)
        self.post("/api/sharing/drive/crear", {"nombre_bib": "Crew", "mi_nombre": "Ana"})
        self.fake.refresh_invalidos.add("R:" + ANA)
        self.activar(self.ana)                                           # reabre la app: lee la conexión
        r = self.post("/api/sharing/comparar")
        self.assertEqual((r["ok"], r["codigo"]), (False, "drive_sesion_caducada"))
        self.fake.refresh_invalidos.clear()
        self.login(ANA)
        self.assertTrue(self.post("/api/sharing/drive/reconectar")["ok"])
        self.assertTrue(self.post("/api/sharing/comparar")["ok"])


for _n in dir(tss.SharingServidor):                      # no repetir las pruebas heredadas del servidor local
    if _n.startswith("test_") and _n not in ServidorDrive.__dict__:
        setattr(ServidorDrive, _n, None)


if __name__ == "__main__":
    unittest.main()
