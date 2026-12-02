"""Revisa si yt-dlp está desactualizado y lo actualiza en segundo plano (sin bloquear la app).

SoundCloud y YouTube cambian seguido: con un yt-dlp viejo las descargas empiezan a fallar."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

from djhub.core import organizer as om

STATE = {"current": "", "latest": "", "outdated": False, "updating": False, "error": "", "done": "", "checked": 0}
_lock = threading.Lock()
CHECK_EVERY = 12 * 3600


def _vtuple(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or ""))


def current_version() -> str:
    try:
        r = subprocess.run(om.ytdlp_cmd() + ["--version"], capture_output=True, text=True, timeout=30,
                           encoding="utf-8", errors="replace")
        return r.stdout.strip().splitlines()[0] if r.returncode == 0 and r.stdout.strip() else ""
    except (OSError, subprocess.SubprocessError, IndexError):
        return ""


def latest_version() -> str:
    """Última versión publicada (GitHub; si falla, PyPI)."""
    srcs = (("https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest", lambda d: d.get("tag_name", "")),
            ("https://pypi.org/pypi/yt-dlp/json", lambda d: (d.get("info") or {}).get("version", "")))
    for url, pick in srcs:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "dj-hub", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=10) as r:
                v = pick(json.loads(r.read().decode("utf-8")))
            if v:
                return v
        except Exception:
            continue
    return ""


def check(force=False) -> dict:
    if not force and time.time() - STATE["checked"] < CHECK_EVERY:
        return STATE
    cur, last = current_version(), latest_version()
    with _lock:
        STATE.update(current=cur, latest=last or STATE["latest"], checked=time.time())
        STATE["outdated"] = bool(cur and last and _vtuple(last) > _vtuple(cur))
    return STATE


def _update_cmd() -> list[str]:
    """pip/uv si yt-dlp vive en el entorno de DJ hub (lo normal con el instalador); si es un .exe suelto, `yt-dlp -U`."""
    exe = shutil.which("yt-dlp")
    in_env = not exe or Path(exe).resolve().is_relative_to(Path(sys.prefix).resolve())
    if not in_env:
        return [exe, "-U"]
    uv = shutil.which("uv")
    if uv:
        return [uv, "pip", "install", "--python", sys.executable, "-U", "yt-dlp"]
    return [sys.executable, "-m", "pip", "install", "-U", "yt-dlp"]


def _run_update(on_done=None):
    cmd = _update_cmd()
    om.say(f"Actualizando yt-dlp: {' '.join(Path(cmd[0]).name if i == 0 else c for i, c in enumerate(cmd))}")
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=600, encoding="utf-8", errors="replace",
                           env={**os.environ, "PIP_DISABLE_PIP_VERSION_CHECK": "1"})
        ok = r.returncode == 0
        err = "" if ok else ((r.stderr or r.stdout).strip().splitlines() or ["error desconocido"])[-1][:300]
    except (OSError, subprocess.SubprocessError) as e:
        ok, err = False, str(e)[:300]
    cur = current_version()
    with _lock:
        STATE.update(updating=False, current=cur or STATE["current"], checked=time.time())
        STATE["outdated"] = bool(cur and STATE["latest"] and _vtuple(STATE["latest"]) > _vtuple(cur))
        if ok and not STATE["outdated"]:
            STATE.update(error="", done=cur)
            om.say(f"yt-dlp actualizado a {cur}")
        else:
            STATE["error"] = err or "No se pudo actualizar"
            if sys.platform.startswith("win") and not err:
                STATE["error"] += " (prueba: winget upgrade yt-dlp)"
            om.say(f"! No se pudo actualizar yt-dlp: {STATE['error']}")
    if on_done:
        on_done()


def update(on_done=None) -> dict:
    with _lock:
        if STATE["updating"]:
            return {"ok": True, "already": True}
        STATE.update(updating=True, error="", done="")
    threading.Thread(target=_run_update, args=(on_done,), daemon=True).start()
    return {"ok": True}


def watch():
    """Hilo: revisa al abrir (tras unos segundos) y luego cada 12 h."""
    time.sleep(8)
    while True:
        try:
            check(force=True)
        except Exception:
            pass
        time.sleep(CHECK_EVERY)
