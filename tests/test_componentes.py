"""Componentes opcionales: la app arranca sin librosa/torch/transformers/onnxruntime y avisa lo que falta."""
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ["DJHUB_SIN_AVISOS"] = "1"

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from djhub.core import componentes  # noqa: E402

PESADOS = ("librosa", "soundfile", "torch", "transformers", "onnxruntime", "scipy", "sklearn", "numba", "imageio_ffmpeg")

SIN_PESADOS = """
import sys
for n in %r:
    sys.modules[n] = None          # «import librosa» falla como si no estuviera instalado
import djhub.ui.server, djhub.core.catalog, djhub.core.pipeline, djhub.core.organizer
import djhub.exporters, djhub.sharing.sync, djhub.analyzer.library, djhub.analyzer.track, djhub.analyzer.genre
from djhub.core import componentes
assert not componentes.instalado("analisis") and not componentes.instalado("genero")
from djhub.analyzer import audio
assert audio.ffmpeg_exe()          # sin imageio-ffmpeg cae al ffmpeg del PATH
print("OK")
""" % (PESADOS,)


class SinLibreriasPesadas(unittest.TestCase):
    def test_importar_sin_librosa_ni_torch(self):
        env = {**os.environ, "DJHUB_SIN_AVISOS": "1", "PYTHONUTF8": "1", "PYTHONPATH": str(ROOT)}
        r = subprocess.run([sys.executable, "-c", SIN_PESADOS], capture_output=True, text=True, cwd=str(ROOT), env=env)
        self.assertEqual(r.returncode, 0, r.stderr[-1500:])
        self.assertIn("OK", r.stdout)

    def test_analizador_exige_el_componente(self):
        code = ("import sys\nfor n in %r: sys.modules[n] = None\n"
                "from djhub.core import componentes\nfrom djhub.analyzer.track import Analyzer\n"
                "try:\n    Analyzer()\nexcept componentes.ComponenteFaltante as e:\n    print(e)\n" % (PESADOS,))
        env = {**os.environ, "DJHUB_SIN_AVISOS": "1", "PYTHONUTF8": "1", "PYTHONPATH": str(ROOT)}
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(ROOT), env=env)
        self.assertEqual(r.returncode, 0, r.stderr[-1500:])
        self.assertIn("Necesita Analizar canciones nuevas", r.stdout)


class Estado(unittest.TestCase):
    def test_forma(self):
        est = {c["id"]: c for c in componentes.estado()}
        self.assertEqual(set(est), {"analisis", "genero"})
        for c in est.values():
            self.assertEqual(set(c), {"id", "nombre", "descripcion", "tamano_mb", "instalado", "depende_de"})
            self.assertIsInstance(c["instalado"], bool)
        self.assertEqual(est["analisis"]["tamano_mb"], 290)
        self.assertEqual(est["genero"]["depende_de"], ["analisis"])

    def test_detecta_por_modulos(self):
        presentes = {"librosa", "soundfile"}
        with mock.patch.object(componentes, "_hay", lambda m: m in presentes):
            self.assertTrue(componentes.instalado("analisis"))
            self.assertFalse(componentes.instalado("genero"))
            presentes |= {"transformers", "onnxruntime"}
            self.assertTrue(componentes.instalado("genero"))
            presentes -= {"librosa"}
            self.assertFalse(componentes.instalado("analisis"))
            self.assertFalse(componentes.instalado("genero"))      # depende de «analisis»
            self.assertEqual(componentes.faltante("genero", "analisis"), "genero")

    def test_requirements_analisis_coincide(self):
        lineas = [x.strip() for x in (ROOT / "requirements-analisis.txt").read_text("utf-8").splitlines()
                  if x.strip() and not x.startswith("#")]
        self.assertEqual(lineas, componentes.PAQUETES_ANALISIS)
        base = (ROOT / "requirements.txt").read_text("utf-8")
        for pesado in ("librosa", "soundfile", "imageio", "transformers"):
            self.assertNotIn(pesado, "\n".join(x for x in base.splitlines() if not x.startswith("#")))


class Faltante(unittest.TestCase):
    def test_mensaje_y_exigir(self):
        with mock.patch.object(componentes, "_hay", lambda m: False):
            with self.assertRaises(componentes.ComponenteFaltante) as cm:
                componentes.exigir("analisis")
            self.assertEqual(str(cm.exception), "Necesita Analizar canciones nuevas")
            self.assertEqual(cm.exception.id, "analisis")
            with self.assertRaises(componentes.ComponenteFaltante) as cm:    # primero lo que necesita
                componentes.exigir("genero")
            self.assertEqual(cm.exception.id, "analisis")
        with mock.patch.object(componentes, "_hay", lambda m: m in ("librosa", "soundfile")):
            componentes.exigir("analisis")
            with self.assertRaises(componentes.ComponenteFaltante) as cm:
                componentes.exigir("genero")
            self.assertEqual(str(cm.exception), "Necesita Detectar género")


class Instalacion(unittest.TestCase):
    def test_plan_de_genero_incluye_transformers(self):
        from djhub import hardware
        hw = {"os": "Windows", "arch": "AMD64", "python": "3.12", "cpu_cores": 8, "ram_gb": 16, "gpus": [], "vendor": "amd"}
        p = hardware.plan(hw)
        self.assertIn(["install", hardware.TRANSFORMERS], p["pip"])
        self.assertEqual(hardware.plan({**hw, "ram_gb": 4})["pip"], [])

    def test_instalar_analisis_usa_el_instalador(self):
        llamadas = []
        estado = {"ok": False}

        def correr(cmd, log, error):
            llamadas.append(cmd)
            log("descargando")
            estado["ok"] = True

        with mock.patch.object(componentes, "_correr", correr), \
                mock.patch.object(componentes, "_uv", lambda: Path("uv.exe")), \
                mock.patch.object(componentes, "instalado", lambda i: estado["ok"]):
            lineas = []
            componentes.instalar("analisis", lineas.append)
        self.assertEqual(llamadas[0][:3], ["uv.exe", "pip", "install"])
        self.assertIn("--python", llamadas[0])
        self.assertIn("librosa>=0.10", llamadas[0])
        self.assertIn("descargando", lineas)

    def test_iniciar_en_segundo_plano(self):
        def falso(id, log):
            log("paso 1")

        with mock.patch.object(componentes, "instalar", falso), mock.patch.object(componentes, "instalado", lambda i: False):
            self.assertFalse(componentes.iniciar("nada")["ok"])
            self.assertTrue(componentes.iniciar("analisis")["ok"])
            for _ in range(100):
                if componentes.instalacion()["estado"] != "instalando":
                    break
                time.sleep(0.05)
        s = componentes.instalacion()
        self.assertEqual((s["id"], s["estado"], s["ultima"]), ("analisis", "listo", "paso 1"))

    def test_error_de_instalacion(self):
        def falla(id, log):
            raise RuntimeError("No se pudo instalar el análisis.")

        with mock.patch.object(componentes, "instalar", falla), mock.patch.object(componentes, "instalado", lambda i: False):
            componentes.iniciar("analisis")
            for _ in range(100):
                if componentes.instalacion()["estado"] != "instalando":
                    break
                time.sleep(0.05)
        s = componentes.instalacion()
        self.assertEqual(s["estado"], "error")
        self.assertIn("No se pudo instalar", s["error"])


class ServidorAvisa(unittest.TestCase):
    def test_descargar_con_analisis_sin_componente(self):
        from djhub.ui import server
        with mock.patch.object(componentes, "instalado", lambda i: False):
            r = server.start_run("https://soundcloud.com/a/b", steps={"analisis": True})
            self.assertEqual(r["falta"], "analisis")
            self.assertFalse(r["ok"])
            self.assertEqual(r["error"], "Necesita Analizar canciones nuevas")
            r = server.start_library({"paths": ["x.mp3"], "steps": ["cues"]})
            self.assertEqual(r["falta"], "analisis")


class ServidorHttp(unittest.TestCase):
    def setUp(self):
        import threading
        from http.server import ThreadingHTTPServer
        from djhub.ui import server
        self.server_mod = server
        self.old_inst = dict(componentes._inst)
        with componentes._lock:
            componentes._inst.update(id="", estado="", lineas=[], error="")
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        with componentes._lock:
            componentes._inst.update(self.old_inst)

    def _req(self, path, body=None):
        import json
        import urllib.request
        headers = {"X-Token": self.server_mod.TOKEN}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, headers=headers,
                                     method="POST" if data is not None else "GET")
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def test_get_y_post_componentes(self):
        def falso(id, log):
            log("Instalando librerías de análisis…")
            log("Listo")

        with mock.patch.object(componentes, "_hay", lambda m: False), \
                mock.patch.object(componentes, "instalar", falso):
            code, data = self._req("/api/componentes")
            self.assertEqual(code, 200)
            self.assertEqual([c["id"] for c in data["componentes"]], ["analisis", "genero"])
            self.assertEqual(data["instalacion"]["estado"], "")

            code, bad = self._req("/api/componentes/instalar", {"id": "invalido"})
            self.assertEqual(code, 200)
            self.assertFalse(bad["ok"])

            code, start = self._req("/api/componentes/instalar", {"id": "analisis"})
            self.assertEqual(code, 200)
            self.assertTrue(start["ok"])
            self.assertEqual(start["id"], "analisis")

            est = None
            for _ in range(100):
                _, est = self._req("/api/componentes")
                if est["instalacion"]["estado"] != "instalando":
                    break
                time.sleep(0.05)
            self.assertEqual(est["instalacion"]["estado"], "listo")
            self.assertIn("Instalando librerías de análisis…", est["instalacion"]["lineas"])


class InterfazComponentes(unittest.TestCase):
    def test_ui_conectada_y_solo_tokens(self):
        import re
        html = (ROOT / "djhub" / "ui" / "static" / "index.html").read_text("utf-8")
        for token in ("/api/componentes", "/api/componentes/instalar", "compOpenModal", "compPrompt",
                      "compNotes", "s_comprow", "compToggleSettingsGenre", "res.falta", "r.falta"):
            self.assertIn(token, html)
        m = re.search(r"/\* ---- componentes opcionales ---- \*/(.*?)</style>", html, re.S)
        self.assertIsNotNone(m, "Falta el bloque CSS de componentes opcionales")
        css = m.group(1)
        self.assertIsNone(re.search(r"#[0-9a-fA-F]{3,8}\b", css), "Color hex suelto en CSS de componentes")
        self.assertIsNone(re.search(r"\brgba?\(", css), "rgb/rgba suelto en CSS de componentes")
        self.assertIsNone(re.search(r"border-radius:\s*\d+px", css), "border-radius en px en CSS de componentes")

    def test_arranque_js_sin_errores(self):
        import shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("node no está disponible")
        probe = r"""
const fs = require("fs"), vm = require("vm");
const html = fs.readFileSync(process.argv[1], "utf8");
const script = html.match(/<script[^>]*>([\s\S]*?)<\/script>/)[1];
const mkEl = (id="") => ({
  id, style: {}, dataset: {}, children: [], value: "", innerHTML: "", textContent: "",
  hidden: false, disabled: false, checked: false,
  classList: { add(){}, remove(){}, toggle(){}, contains(){ return false; } },
  setAttribute(){}, removeAttribute(){}, getAttribute(){ return ""; },
  addEventListener(){}, removeEventListener(){},
  querySelector(){ return mkEl(); }, querySelectorAll(){ return []; },
  closest(){ return null; }, contains(){ return false; },
  appendChild(c){ return c; }, remove(){}, focus(){}, blur(){},
  getBoundingClientRect(){ return {left:0,top:0,right:0,bottom:0,width:0,height:0}; },
  offsetTop: 0,
});
const els = {};
const doc = {
  getElementById: id => (els[id] ||= mkEl(id)),
  createElement: t => mkEl(t),
  querySelector: () => mkEl(),
  querySelectorAll: () => [],
  addEventListener(){}, removeEventListener(){},
  body: mkEl("body"), documentElement: mkEl("html"),
  visibilityState: "visible", hidden: false, hasFocus: () => true, activeElement: null,
};
const win = {
  document: doc,
  localStorage: { getItem: () => null, setItem(){}, removeItem(){} },
  navigator: { platform: "Win32", clipboard: { writeText: async () => {} } },
  performance: { now: () => 0 },
  getComputedStyle: () => ({ getPropertyValue: () => "" }),
  requestAnimationFrame: fn => fn(),
  setTimeout: () => 0, clearTimeout(){}, setInterval: () => 0, clearInterval(){},
  addEventListener(){}, removeEventListener(){},
  fetch: async (url) => ({
    json: async () => url.startsWith("/api/componentes")
      ? { componentes: [
            {id:"analisis",nombre:"Analizar canciones nuevas",descripcion:"d",tamano_mb:290,instalado:false,depende_de:[]},
            {id:"genero",nombre:"Detectar género",descripcion:"d",tamano_mb:1000,instalado:false,depende_de:["analisis"]}
          ], instalacion: {id:"",estado:"",lineas:[],ultima:"",error:""} }
      : { ok: true, config_ok: true, first_run: false, doctor: {ok: true, missing: []}, busy: false,
          queue: [], playlists: [], log: [], log_next: 0,
          config: {export:{target:"virtualdj"}, analyzer:{genero:true}, genre:{}}, dj: {estado:"detectado"} }
  }),
  Audio: function(){ return { addEventListener(){}, pause(){}, play: async ()=>{} }; },
  console,
};
win.window = win; win.self = win;
process.on("unhandledRejection", e => { console.error(e); process.exit(1); });
vm.runInNewContext(
  script + "\nthis._run = async () => { await compLoad(); await compOpenModal(); renderSettings(); await compPrompt('analisis'); };",
  win, { filename: "index.html" }
);
win._run().then(() => {
  if (!els["comp-bar"].innerHTML.includes("Instalar herramientas")) throw new Error("Falta comp-bar");
  if (!els["comp-dlg"].innerHTML.includes("Analizar canciones nuevas")) throw new Error("Falta comp-dlg");
  console.log("BOOT_OK");
}).catch(e => { console.error(e); process.exit(1); });
"""
        html_path = str(ROOT / "djhub" / "ui" / "static" / "index.html")
        r = subprocess.run([node, "-e", probe, html_path], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr or r.stdout)
        self.assertIn("BOOT_OK", r.stdout)


if __name__ == "__main__":
    unittest.main()
