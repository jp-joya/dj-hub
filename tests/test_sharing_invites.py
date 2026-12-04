"""Sharing: invitaciones, roles, miembros y ediciones. Varios «PCs» (carpetas temporales) contra la misma nube local.

Con `backend: local` los accesos son falsos pero se comportan como los de R2: un acceso de lectura no escribe y uno
revocado deja de funcionar.
"""
import os
os.environ.setdefault("DJHUB_SIN_AVISOS", "1")   # sin avisos reales de Windows al probar
import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from test_sharing import GRUPOS, PC, FakeCF, ok  # noqa: E402

from djhub.analyzer import cache  # noqa: E402
from djhub.sharing import cloudflare as cfm  # noqa: E402
from djhub.sharing import edits, invites, sync  # noqa: E402
from djhub.sharing.storage import AccesoDenegado, LocalStorage  # noqa: E402


def sin_esperas(s):
    return None


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.carpeta = self.base / "nube"
        self.avisos = []
        self.pcs = {}
        self.A = self.pc("ana")
        with self.A:
            sync.crear_biblioteca_local(self.carpeta, "Crew", "Ana")
            self.ana = self.motor(self.A)

    def tearDown(self):
        self.tmp.cleanup()

    def pc(self, nombre):
        self.pcs[nombre] = PC(self.base, nombre)
        return self.pcs[nombre]

    def motor(self, pc):
        return sync.Sharing(raw=pc.raw, aviso=lambda t, c: self.avisos.append(c), sleep=sin_esperas)

    def unir(self, nombre, codigo, mi_nombre=None):
        pc = self.pc(nombre)
        with pc:
            invites.unirse(codigo, mi_nombre, sleep=sin_esperas)
            return pc, self.motor(pc)

    def invitar(self, rol, nombre=None, para_mi=False, quien=None):
        quien = quien or (self.A, self.ana)
        with quien[0]:
            return quien[1].invitar(rol, para_mi, nombre)

    def cuenta(self, nombre="Beto", rol="listener"):
        """-> (pc, motor, id del miembro)"""
        codigo = self.invitar(rol, nombre)
        pc, m = self.unir(nombre.lower(), codigo, nombre)
        return pc, m, invites.decodificar_codigo(codigo)["miembro_id"]

    def nube(self):
        return LocalStorage(self.carpeta)

    def registro(self):
        return json.loads((self.carpeta / ".tokens.json").read_text())


class Invitaciones(Base):
    def test_codigo_listener_y_unirse(self):
        codigo = self.invitar("listener", "Beto")
        self.assertTrue(codigo.startswith("djhub1:"))
        d = invites.decodificar_codigo(codigo)
        self.assertEqual((d["rol"], d["nombre"], d["es_para_mi"], d["nombre_biblioteca"]), ("listener", "Beto", False, "Crew"))
        self.assertNotIn("admin_token", d)
        self.assertEqual(self.registro()[d["token_id"]], "read")
        pc, beto = self.unir("beto", codigo, "Beto")
        with pc:
            self.assertTrue(beto.configurado)
            self.assertEqual((beto.rol, beto.mi_nombre), ("listener", "Beto"))
            self.assertNotIn(d["secret"], (pc.base / "config" / "sharing.json").read_text("utf-8"))   # cifrado
            self.assertFalse(beto.estado()["puede_invitar"])
            with self.assertRaises(PermissionError):
                beto.invitar("listener")
            with self.assertRaises(AccesoDenegado):
                beto.storage.put_json("x.json", {})                   # solo lectura
            self.assertEqual(beto.storage.get_json("biblioteca.json")["nombre"], "Crew")
            self.assertEqual(beto.encolar_subida(["x"]), 0)
            self.assertEqual(beto.comparar()["contadores"]["nube"], 0)

    def test_producer_sube_y_deja_su_nombre(self):
        pc, carla, mid = self.cuenta("Carla", "producer")
        with pc:
            p = pc.cancion("Acid", "Carla Dj - Tema Acid")
            self.assertEqual(carla.encolar_subida([str(p)]), 1)
            self.assertTrue(carla.esperar_subida())
        self.assertEqual(len(self.nube().list("canciones/")), 1)
        self.assertEqual(self.nube().get_json(f"miembros/{mid}.json")["nombre"], "Carla")
        self.assertIn("unido", self.nube().get_json(f"miembros/{mid}.json"))

    def test_manager_invita_y_ve_miembros(self):
        pc, dani, mid = self.cuenta("Dani", "manager")
        d = invites.decodificar_codigo(self.invitar("manager", "Otro"))
        self.assertTrue(d["admin_token"])
        with pc:
            self.assertTrue(dani.estado()["puede_invitar"])
            codigo = dani.invitar("listener", nombre="Eva")                   # un manager que no es el creador
            self.assertEqual(invites.decodificar_codigo(codigo)["rol"], "listener")
            nombres = {m["nombre"]: m for m in dani.miembros()}
            self.assertEqual(nombres["Ana"]["es_creador"], True)
            self.assertEqual(nombres["Dani"]["soy_yo"], True)
            self.assertEqual(dani.estado()["miembros"], dani.miembros(refrescar=False))
        with self.A:
            self.assertEqual(self.ana.estado()["miembros"], None)       # aún sin cargar: se llena con miembros()
            self.assertGreaterEqual(len(self.ana.miembros()), 3)
            self.assertEqual(len(self.ana.estado()["miembros"]), len(self.ana.miembros(False)))

    def test_es_para_mi(self):
        codigo = self.invitar("listener", "Otro", para_mi=True)         # rol y nombre se ignoran: son los tuyos
        d = invites.decodificar_codigo(codigo)
        self.assertEqual((d["rol"], d["nombre"], d["es_para_mi"]), ("manager", "Ana", True))
        pc, ana2 = self.unir("ana2", codigo)                            # sin escribir el nombre
        with pc:
            self.assertEqual((ana2.mi_nombre, ana2.rol, ana2.conn["es_para_mi"]), ("Ana", "manager", True))
            self.assertTrue(ana2.estado()["puede_invitar"])
        self.assertTrue(any(m["es_para_mi"] for m in self.nube_miembros()))

    def nube_miembros(self):
        with self.A:
            return self.ana.miembros()

    def test_nombre_en_uso(self):
        codigo = self.invitar("listener")
        pc = self.pc("intruso")
        with pc:
            with self.assertRaises(invites.NombreEnUso):
                invites.unirse(codigo, "ana", sleep=sin_esperas)
            self.assertIsNone(sync.cargar_conexion())                   # no quedó nada guardado
            with self.assertRaises(ValueError):
                invites.unirse(codigo, "  ", sleep=sin_esperas)

    def test_codigos_invalidos(self):
        bueno = self.invitar("listener", "Beto")
        d = invites.decodificar_codigo(bueno)

        def cod(**cambios):
            x = {**d, **cambios}
            return "djhub1:" + base64.urlsafe_b64encode(json.dumps(x).encode()).decode()
        for malo in ("", "hola", "djhub1:", "djhub1:@@@", "djhub2:" + bueno[7:], bueno[:-6],
                     cod(v=2), cod(rol="dios"), cod(key=""), cod(local_dir=None),
                     cod(backend="r2", cuenta="a", bucket="b", endpoint="http://evil.example.com"),
                     cod(backend="r2", cuenta="a", bucket="b", endpoint="https://evil.example.com"),
                     cod(rol="manager")):
            with self.assertRaises(invites.CodigoInvalido, msg=malo[:40]):
                invites.decodificar_codigo(malo)
        with self.pc("x"):
            with self.assertRaises(invites.CodigoInvalido):
                invites.unirse(cod(token_id="local-no-existe", key="local-no-existe"), "Z", sleep=sin_esperas)

    def test_invitar_con_cloudflare_falso(self):
        """Backend R2: el manager crea el token limitado al bucket por la API (transporte falso)."""
        creados = []

        def crear(body):
            creados.append(body)
            return ok({"id": f"tk{len(creados)}", "value": f"v{len(creados)}"})
        t = FakeCF({("GET", "/user/tokens/permission_groups"): ok(GRUPOS), ("POST", "/user/tokens"): crear,
                    ("DELETE", "/user/tokens/tk1"): ok({}), ("DELETE", "/user/tokens/tk2"): ok({})})
        conn = {"backend": "r2", "rol": "manager", "mi_nombre": "Ana", "nombre_biblioteca": "Crew", "miembro_id": "m0",
                "es_creador": True, "cuenta": "acc", "bucket": "bkt", "endpoint": "https://acc.r2.cloudflarestorage.com",
                "credenciales": invites.sec.protect_json({"key": "k", "secret": "s", "admin_token": "ADMIN"})}
        with self.A:
            m = sync.Sharing(raw=self.A.raw, conn=conn, storage=self.nube(), sleep=sin_esperas)
            m.cf_factory = lambda: cfm.Cloudflare("ADMIN", t)
            d = invites.decodificar_codigo(m.invitar("listener", nombre="Beto"))
            self.assertEqual((d["cuenta"], d["bucket"], d["key"]), ("acc", "bkt", "tk1"))
            self.assertEqual(d["secret"], cfm.s3_creds("tk1", "v1")[1])
            self.assertEqual(creados[0]["policies"][0]["permission_groups"], [{"id": "g-read"}])
            d2 = invites.decodificar_codigo(m.invitar("manager", nombre="Dani"))
            self.assertEqual((d2["admin_token"], creados[1]["policies"][0]["permission_groups"]), ("ADMIN", [{"id": "g-write"}]))
            m.revocar(d["miembro_id"])
            self.assertEqual([x for x in t.llamadas if x[0] == "DELETE"][-1][1], "/user/tokens/tk1")


class Roles(Base):
    def test_cambiar_rol_con_ack(self):
        pc, beto, mid = self.cuenta("Beto", "listener")
        with pc:
            viejo = sync.credenciales(sync.cargar_conexion())["token_id"]
        with self.A:
            r = self.ana.cambiar_rol(mid, "producer")
            self.assertEqual(r["gracia_dias"], 7)
            self.assertEqual(self.ana.procesar_cambios_de_rol(), [])    # sin ack y dentro de la gracia: el viejo sigue
            self.assertIn(viejo, self.registro())
            self.assertTrue(any(m["cambio_pendiente"] for m in self.ana.miembros()))
        with pc:
            self.assertEqual(beto.rol, "listener")
            self.assertTrue(beto.adoptar_credenciales())                # al sincronizar, solo
            self.assertEqual(beto.rol, "producer")
            self.assertEqual(sync.cargar_conexion()["rol"], "producer")  # y quedó guardado
            self.assertFalse(beto.adoptar_credenciales())               # ya adoptadas
            p = pc.cancion("Acid", "Beto Dj - Tema Beto")
            self.assertEqual(beto.encolar_subida([str(p)]), 1)
            self.assertTrue(beto.esperar_subida())
        self.assertTrue(self.nube().exists(f"miembros/{mid}.ack"))      # ack con el token nuevo (escribe)
        with self.A:
            self.assertEqual(self.ana.procesar_cambios_de_rol(), [mid])
            self.assertNotIn(viejo, self.registro())                    # el viejo se revocó
            m = self.nube().get_json(f"miembros/{mid}.json")
            self.assertEqual(m["rol"], "producer")
            self.assertNotIn("token_viejo", m)
            self.assertNotIn("credenciales_nuevas", m)
            self.assertFalse(self.nube().exists(f"miembros/{mid}.ack"))
            self.assertEqual(self.ana.procesar_cambios_de_rol(), [])
        with pc:
            self.assertIsNotNone(beto.revisar())                        # sigue entrando con las nuevas

    def test_bajar_de_rol_deja_ack_con_el_acceso_viejo(self):
        pc, carla, mid = self.cuenta("Carla", "producer")
        with self.A:
            self.ana.cambiar_rol(mid, "listener")
        with pc:
            self.assertTrue(carla.adoptar_credenciales())
            self.assertEqual(carla.rol, "listener")
            with self.assertRaises(AccesoDenegado):
                carla.storage.put_json("x.json", {})
        self.assertTrue(self.nube().exists(f"miembros/{mid}.ack"))      # lo escribió con el acceso viejo (escritura)

    def test_subir_a_manager_trae_el_token_de_administracion(self):
        pc, beto, mid = self.cuenta("Beto", "listener")
        with self.A:
            self.ana.cambiar_rol(mid, "manager")
        with pc:
            self.assertTrue(beto.adoptar_credenciales())
            self.assertTrue(sync.credenciales(beto.conn)["admin_token"])
            self.assertTrue(beto.estado()["puede_invitar"])
            beto.invitar("listener", nombre="Zeta")

    def test_gracia_de_siete_dias(self):
        pc, beto, mid = self.cuenta("Beto", "listener")
        with pc:
            viejo = sync.credenciales(sync.cargar_conexion())["token_id"]
        with self.A:
            self.ana.cambiar_rol(mid, "producer")

            def fechar(dias):
                m = self.nube().get_json(f"miembros/{mid}.json")
                import datetime
                m["cambio"] = (datetime.datetime.now().astimezone() - datetime.timedelta(days=dias)).isoformat()
                self.nube().put_json(f"miembros/{mid}.json", m)
            fechar(6)
            self.assertEqual(self.ana.procesar_cambios_de_rol(), [])
            self.ana.set_ajuste("gracia_rol_dias", 7)
            fechar(8)
            self.assertEqual(self.ana.procesar_cambios_de_rol(), [mid])
            self.assertNotIn(viejo, self.registro())
        with pc:                                                         # nunca adoptó: su acceso viejo ya no sirve
            self.assertIsNone(beto.revisar())
            self.assertEqual(beto.estado()["error"], "Tu acceso fue revocado")

    def test_llaves_nuevas_alteradas_no_se_adoptan(self):
        pc, beto, mid = self.cuenta("Beto", "listener")
        with self.A:
            self.ana.cambiar_rol(mid, "producer")
        m = self.nube().get_json(f"miembros/{mid}.json")
        c = m["credenciales_nuevas"]
        m["credenciales_nuevas"] = c[:-4] + ("AAAA" if not c.endswith("AAAA") else "BBBB")
        self.nube().put_json(f"miembros/{mid}.json", m)
        with pc:
            self.assertFalse(beto.adoptar_credenciales())
            self.assertEqual(beto.rol, "listener")
            self.assertIn("no son auténticas", beto.estado()["error"])

    def test_revocar(self):
        pc, carla, mid = self.cuenta("Carla", "producer")
        with self.A:
            tid = self.nube().get_json(f"miembros/{mid}.json")["token_id"]
            self.assertIn(tid, self.registro())
            self.ana.revocar(mid)
            self.assertNotIn(tid, self.registro())
            self.assertFalse(self.nube().exists(f"miembros/{mid}.json"))
            self.assertNotIn(mid, [m["id"] for m in self.ana.miembros()])
        with pc:
            self.assertIsNone(carla.revisar())
            self.assertEqual(carla.estado()["error"], "Tu acceso fue revocado")
            self.assertIn("revocado", self.avisos[-1])
            with self.assertRaises(AccesoDenegado):
                carla.storage.list("")

    def test_el_creador_no_se_revoca_ni_cambia(self):
        pc, dani, mid = self.cuenta("Dani", "manager")
        ana_id = self.ana.conn["miembro_id"]
        with pc:
            with self.assertRaises(PermissionError):
                dani.revocar(ana_id)
            with self.assertRaises(PermissionError):
                dani.cambiar_rol(ana_id, "listener")
            with self.assertRaises(PermissionError):
                dani.revocar(mid)                                        # ni a sí mismo
            with self.assertRaises(PermissionError):
                dani.cambiar_rol(mid, "listener")
        with self.A:
            with self.assertRaises(PermissionError):
                self.ana.revocar(ana_id)
            self.ana.revocar(mid)                                        # al manager sí se le puede revocar
        with pc:
            self.assertIsNone(dani.revisar())

    def test_solo_manager_gestiona(self):
        pc, carla, mid = self.cuenta("Carla", "producer")
        with pc:
            for f in (lambda: carla.revocar(self.ana.conn["miembro_id"]), lambda: carla.cambiar_rol(mid, "manager"),
                      lambda: carla.procesar_cambios_de_rol()):
                with self.assertRaises(PermissionError):
                    f()
        with self.A:
            with self.assertRaises(ValueError):
                self.ana.cambiar_rol(mid, "producer")                    # ya lo es
            with self.assertRaises(ValueError):
                self.ana.cambiar_rol(mid, "jefe")
            with self.assertRaises(KeyError):
                self.ana.revocar("inexistente")

    def test_vigilante_de_un_manager_cierra_cambios(self):
        pc, beto, mid = self.cuenta("Beto", "listener")
        with self.A:
            self.ana.cambiar_rol(mid, "producer")
        with pc:
            beto.revisar()                                               # adopta y deja ack
        with self.A:
            self.ana.revisar()                                           # cierra el cambio y refresca miembros
            self.assertNotIn("token_viejo", self.nube().get_json(f"miembros/{mid}.json"))
            self.assertTrue(any(m["id"] == mid and m["rol"] == "producer" for m in self.ana.estado()["miembros"]))


class Ediciones(Base):
    def preparar(self):
        """Ana sube una canción; Beto (listener) y Ana2 (otro PC de Ana) la bajan."""
        with self.A:
            self.p = self.A.cancion("Hard Techno", "Artista Uno - Tema Uno", dur=200)
            self.ana.encolar_subida([str(self.p)])
            self.assertTrue(self.ana.esperar_subida())
            self.h = self.ana.comparar()["en_ambos"][0]["hash"]
        pc_b, beto, _ = self.cuenta("Beto", "listener")
        pc_a2, ana2 = self.unir("ana2", self.invitar("listener", para_mi=True))
        for pc, m in ((pc_b, beto), (pc_a2, ana2)):
            with pc:
                self.assertEqual(m.bajar([self.h])["bajadas"], 1)
        return pc_b, beto, pc_a2, ana2

    def edita(self, pc, ruta, **campos):
        with pc:
            def fn(c):
                k = next(k for k in c if k.lower() == str(ruta).lower())
                c[k].update(campos)
                c[k].setdefault("manual", {}).update({f: True for f in campos})
            cache.update(fn)

    def ruta_local(self, pc):
        with pc:
            return next(iter(cache.load()))                            # cada PC tiene una sola canción

    def test_lo_manual_viaja_como_base(self):
        with self.A:
            p = self.A.cancion("Hard Techno", "Artista Uno - Tema Uno", dur=200)
        self.edita(self.A, p, bpm=128.0, tags=["warmup"])
        with self.A:
            c = cache.load()
            v = next(iter(c.values()))
            meta = self.ana._meta_subida(p, v, "h", "Hard Techno")
            self.assertEqual(meta["bpm"], 128.0)                        # editado a mano: va como base
            self.assertEqual(meta["energia"], 7)                         # lo automático sí

    def test_ediciones_propias_se_aplican_en_mis_otros_pcs(self):
        pc_b, beto, pc_a2, ana2 = self.preparar()
        self.edita(self.A, self.p, bpm=128.0, tags=["warmup"], energia=9)
        with self.A:
            self.assertEqual(self.ana.subir_ediciones(), 1)
            self.assertEqual(self.ana.subir_ediciones(), 0)              # sin cambios no vuelve a escribir
        nube = self.nube().get_json("usuarios/Ana/ediciones.json")
        self.assertEqual(nube[self.h], {"bpm": 128.0, "energia": 9, "tags": ["warmup"]})
        # Ana2 ya tiene un BPM manual propio: no se pisa; lo demás sí
        r2 = self.ruta_local(pc_a2)
        self.edita(pc_a2, r2, bpm=140.0)
        with pc_a2:
            self.assertEqual(ana2.aplicar_mis_ediciones(), 1)
            v = cache.load()[r2]
            self.assertEqual((v["bpm"], v["energia"], v["tags"]), (140.0, 9, ["warmup"]))
            self.assertEqual(v["manual"], {"bpm": True, "energia": True, "tags": True})
            self.assertEqual(ana2.aplicar_mis_ediciones(), 0)            # idempotente
        with pc_a2:
            ana2.subir_ediciones()                                       # el BPM de Ana2 se suma sin borrar lo otro
        self.assertEqual(self.nube().get_json("usuarios/Ana/ediciones.json")[self.h]["bpm"], 140.0)
        # las de Ana nunca se aplican a Beto
        with pc_b:
            self.assertEqual(beto.aplicar_mis_ediciones(), 0)
            self.assertEqual(cache.load()[self.ruta_local(pc_b)]["bpm"], 150.0)

    def test_sugerencias_de_otros_y_usar_la_suya(self):
        pc_b, beto, pc_a2, ana2 = self.preparar()
        self.edita(self.A, self.p, bpm=128.0, tags=["warmup"])
        with self.A:
            self.ana.subir_ediciones()
        rb = self.ruta_local(pc_b)
        with pc_b:
            sug = beto.sugerencias()
            self.assertEqual(len(sug), 1)
            self.assertEqual((sug[0]["autor"], sug[0]["hash"], sug[0]["campos"]), ("Ana", self.h, {"bpm": 128.0, "tags": ["warmup"]}))
            self.assertEqual(beto.sugerencias(ruta=rb), sug)
            self.assertEqual(beto.sugerencias(hash="otro"), [])
            beto.set_ajuste("ver_sugerencias", True)
            beto.revisar()
            self.assertEqual(beto.estado()["sugerencias"], 1)             # número para la interfaz
            self.assertEqual(cache.load()[rb]["bpm"], 150.0)              # la sugerencia no se aplica sola
            self.assertEqual(beto.usar_la_suya(self.h, "Ana", campos=["bpm"]), ["bpm"])
            v = cache.load()[rb]
            self.assertEqual((v["bpm"], v["manual"]["bpm"], "tags" in v.get("manual", {})), (128.0, True, False))
            self.assertEqual([s["campos"] for s in beto.sugerencias()], [{"tags": ["warmup"]}])
            self.assertEqual(beto.est["ediciones"][self.h], {"bpm": 128.0})   # listener: la guarda solo en su PC
        self.assertIsNone(self.nube().get_json("usuarios/Beto/ediciones.json"))
        with self.A:
            self.assertEqual(self.ana.sugerencias(), [])                  # sus propias ediciones no son sugerencias

    def test_producer_sube_la_suya_tras_usar(self):
        with self.A:
            self.p = self.A.cancion("Hard Techno", "Artista Uno - Tema Uno", dur=200)
            self.ana.encolar_subida([str(self.p)])
            self.assertTrue(self.ana.esperar_subida())
            self.h = self.ana.comparar()["en_ambos"][0]["hash"]
        pc_c, carla, _ = self.cuenta("Carla", "producer")
        with pc_c:
            carla.bajar([self.h])
        self.edita(self.A, self.p, energia=3)
        with self.A:
            self.ana.subir_ediciones()
        with pc_c:
            carla.usar_la_suya(self.h, "Ana")
        self.assertEqual(self.nube().get_json("usuarios/Carla/ediciones.json")[self.h], {"energia": 3})

    def test_sugerencia_aunque_el_archivo_local_cambie_de_hash(self):
        """Mi copia tiene otros bytes (tags) pero es la misma canción: se reconoce por título y duración."""
        with self.A:
            self.p = self.A.cancion("Hard Techno", "Artista Uno - Tema Uno", dur=200)
            self.ana.encolar_subida([str(self.p)])
            self.assertTrue(self.ana.esperar_subida())
            h = self.ana.comparar()["en_ambos"][0]["hash"]
        self.edita(self.A, self.p, energia=2)
        with self.A:
            self.ana.subir_ediciones()
        pc_b, beto, _ = self.cuenta("Beto", "listener")
        with pc_b:
            mia = pc_b.cancion("Techno", "Artista Uno - Tema Uno", dur=201, extra=b"tags")
            beto.comparar()                                              # deja el catálogo de la nube en caché
            sug = beto.sugerencias()
            self.assertEqual([(s["hash"], s["campos"]) for s in sug], [(h, {"energia": 2})])
            self.assertEqual(beto.usar_la_suya(h, "Ana"), ["energia"])
            self.assertEqual(cache.load()[str(mia)]["energia"], 2)

    def test_ediciones_ajenas_con_formas_raras_se_ignoran(self):
        pc_b, beto, pc_a2, ana2 = self.preparar()
        self.nube().put_json("usuarios/Mala/ediciones.json", {self.h: {
            "bpm": "rapido", "energia": 99, "tags": "x", "cues": [{"pos": "a"}], "features": {"x": 1}, "carpeta": "Otra"}})
        with pc_b:
            self.assertEqual(beto.sugerencias(), [])
            self.assertEqual(beto.usar_la_suya(self.h, "Mala"), [])
        self.assertEqual(edits.valido("bpm", 128), True)
        self.assertEqual(edits.valido("energia", True), False)


if __name__ == "__main__":
    unittest.main()
