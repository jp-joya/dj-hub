"""Rutas y configuración compartidas por todo DJ hub.

La configuración del usuario vive en un solo JSON (por defecto `config/config.json`,
fuera de git). Nada de rutas personales en el código: todo sale de ahí.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent          # carpeta del repo
CONFIG_DIR = ROOT / "config"
EXAMPLE = CONFIG_DIR / "config.example.json"


def config_path() -> Path:
    return Path(os.environ.get("DJHUB_CONFIG") or CONFIG_DIR / "config.json")


def data_dir() -> Path:
    """Datos del analizador (caché de análisis, calibración, modelo ONNX)."""
    d = Path(os.environ.get("DJHUB_DATA") or ROOT / "data")
    d.mkdir(parents=True, exist_ok=True)
    return d


def base_dir(raw: dict) -> Path:
    """Carpeta de trabajo: donde viven _config, _descargas, _papelera y _export.
    Por defecto la misma carpeta de música (formato antiguo); con `base_dir` pueden ir al lado,
    así la carpeta de música queda solo con canciones."""
    return Path(raw.get("base_dir") or raw.get("music_root") or ".").expanduser()


def load_raw(default=None):
    p = config_path()
    if not p.exists():
        return default
    return json.loads(p.read_text("utf-8"))


def save_raw(raw: dict):
    p = config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(raw, ensure_ascii=False, indent=2), "utf-8")
    os.replace(tmp, p)


def example() -> dict:
    return json.loads(EXAMPLE.read_text("utf-8")) if EXAMPLE.exists() else {}
