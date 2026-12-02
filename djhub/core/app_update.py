"""Actualización de DJ hub desde GitHub Releases, todo dentro de la app (sin abrir el navegador).

Revisa la última release, descarga DJhub-Setup.exe y lo ejecuta en silencio. En el repo de desarrollo (hay .git) solo avisa."""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

from djhub import __version__

REPO = "jp-joya/dj-hub"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
ASSET = "DJhub-Setup.exe"
APP_ROOT = Path(__file__).resolve().parent.parent.parent
CHECK_EVERY = 12 * 3600
STATE = {"current": __version__, "latest": "", "available": False, "notes": "", "downloading": False, "progress": 0,
         "ready": False, "error": "", "dev": False, "checked": 0}
_lock = threading.Lock()
_asset = {"url": "", "size": 0, "path": ""}


def _vtuple(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or ""))


def is_dev() -> bool:
    return (APP_ROOT / ".git").exists()


def newer(latest: str, current: str) -> bool:
    return bool(latest and _vtuple(latest) > _vtuple(current))


def _fetch_release() -> dict:
    req = urllib.request.Request(API, headers={"User-Agent": "dj-hub", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode("utf-8"))


def check(force=False) -> dict:
    if not force and time.time() - STATE["checked"] < CHECK_EVERY:
        return STATE
    try:
        rel = _fetch_release()
        latest = (rel.get("tag_name") or "").strip().lstrip("vV")
        a = next((x for x in rel.get("assets") or [] if x.get("name") == ASSET), None)
        with _lock:
            STATE.update(current=__version__, latest=latest, dev=is_dev(), checked=time.time(), error="",
                         notes=(rel.get("body") or "").strip()[:1500])
            STATE["available"] = newer(latest, __version__)
            if a:
                _asset.update(url=a.get("browser_download_url", ""), size=int(a.get("size") or 0))
            elif STATE["available"] and not STATE["dev"]:
                STATE["error"] = f"La versión {latest} no trae {ASSET}"
    except Exception as e:
        with _lock:
            STATE.update(dev=is_dev(), checked=time.time(), error=f"No se pudo buscar actualizaciones: {str(e)[:150]}")
    return STATE


def notes_for(version: str) -> dict:
    """Notas de una versión (la actual, tras actualizar): de STATE si ya se bajaron, si no de la release por tag. Falla en silencio."""
    v = (version or "").strip().lstrip("vV")
    if not re.fullmatch(r"\d+(\.\d+){0,3}", v):
        return {"ok": False, "notes": ""}
    if STATE["latest"] == v and STATE["notes"]:
        return {"ok": True, "notes": STATE["notes"]}
    try:
        req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/releases/tags/v{v}",
                                     headers={"User-Agent": "dj-hub", "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=8) as r:
            return {"ok": True, "notes": (json.loads(r.read().decode("utf-8")).get("body") or "").strip()[:1500]}
    except Exception:
        return {"ok": False, "notes": ""}


def _run_download():
    try:
        d = Path(tempfile.mkdtemp(prefix="djhub-update-"))
        dest = d / ASSET
        req = urllib.request.Request(_asset["url"], headers={"User-Agent": "dj-hub"})
        n = 0
        with urllib.request.urlopen(req, timeout=30) as r, open(dest, "wb") as f:
            total = int(r.headers.get("Content-Length") or _asset["size"] or 0)
            while True:
                b = r.read(256 * 1024)
                if not b:
                    break
                f.write(b)
                n += len(b)
                if total:
                    STATE["progress"] = min(99, int(n * 100 / total))
        if _asset["size"] and n != _asset["size"]:
            raise OSError(f"descarga incompleta ({n} de {_asset['size']} bytes)")
        _asset["path"] = str(dest)
        with _lock:
            STATE.update(downloading=False, progress=100, ready=True, error="")
    except Exception as e:
        with _lock:
            STATE.update(downloading=False, progress=0, ready=False, error=f"No se pudo descargar: {str(e)[:150]}")


def download() -> dict:
    with _lock:
        if STATE["dev"] or is_dev():
            return {"ok": False, "error": "Modo desarrollo: actualiza con git"}
        if STATE["downloading"] or STATE["ready"]:
            return {"ok": True, "already": True}
        if not (STATE["available"] and _asset["url"]):
            return {"ok": False, "error": "No hay actualización para descargar"}
        STATE.update(downloading=True, progress=0, error="")
    threading.Thread(target=_run_download, daemon=True).start()
    return {"ok": True}


SE_ERR_ACCESSDENIED = 5   # ShellExecuteW devuelve esto si el usuario dice «No» en el UAC
ERROR_CANCELLED = 1223


def _shell_execute_runas(exe: str, params: str) -> int:
    """Abre exe elevado (UAC). Devuelve el código de ShellExecuteW: > 32 si arrancó."""
    import ctypes
    from ctypes import wintypes
    fn = ctypes.windll.shell32.ShellExecuteW
    fn.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_int]
    fn.restype = ctypes.c_void_p
    return int(fn(None, "runas", exe, params, str(Path(exe).parent), 1) or 0)


def install(shutdown=None) -> dict:
    """Lanza el instalador en silencio (aparte de este proceso) y cierra el servidor para no bloquear archivos."""
    if is_dev():
        return {"ok": False, "error": "Modo desarrollo: actualiza con git"}
    if not sys.platform.startswith("win"):
        return {"ok": False, "error": "La instalación automática solo funciona en Windows"}
    if not STATE["ready"] or not Path(_asset["path"]).is_file():
        return {"ok": False, "error": "Primero descarga la actualización"}
    # el instalador pide administrador: con Popen fallaría (WinError 740); ShellExecute "runas" muestra el UAC
    # y espera la respuesta. Si se cancela, la app sigue abierta y avisa.
    try:
        r = _shell_execute_runas(_asset["path"], "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS")
    except OSError as e:
        return {"ok": False, "error": f"No se pudo iniciar el instalador: {e}"}
    if r in (SE_ERR_ACCESSDENIED, ERROR_CANCELLED):
        return {"ok": False, "error": "Se canceló el permiso de administrador: la actualización no se instaló. Vuelve a intentarlo y acepta el aviso de Windows."}
    if r <= 32:
        return {"ok": False, "error": f"No se pudo iniciar el instalador (código {r})"}

    def stop():
        time.sleep(1.5)
        (shutdown or (lambda: os._exit(0)))()
    threading.Thread(target=stop, daemon=True).start()
    return {"ok": True}


def watch():
    """Hilo: revisa al abrir (tras unos segundos) y luego cada 12 h."""
    time.sleep(10)
    while True:
        try:
            check(force=True)
        except Exception:
            pass
        time.sleep(CHECK_EVERY)
