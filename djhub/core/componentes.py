"""Componentes opcionales: lo pesado que solo hace falta para analizar canciones nuevas.

La app arranca, muestra la biblioteca, comparte y exporta sin ellos. Se instalan después, desde la propia app:

- `analisis` («Analizar canciones nuevas»): librosa y soundfile.
- `genero` («Detectar género»): PyTorch (u ONNX Runtime con DirectML), transformers y el modelo MAEST.
  Depende de `analisis`.

Lo pesado (librosa, torch…) se importa solo dentro de la función que lo usa. Quien lo necesite llama a
`exigir(id)`, que levanta `ComponenteFaltante` con un mensaje corto para el usuario.
"""
from __future__ import annotations

import importlib
import importlib.util
import os
import subprocess
import sys
import threading
from pathlib import Path

from djhub import config as hubcfg

ROOT = hubcfg.ROOT

# `modulos`: se considera instalado si hay TODOS los de `todos` y al menos uno de `alguno`.
COMPONENTES = [
    {"id": "analisis", "nombre": "Analizar canciones nuevas",
     "descripcion": "BPM, tonalidad, energía y hot cues de las canciones que bajas o importas.",
     "tamano_mb": 290, "depende_de": [], "todos": ["librosa", "soundfile"], "alguno": []},
    {"id": "genero", "nombre": "Detectar género",
     "descripcion": "Reconoce el subgénero de cada canción con un modelo de IA (descarga ~1 GB).",
     "tamano_mb": 1000, "depende_de": ["analisis"], "todos": ["transformers"], "alguno": ["torch", "onnxruntime"]},
]
PAQUETES_ANALISIS = ["librosa>=0.10", "soundfile"]      # los mismos que requirements-analisis.txt

_POR_ID = {c["id"]: c for c in COMPONENTES}


class ComponenteFaltante(Exception):
    """Lo que se pidió necesita un componente que no está instalado."""

    def __init__(self, id: str):
        self.id = id
        super().__init__(f"Necesita {_POR_ID[id]['nombre'] if id in _POR_ID else id}")


def _hay(modulo: str) -> bool:
    try:
        return importlib.util.find_spec(modulo) is not None
    except (ImportError, ValueError):        # ValueError: el módulo está bloqueado en sys.modules
        return False


def instalado(id: str) -> bool:
    c = _POR_ID[id]
    return (all(_hay(m) for m in c["todos"]) and (not c["alguno"] or any(_hay(m) for m in c["alguno"]))
            and all(instalado(d) for d in c["depende_de"]))


def exigir(id: str):
    """Levanta `ComponenteFaltante` si falta el componente (o uno del que depende)."""
    for d in _POR_ID[id]["depende_de"]:
        exigir(d)
    if not instalado(id):
        raise ComponenteFaltante(id)


def faltante(*ids: str) -> str:
    """El primer componente que falta de `ids` (vacío si todos están). Para responder `{"falta": id}`."""
    for i in ids:
        if not instalado(i):
            return i
    return ""


def estado() -> list[dict]:
    return [{"id": c["id"], "nombre": c["nombre"], "descripcion": c["descripcion"], "tamano_mb": c["tamano_mb"],
             "instalado": instalado(c["id"]), "depende_de": list(c["depende_de"])} for c in COMPONENTES]


# ---------------------------------------------------------------- instalación
def _uv() -> Path | None:
    exe = ROOT / "bin" / ("uv.exe" if os.name == "nt" else "uv")
    return exe if exe.is_file() else None


def _instalador() -> tuple[list[str], list[str]]:
    """-> (prefijo, extra) del instalador de paquetes: uv de la carpeta de la app o `python -m pip`."""
    uv = _uv()
    if uv:
        return [str(uv), "pip"], ["--python", sys.executable]
    return [sys.executable, "-m", "pip"], []


def _correr(cmd: list[str], log, error: str):
    kw = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}
    env = {**os.environ, "PYTHONUTF8": "1"}
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                errors="replace", cwd=str(ROOT), env=env, **kw)
    except OSError as e:
        raise RuntimeError(error) from e
    for line in proc.stdout:
        if line.strip():
            log(line.rstrip())
    if proc.wait() != 0:
        raise RuntimeError(error)


_CARGAR_MODELO = (
    "from djhub.analyzer import genre\n"
    "from djhub import config\n"
    "genre.ONNX_DIR = str(config.data_dir())\n"
    "genre.load_model()\n"
    "print('Modelo listo (' + str(genre._device) + ')')\n"
)


def instalar(id: str, log=print):
    """Instala el componente (y los que necesita), reportando líneas de progreso por `log`.
    Bloquea hasta terminar; levanta RuntimeError con un mensaje corto si algo falla."""
    if id not in _POR_ID:
        raise ValueError("Componente desconocido")
    for d in _POR_ID[id]["depende_de"]:
        if not instalado(d):
            instalar(d, log)
    if instalado(id):
        return
    prefijo, extra = _instalador()
    if id == "analisis":
        log("Instalando librerías de análisis…")
        cmd = prefijo + ["install"] + extra + PAQUETES_ANALISIS
        _correr(cmd, log, "No se pudo instalar el análisis. Revisa tu conexión e inténtalo de nuevo.")
    elif id == "genero":
        from djhub import hardware
        p = hardware.plan()
        if not p["genre"]:
            raise RuntimeError("Tu equipo tiene poca memoria para detectar género.")
        for n in p["notes"]:
            log(n)
        log("Instalando librerías del modelo…")
        try:
            hardware.install(p, log=log, prefijo=prefijo, extra=extra)
        except RuntimeError as e:
            raise RuntimeError("No se pudo instalar el detector de género. Revisa tu conexión e inténtalo de nuevo.") from e
        importlib.invalidate_caches()
        log("Descargando y preparando el modelo…")
        _correr([sys.executable, "-c", _CARGAR_MODELO], log, "No se pudo descargar el modelo de género.")
        hardware.save_to_config(p)
    importlib.invalidate_caches()
    if not instalado(id):
        raise RuntimeError("La instalación terminó pero el componente no quedó disponible. Reinicia DJ hub.")


# ------------------------------------------ instalación en segundo plano (la UI la consulta)
_lock = threading.Lock()
_inst = {"id": "", "estado": "", "lineas": [], "error": ""}   # estado: "" | "instalando" | "listo" | "error"
MAX_LINEAS = 300


def instalacion() -> dict:
    """Estado de la última instalación: {id, estado, lineas (últimas), ultima, error}."""
    with _lock:
        return {**_inst, "lineas": list(_inst["lineas"][-40:]), "ultima": _inst["lineas"][-1] if _inst["lineas"] else ""}


def iniciar(id: str) -> dict:
    """Lanza `instalar` en un hilo. -> {ok, id} o {ok: False, error}. Una instalación a la vez."""
    if id not in _POR_ID:
        return {"ok": False, "error": "Componente desconocido"}
    with _lock:
        if _inst["estado"] == "instalando":
            return {"ok": False, "error": "Ya hay una instalación en curso"}
        if instalado(id):
            return {"ok": True, "id": id, "ya": True}
        _inst.update(id=id, estado="instalando", lineas=[], error="")

    def log(linea):
        with _lock:
            _inst["lineas"] = (_inst["lineas"] + [str(linea)])[-MAX_LINEAS:]

    def trabajo():
        try:
            instalar(id, log)
            with _lock:
                _inst["estado"] = "listo"
        except Exception as e:  # noqa: BLE001
            with _lock:
                _inst.update(estado="error", error=str(e) or "No se pudo instalar")

    threading.Thread(target=trabajo, daemon=True, name="djhub-componentes").start()
    return {"ok": True, "id": id}
