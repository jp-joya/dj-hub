"""Detecta el hardware y decide qué modelos y dependencias instalar.

    python -m djhub hardware            muestra lo detectado y el plan
    python -m djhub hardware --install  instala lo que falta según el plan

Solo usa la librería estándar (corre antes de instalar nada).
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys

TORCH_CUDA = ["cu130", "cu128", "cu126"]
MIN_RAM_GB_GENRE = 6        # con menos RAM el modelo de género se desactiva
MIN_RAM_GB_GPU = 4
TRANSFORMERS = "transformers>=4.41,<5"


def _run(cmd, timeout=15):
    try:
        kw = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **kw).stdout
    except Exception:
        return ""


def ram_gb() -> float:
    try:
        if os.name == "nt":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                            ("avail", ctypes.c_ulonglong), ("a", ctypes.c_ulonglong), ("b", ctypes.c_ulonglong),
                            ("c", ctypes.c_ulonglong), ("d", ctypes.c_ulonglong), ("e", ctypes.c_ulonglong)]
            m = MS()
            m.l = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return round(m.total / 2 ** 30, 1)
        if sys.platform == "darwin":
            return round(int(_run(["sysctl", "-n", "hw.memsize"]) or 0) / 2 ** 30, 1)
        with open("/proc/meminfo") as f:
            return round(int(re.search(r"MemTotal:\s+(\d+)", f.read()).group(1)) / 2 ** 20, 1)
    except Exception:
        return 0.0


def gpus() -> list[str]:
    if os.name == "nt":
        out = _run(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_VideoController).Name"])
        return [x.strip() for x in out.splitlines() if x.strip()]
    if sys.platform == "darwin":
        out = _run(["system_profiler", "SPDisplaysDataType"])
        return re.findall(r"Chipset Model:\s*(.+)", out)
    out = _run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"])
    if out.strip():
        return [x.strip() for x in out.splitlines() if x.strip()]
    out = _run(["lspci"])
    return [ln.split(": ", 1)[-1] for ln in out.splitlines() if re.search(r"VGA|3D|Display", ln)]


def detect() -> dict:
    g = gpus()
    names = " / ".join(g).lower()
    if "nvidia" in names or "geforce" in names or "rtx" in names:
        vendor = "nvidia"
    elif re.search(r"\barc\b", names):
        vendor = "intel-arc"
    elif "amd" in names or "radeon" in names:
        vendor = "amd"
    elif sys.platform == "darwin" and platform.machine() == "arm64":
        vendor = "apple"
    elif g:
        vendor = "other"
    else:
        vendor = "none"
    return {"os": platform.system(), "arch": platform.machine(), "python": platform.python_version(),
            "cpu_cores": os.cpu_count() or 1, "ram_gb": ram_gb(), "gpus": g, "vendor": vendor}


def plan(hw: dict | None = None) -> dict:
    """-> {backend, genre, processes, pip: [[args]], notes}"""
    hw = hw or detect()
    notes, pip = [], []
    genre = hw["ram_gb"] == 0 or hw["ram_gb"] >= MIN_RAM_GB_GENRE
    backend = "cpu"
    if not genre:
        notes.append(f"{hw['ram_gb']} GB de RAM: el modelo de género (~1,5 GB en uso) se desactiva; el resto funciona.")
    v, win = hw["vendor"], hw["os"] == "Windows"
    if genre and v == "nvidia":
        backend = "cuda"
        pip.append(["install", "torch", "--index-url", f"https://download.pytorch.org/whl/{TORCH_CUDA[0]}"])
        notes.append("NVIDIA: PyTorch con CUDA (si falla, gpu.bat prueba otras versiones).")
    elif genre and v == "intel-arc":
        backend = "xpu"
        pip.append(["install", "torch", "--index-url", "https://download.pytorch.org/whl/xpu"])
    elif genre and v == "apple":
        backend = "mps"
        pip.append(["install", "torch"])
        notes.append("Apple Silicon: PyTorch usa la GPU (MPS).")
    elif genre and win and v in ("amd", "other"):
        backend = "directml"
        pip.append(["install", "torch"])
        pip.append(["install", "--upgrade", "onnxruntime-directml", "onnx", "onnxscript"])
        notes.append("AMD/otra GPU en Windows: ONNX Runtime con DirectML (el modelo se exporta a ONNX la primera vez).")
    elif genre:
        pip.append(["install", "torch", "--index-url", "https://download.pytorch.org/whl/cpu"])
        notes.append("Sin GPU compatible: el género corre en CPU (más lento, ~2-4 s por canción).")
    if genre:
        pip.append(["install", TRANSFORMERS])
    if hw["ram_gb"] and hw["ram_gb"] < MIN_RAM_GB_GPU:
        procs = 1
    else:
        procs = max(1, min(6, hw["cpu_cores"] - 2, int(hw["ram_gb"] // 2) if hw["ram_gb"] else 6))
    return {"backend": backend, "genre": genre, "processes": procs, "pip": pip, "notes": notes}


def install(p: dict, log=None, prefijo=None, extra=None):
    """Instala lo del plan. `log(linea)`: recibe la salida línea a línea (sin él, va a la consola).
    `prefijo`: comando del instalador (por defecto `python -m pip`; con uv, `[uv, "pip"]`) y `extra` sus
    argumentos tras `install` (con uv, `["--python", sys.executable]`)."""
    prefijo = prefijo or [sys.executable, "-m", "pip"]
    for args in p["pip"]:
        cmd = prefijo + args[:1] + (extra or []) + args[1:]
        if log is None:
            print(">", "pip", " ".join(args), flush=True)
            subprocess.run(cmd)
            continue
        log("> " + " ".join(args))
        kw = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                encoding="utf-8", errors="replace", **kw)
        for line in proc.stdout:
            if line.strip():
                log(line.rstrip())
        if proc.wait() != 0:
            raise RuntimeError(f"No se pudo instalar {args[1] if len(args) > 1 else 'el paquete'}")


def main(argv=None):
    argv = argv or []
    hw = detect()
    p = plan(hw)
    if "--json" in argv:
        print(json.dumps({"hardware": hw, "plan": p}, ensure_ascii=False, indent=1))
        return 0
    print(f"Sistema: {hw['os']} {hw['arch']} · Python {hw['python']}")
    print(f"CPU: {hw['cpu_cores']} núcleos · RAM: {hw['ram_gb']} GB")
    print(f"GPU: {' / '.join(hw['gpus']) or 'no detectada'}  ->  {hw['vendor']}")
    print(f"Plan: género {'sí' if p['genre'] else 'no'} · backend {p['backend']} · {p['processes']} procesos de análisis")
    for n in p["notes"]:
        print(" -", n)
    if "--install" in argv:
        install(p)
        save_to_config(p)
    return 0


def save_to_config(p: dict):
    """Guarda en la config lo que depende del hardware (si la config ya existe)."""
    from djhub import config as hubcfg
    raw = hubcfg.load_raw(None)
    if raw is None:
        return
    an = raw.setdefault("analyzer", {})
    an["genero"] = bool(p["genre"]) and an.get("genero", True)
    an["procesos"] = an.get("procesos") or p["processes"]
    raw["hardware"] = {"backend": p["backend"]}
    hubcfg.save_raw(raw)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
