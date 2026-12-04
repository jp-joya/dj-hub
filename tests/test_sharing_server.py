"""Sharing en el servidor: los endpoints /api/sharing/* de punta a punta contra una «nube» local.

Sin red y sin tocar `config/` ni `data/` reales: cada «PC» tiene su carpeta temporal (música, data y config) y se
activa cambiando DJHUB_CONFIG y DJHUB_DATA. El servidor HTTP es el real (`server.H`) en un puerto libre.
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

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from test_sharing import PC  # noqa: E402

from djhub.core import organizer as om  # noqa: E402
from djhub.core import pipeline  # noqa: E402
from djhub.sharing import cloudflare as cfm  # noqa: E402
from djhub.sharing import storage, sync  # noqa: E402
from djhub.ui import server  # noqa: E402


class SharingServidor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.nube = self.base / "nube"
        self.pcs = {}
        self.actual = None
        self.old_c, self.old_ok = dict(om.C), server.A.config_ok
        server.A.queue.clear()
        server.A.qworker = None
        self.sin_avisos = mock.patch.object(sync.Sharing, "_toast", lambda *a: None)    # ni un aviso real de Windows
        self.sin_avisos.start()
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.puerto = self.srv.server_address[1]
        self.ana = self.pc("ana")
        self.activar(self.ana)

    def tearDown(self):
        self.sin_avisos.stop()
        self.srv.shutdown()
        self.srv.server_close()
        self.salir()
        sync.reiniciar_instancia()
        om.C.clear()
        om.C.update(self.old_c)
        server.A.config_ok = self.old_ok
        server.A.queue.clear()
        self.tmp.cleanup()

    # ------------------------------------------------------------ ayudas
    def pc(self, nombre, backend="local"):
        pc = PC(self.base, nombre)
        raw = {**pc.raw, "notify_done": False, "sharing": {"backend": backend, "auto_compartir": True}}
        cfg = Path(pc.env["DJHUB_CONFIG"])
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(json.dumps(raw), "utf-8")
        self.pcs[nombre] = pc
        return pc

    def salir(self):
        if self.actual:
            self.actual.__exit__()
            self.actual = None

    def activar(self, pc):
        """Cambia de «PC»: otro config, otros datos y otro motor (como abrir la app en otra computadora)."""
        self.salir()
        pc.__enter__()
        self.actual = pc
        sync.reiniciar_instancia()
        self.assertTrue(server.reload_config(), server.A.config_msg)

    def llamar(self, metodo, ruta, cuerpo=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.puerto}{ruta}", method=metodo,
                                     data=json.dumps(cuerpo or {}).encode() if metodo == "POST" else None,
                                     headers={"X-Token": server.TOKEN, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))

    def get(self, ruta):
        return self.llamar("GET", ruta)

    def post(self, ruta, cuerpo=None):
        return self.llamar("POST", ruta, cuerpo)

    def esperar_cola(self):
        while server.A.queue_busy or any(q["status"] == "en cola" for q in server.A.queue):
            if server.A.qworker:
                server.A.qworker.join(10)
            else:
                server.kick_queue()

    def crear_biblioteca(self):
        r = self.post("/api/sharing/crear_local", {"carpeta": str(self.nube), "nombre_bib": "Crew", "mi_nombre": "Ana"})
        self.assertTrue(r["ok"], r)
        return r

    # ------------------------------------------------------------- pruebas
    def test_estado_sin_biblioteca(self):
        st = server.get_state()
        self.assertFalse(st["sharing"]["configurado"])
        self.assertEqual(st["sharing"]["backend"], "local")
        g = self.get("/api/sharing")
        self.assertTrue(g["ok"] and not g["configurado"] and g["comparar"] is None)
        t = self.get("/api/sharing/token_url")
        self.assertTrue(t["url"].startswith("https://") and len(t["permisos"]) == 3)
        self.assertEqual(self.get("/api/sharing/miembros")["miembros"], [])
        self.assertFalse(self.post("/api/sharing/comparar")["ok"])           # sin biblioteca: error corto

    def test_crear_local_solo_en_modo_local(self):
        self.pc("otra", backend="r2")
        self.activar(self.pcs["otra"])
        r = self.post("/api/sharing/crear_local", {"carpeta": str(self.nube), "nombre_bib": "X", "mi_nombre": "Y"})
        self.assertFalse(r["ok"])
        self.assertFalse(sync.instancia().configurado)

    def test_flujo_completo(self):
        with self.ana:
            self.ana.cancion("Hard Techno", "Uno - Tema Uno", dur=200)
            self.ana.cancion("Hard Techno", "Dos - Tema Dos", dur=210, extra=b"x")
            self.ana.cancion("Propias", "Yo - Edit", dur=190, extra=b"y")
        # crear
        r = self.crear_biblioteca()
        self.assertTrue(r["estado"]["configurado"] and r["estado"]["rol"] == "manager")
        self.assertFalse(self.post("/api/sharing/crear_local", {"carpeta": str(self.nube), "nombre_bib": "X",
                                                                "mi_nombre": "Y"})["ok"])        # ya hay biblioteca
        sh = server.get_state()["sharing"]
        self.assertTrue(sh["configurado"] and sh["puede_subir"] and sh["puede_invitar"] and sh["es_creador"])
        self.assertEqual(sh["biblioteca"], "Crew")
        # resumen y carpetas
        res = self.get("/api/sharing/resumen_subida?excluir=Propias")
        self.assertEqual(res["canciones"], 2)
        self.assertEqual(self.get("/api/sharing/resumen_subida?excluir=")["canciones"], 3)
        self.assertIn("Hard Techno", self.get("/api/sharing/carpetas")["carpetas"])
        # primera subida
        p = self.post("/api/sharing/primera_subida", {"modo": "todo", "excluir": ["Propias"]})
        self.assertTrue(p["ok"] and p["encoladas"] == 2, p)
        self.assertEqual(self.get("/api/sharing")["ajustes"]["excluir"], ["Propias"])
        sync.instancia().esperar_subida()
        c = self.post("/api/sharing/comparar")
        self.assertEqual(c["contadores"]["nube"], 2)
        self.assertEqual(c["contadores"]["en_ambos"], 2)
        self.assertEqual(server.get_state()["sharing"]["contadores"]["nube"], 2)
        self.assertEqual(self.get("/api/sharing")["comparar"]["contadores"]["en_ambos"], 2)
        # cambiar las carpetas que se suben: solo falta lo de la carpeta que se agrega
        self.assertEqual(self.get("/api/sharing/resumen_subida?excluir=&faltan=1")["canciones"], 1)
        self.assertFalse(self.post("/api/sharing/carpetas_subida", {"excluir": "Propias"})["ok"])
        self.assertEqual(self.get("/api/sharing/resumen_subida?excluir=Propias&faltan=1")["canciones"], 0)
        cs = self.post("/api/sharing/carpetas_subida", {"excluir": ["Propias"]})     # sin cambios: no hay nada nuevo
        self.assertTrue(cs["ok"] and cs["encoladas"] == 0, cs)
        self.assertEqual(self.get("/api/sharing")["ajustes"]["excluir"], ["Propias"])
        # invitar y decodificar
        inv = self.post("/api/sharing/invitar", {"rol": "producer", "es_para_mi": False, "nombre": "Beto"})
        self.assertTrue(inv["ok"] and inv["codigo"].startswith("djhub1:"))
        dec = self.post("/api/sharing/decodificar", {"codigo": inv["codigo"]})
        self.assertEqual((dec["nombre_biblioteca"], dec["rol"], dec["nombre"]), ("Crew", "producer", "Beto"))
        # segundo «PC»: se une y baja
        beto = self.pc("beto")
        self.activar(beto)
        u = self.post("/api/sharing/unirse", {"codigo": inv["codigo"], "mi_nombre": "Beto"})
        self.assertTrue(u["ok"] and u["estado"]["rol"] == "producer" and u["estado"]["configurado"], u)
        self.assertEqual(u["estado"]["biblioteca"], "Crew")
        c = self.post("/api/sharing/comparar")
        self.assertEqual(c["contadores"]["para_bajar"], 2)
        self.assertEqual(server.get_state()["sharing"]["para_bajar_n"], 2)
        hashes = [f["hash"] for f in c["para_bajar"]]
        self.assertFalse(self.post("/api/sharing/bajar", {"hashes": []})["ok"])
        d = self.post("/api/sharing/descartar", {"hashes": hashes[:1]})
        self.assertEqual(d["descartadas"], 1)
        self.assertEqual(self.post("/api/sharing/comparar")["contadores"]["para_bajar"], 1)
        b = self.post("/api/sharing/bajar", {"hashes": hashes[1:]})
        self.assertTrue(b["ok"] and "job" in b, b)
        self.esperar_cola()
        self.assertEqual(server.A.queue[-1]["status"], "lista", server.A.queue[-1])
        bajadas = list((beto.musica / "Sin clasificar").glob("*.m4a"))
        self.assertEqual(len(bajadas), 1)
        self.assertEqual(self.post("/api/sharing/comparar")["contadores"]["en_ambos"], 1)
        # ajustes
        a = self.post("/api/sharing/ajuste", {"clave": "auto_bajar", "valor": True})
        self.assertTrue(a["ok"] and a["estado"]["ajustes"]["auto_bajar"])
        self.assertFalse(self.post("/api/sharing/ajuste", {"clave": "auto_bajar", "valor": "si"})["ok"])
        self.assertFalse(self.post("/api/sharing/ajuste", {"clave": "backend", "valor": "r2"})["ok"])
        self.assertTrue(server.get_state()["config"]["sharing"]["auto_bajar"])      # copia en memoria al día
        sh = self.get("/api/sharing")
        self.assertTrue(sh["ok"] and not sh["puede_invitar"])
        self.assertFalse(self.post("/api/sharing/invitar", {"rol": "listener"})["ok"])   # producer no invita
        # de vuelta con Ana: miembros, rol y revocar
        self.activar(self.ana)
        m = self.get("/api/sharing/miembros")
        self.assertEqual(sorted(x["nombre"] for x in m["miembros"]), ["Ana", "Beto"])
        mb = next(x for x in m["miembros"] if x["nombre"] == "Beto")
        self.assertTrue(next(x for x in m["miembros"] if x["nombre"] == "Ana")["soy_yo"])
        r = self.post("/api/sharing/rol", {"id": mb["id"], "rol": "listener"})
        self.assertTrue(r["ok"], r)
        self.assertFalse(self.post("/api/sharing/rol", {"id": mb["id"], "rol": "listener"})["ok"])    # ya lo tiene
        creador = next(x for x in m["miembros"] if x["es_creador"])
        self.assertFalse(self.post("/api/sharing/revocar", {"id": creador["id"]})["ok"])
        self.assertTrue(self.post("/api/sharing/revocar", {"id": mb["id"]})["ok"])
        self.assertEqual([x["nombre"] for x in self.get("/api/sharing/miembros")["miembros"]], ["Ana"])
        # el código de Beto ya no sirve
        carla = self.pc("carla")
        self.activar(carla)
        e = self.post("/api/sharing/unirse", {"codigo": inv["codigo"], "mi_nombre": "Carla"})
        self.assertFalse(e["ok"])
        self.assertEqual(e["codigo"], "codigo_invalido")

    def test_organizacion_destino_y_sincronizar(self):
        with self.ana:
            self.ana.cancion("Hard Techno", "Uno - Tema Uno", dur=200)
            self.ana.cancion("Psytrance", "Dos - Tema Dos", dur=210, extra=b"x")
        self.crear_biblioteca()
        self.post("/api/sharing/primera_subida", {"modo": "todo", "excluir": ["Propias"]})
        sync.instancia().esperar_subida()
        inv = self.post("/api/sharing/invitar", {"rol": "producer", "nombre": "Beto"})["codigo"]
        self.assertEqual(self.get("/api/sharing/organizaciones")["organizaciones"], [])      # yo no cuento
        beto = self.pc("beto")
        self.activar(beto)
        self.post("/api/sharing/unirse", {"codigo": inv, "mi_nombre": "Beto"})
        orgs = self.get("/api/sharing/organizaciones")["organizaciones"]
        self.assertEqual([(o["nombre"], o["canciones"]) for o in orgs], [("Ana", 2)])
        self.assertFalse(self.post("/api/sharing/bajar", {"hashes": ["x"], "destino": 5})["ok"])
        self.assertFalse(self.get("/api/sharing/sincronizar_plan?miembro=")["ok"])
        self.assertFalse(self.get("/api/sharing/sincronizar_plan?miembro=Nadie")["ok"])
        plan = self.get("/api/sharing/sincronizar_plan?miembro=Ana")
        self.assertTrue(plan["ok"], plan)
        self.assertEqual((plan["mover"], plan["bajar"], plan["quedan"]), (0, 2, 0))
        self.assertEqual({c["carpeta"]: c["bajar"] for c in plan["carpetas"]}, {"Hard Techno": 1, "Psytrance": 1})
        self.assertEqual(len(plan["muestra"]["bajar"]), 2)
        json.dumps(plan)
        self.assertFalse(self.post("/api/sharing/sincronizar", {"miembro": ""})["ok"])
        with mock.patch("djhub.exporters.after_import"):
            r = self.post("/api/sharing/sincronizar", {"miembro": "Ana"})
            self.assertTrue(r["ok"] and "job" in r, r)
            self.esperar_cola()
        self.assertEqual(server.A.queue[-1]["status"], "lista", server.A.queue[-1])
        self.assertTrue((beto.musica / "Hard Techno").is_dir() and (beto.musica / "Psytrance").is_dir())
        self.assertEqual(len(list(beto.musica.rglob("*.m4a"))), 2)
        self.assertFalse(self.post("/api/sharing/sincronizar", {"miembro": "Ana"})["ok"])    # ya no hay nada que hacer

    def test_nombre_en_uso_y_codigos_invalidos(self):
        self.crear_biblioteca()
        inv = self.post("/api/sharing/invitar", {"rol": "listener", "es_para_mi": False})["codigo"]
        e = self.post("/api/sharing/decodificar", {"codigo": "esto no es un codigo"})
        self.assertEqual((e["ok"], e["codigo"]), (False, "codigo_invalido"))
        self.activar(self.pc("beto"))
        e = self.post("/api/sharing/unirse", {"codigo": inv, "mi_nombre": "ana"})
        self.assertEqual((e["ok"], e["codigo"]), (False, "nombre_en_uso"))
        self.assertFalse(self.post("/api/sharing/unirse", {"codigo": inv, "mi_nombre": ""})["ok"])        # sin nombre
        self.assertFalse(sync.instancia().configurado)
        self.assertTrue(self.post("/api/sharing/unirse", {"codigo": inv, "mi_nombre": "Beto"})["ok"])
        self.assertFalse(server.get_state()["sharing"]["puede_subir"])                                   # listener

    def test_listener_no_sube(self):
        self.crear_biblioteca()
        inv = self.post("/api/sharing/invitar", {"rol": "listener"})["codigo"]
        beto = self.pc("beto")
        self.activar(beto)
        self.post("/api/sharing/unirse", {"codigo": inv, "mi_nombre": "Beto"})
        self.assertFalse(self.post("/api/sharing/primera_subida", {"modo": "todo", "excluir": []})["ok"])
        self.assertFalse(self.post("/api/sharing/subir", {"rutas": ["x.m4a"]})["ok"])

    def test_errores_mapeados(self):
        f = server.sharing_error
        r = f(cfm.R2NoActivado())
        self.assertEqual((r["ok"], r["codigo"]), (False, "r2_no_activado"))
        self.assertTrue(r["url"].startswith("https://"))
        self.assertEqual(f(cfm.CloudflareError("x", 1000, 401))["codigo"], "token_invalido")
        self.assertEqual(f(cfm.CloudflareError("Sin conexión con Cloudflare: x"))["codigo"], "sin_internet")
        self.assertNotIn("codigo", f(cfm.CloudflareError("cuota", 1, 429)))
        self.assertEqual(f(storage.AccesoDenegado("x"))["codigo"], "revocado")
        self.assertEqual(f(storage.StorageError("Error de red con la nube: x"))["codigo"], "sin_internet")
        self.assertEqual(f(ConnectionError("x"))["codigo"], "sin_internet")
        self.assertEqual(f(KeyError("Ese miembro no existe"))["error"], "Ese miembro no existe")
        self.assertFalse(f(ZeroDivisionError("x"))["ok"])

    def test_verificar_token_con_cloudflare_falso(self):
        self.assertFalse(self.post("/api/sharing/verificar_token", {"token": ""})["ok"])

        def malo(method, url, headers, body, timeout=30):
            return 401, {"success": False, "errors": [{"code": 1000, "message": "Invalid API Token"}]}

        def bueno(method, url, headers, body, timeout=30):
            if url.endswith("/accounts"):
                return 200, {"success": True, "result": [{"id": "acc1", "name": "Mi cuenta"}]}
            return 200, {"success": True, "result": {"id": "t1", "status": "active"}}

        with mock.patch.object(cfm, "http_transport", malo):
            self.assertEqual(self.post("/api/sharing/verificar_token", {"token": "abc"})["codigo"], "token_invalido")
        def sin_red(method, url, headers, body, timeout=30):
            raise cfm.CloudflareError("Sin conexión con Cloudflare: caída", "red")

        with mock.patch.object(cfm, "http_transport", sin_red):
            self.assertEqual(self.post("/api/sharing/verificar_token", {"token": "abc"})["codigo"], "sin_internet")
        with mock.patch.object(cfm, "http_transport", bueno):
            r = self.post("/api/sharing/verificar_token", {"token": "abc"})
        self.assertTrue(r["ok"])
        self.assertEqual(r["cuentas"], [{"id": "acc1", "name": "Mi cuenta"}])

    def test_salir(self):
        self.crear_biblioteca()
        self.post("/api/sharing/ajuste", {"clave": "auto_bajar", "valor": False})
        self.assertTrue(sync.conn_path().exists())
        r = self.post("/api/sharing/salir")
        self.assertTrue(r["ok"] and not r["estado"]["configurado"], r)
        self.assertFalse(sync.conn_path().exists())
        self.assertEqual(list(Path(self.ana.env["DJHUB_DATA"]).glob("sharing_*.json")), [])
        self.assertTrue((self.nube / "biblioteca.json").exists())                 # la nube sigue intacta
        self.crear_biblioteca()                                                    # y se puede volver a crear

    def test_ganchos(self):
        pipeline.compartir_auto(["no-existe.m4a"])                        # sin biblioteca: no hace nada ni falla
        server.sharing_subir_ediciones()
        with self.ana:
            p = self.ana.cancion("Hard Techno", "Uno - Tema Uno", dur=200)
        self.crear_biblioteca()
        pipeline.compartir_auto([str(p)])
        s = sync.instancia()
        s.esperar_subida()
        self.assertEqual(self.post("/api/sharing/comparar")["contadores"]["nube"], 1)
        s.set_ajuste("auto_compartir", False)
        with self.ana:
            q = self.ana.cancion("Hard Techno", "Dos - Tema Dos", dur=220, extra=b"z")
        pipeline.compartir_auto([str(q)])                                  # con el interruptor apagado no se encola
        self.assertEqual(s.est["pendientes"], [])
        server.sharing_subir_ediciones()                                   # un hilo; no bloquea ni falla


if __name__ == "__main__":
    unittest.main()
