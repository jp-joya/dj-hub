#!/usr/bin/env python3
"""
Interfaz de DJ hub en el navegador. Sin dependencias extra.

    python -m djhub            # abre http://127.0.0.1:8765
    python -m djhub --no-open  # sin abrir el navegador

Solo escucha en 127.0.0.1 y exige un token aleatorio (impide que otras paginas la usen).
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from djhub import config as hubcfg
from djhub.core import organizer as om
from djhub.core import pipeline
from djhub.core import app_update, notify, ytdlp_update

HERE = Path(__file__).resolve().parent
STATIC = HERE / "static"
TOKEN = secrets.token_urlsafe(24)


class App:
    def __init__(self):
        self.lock = threading.Lock()
        self.run: pipeline.Run | None = None
        self.log: list[str] = []
        self.config_ok = False
        self.config_msg = ""
        self.doctor = None
        self.hardware = None
        self.last_paths = []      # canciones de la última ejecución (para compartirlas)
        self.vpn = None
        self.queue: list[dict] = []     # playlists en cola: se procesan de a una, en orden
        self.qworker: threading.Thread | None = None
        self.qseq = 0
        self.done_seq = 0         # contador de trabajos terminados (la UI avisa aunque terminen entre dos consultas)
        self.done_log: list[dict] = []

    def add_log(self, text):
        lines = [ln for ln in text.splitlines() if ln.strip()]
        self.log.extend(lines)
        if lines and om.C.get("cfgdir"):           # también a disco, para poder revisar errores después
            try:
                import datetime
                stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                with open(om.C["cfgdir"] / "djhub.log", "a", encoding="utf-8") as f:
                    f.writelines(f"{stamp} {ln}" + chr(10) for ln in lines)
            except OSError:
                pass
        if len(self.log) > 3000:
            del self.log[:1000]

    @property
    def busy(self):
        return self.queue_busy

    @property
    def queue_busy(self):
        return bool(self.qworker and self.qworker.is_alive())


A = App()


class LogWriter:
    def write(self, s):
        A.add_log(s)
        return len(s)

    def flush(self):
        pass


def reload_config():
    """(re)carga la configuración; deja el motivo si falla"""
    try:
        om.C.clear()
        om.setup()
        A.config_ok, A.config_msg = True, ""
    except SystemExit as e:
        A.config_ok = False
        A.config_msg = (e.code if isinstance(e.code, str) else "No se pudo cargar la configuración").replace("ERROR: ", "")
    return A.config_ok


# ------------------------------------------------------------------ herramientas
def doctor(force=False):
    """Revisa yt-dlp y ffmpeg. -> {ok, faltan: [...], ayuda}"""
    if A.doctor and not force:
        return A.doctor
    y = shutil.which("yt-dlp")
    if not y:
        r = om.run_capture([sys.executable, "-m", "yt_dlp", "--version"])
        y = "python -m yt_dlp" if r.returncode == 0 else None
    missing = [n for n, ok in (("yt-dlp", y), ("ffmpeg", shutil.which("ffmpeg")), ("ffprobe", shutil.which("ffprobe"))) if not ok]
    if sys.platform.startswith("win"):
        help_ = "Instálalas con:  winget install yt-dlp ffmpeg   (luego cierra y vuelve a abrir DJ hub)"
    elif sys.platform == "darwin":
        help_ = "Instálalas con:  brew install yt-dlp ffmpeg"
    else:
        help_ = "Instálalas con el gestor de paquetes de tu sistema (yt-dlp y ffmpeg)."
    A.doctor = {"ok": not missing, "missing": missing, "help": help_}
    return A.doctor


# ------------------------------------------------------------------ trabajos
def start(run: pipeline.Run, fn, *args, kind="otro"):
    """Encola un trabajo con un Run ya creado (revisión, exportar…): corre en serie con los demás."""
    return enqueue_job(kind, run.label, lambda R: fn(*args), run=run)


def enqueue_job(kind, label, fn, key=None, run=None):
    """Encola un trabajo genérico -> respuesta para la UI (posición en la cola)."""
    with A.lock:
        if key is not None and any(q["status"] == "en cola" and q["kind"] == kind and q.get("key") == key for q in A.queue):
            return {"ok": False, "error": "Ese trabajo ya está en la cola"}
    jid = enqueue([], label, kind=kind, fn=fn, key=key, run=run)
    pos = sum(1 for q in A.queue if q["status"] == "en cola")
    return {"ok": True, "queued": 1, "position": pos, "job": jid}


def start_run(source: str, force=False, steps: dict | None = None, dest: str = ""):
    """Agrega a la cola: cada link es una playlist; se procesan de a una (las canciones de una
    playlist sí bajan en paralelo). Se puede agregar mientras otra está en curso."""
    from djhub.core import links
    text = (source or "").strip()
    urls = links.split_links(text)
    if text and not urls:
        return {"ok": False, "error": "Pega un link que empiece por https:// (SoundCloud o YouTube)"}
    if not urls and not om.audio_files(om.C["inbox"]):
        return {"ok": False, "error": "Pega un link de SoundCloud o YouTube"}
    if urls and not force and A.vpn and A.vpn.get("on") is False:
        return {"ok": False, "confirm": "vpn", "detail": A.vpn.get("detail", "")}
    dest = om.safe_name(dest) if dest else ""
    known = {u for q in A.queue if q["status"] in ("en cola", "procesando") for u in q["urls"]}
    added = 0
    for u in urls or [""]:
        if u and u in known:
            continue
        enqueue([u] if u else [], u or (job_label(om.audio_files(om.C["inbox"])) if om.C["inbox"].exists() else "Nuevas"), steps, dest, kind="descarga" if u else "nuevas")
        added += 1
    if not added:
        return {"ok": False, "error": "Esa playlist ya está en la cola"}
    return {"ok": True, "queued": added, "position": sum(1 for q in A.queue if q["status"] == "en cola")}


def enqueue(urls, label, steps=None, dest="", pname="", kind="descarga", fn=None, key=None, run=None):
    with A.lock:
        A.qseq += 1
        jid = A.qseq
        A.queue.append({"id": jid, "urls": urls, "label": label, "steps": steps, "dest": dest, "pname": pname,
                        "kind": kind, "fn": fn, "key": key, "preset": run,
                        "status": "en cola", "added": time.time(), "run": None})
    kick_queue()
    return jid


def kick_queue():
    with A.lock:
        if A.queue_busy or not any(q["status"] == "en cola" for q in A.queue):
            return
        A.qworker = threading.Thread(target=queue_worker, daemon=True)
        A.qworker.start()


def queue_worker():
    while True:
        with A.lock:
            item = next((q for q in A.queue if q["status"] == "en cola"), None)
            if item is None:
                return
            R = item.get("preset") or pipeline.Run(item["label"])
            item.update(status="procesando", run=R, started=time.time())
            A.run = R
        w = LogWriter()
        with contextlib.redirect_stdout(w), contextlib.redirect_stderr(w):
            try:
                if item.get("fn"):
                    item["fn"](R)
                else:
                    pipeline.run(R, item["urls"], steps=item["steps"], dest=item["dest"], pname=item["pname"])
            except BaseException as e:  # noqa: BLE001
                R.error = R.error or f"{type(e).__name__}: {e}"
                R.phase, R.finished = "Error", time.time()
        first = next(iter(R.tracks.values()), {}) if R.tracks else {}
        if item.get("kind", "descarga") == "descarga":
            item["label"] = item.get("pname") or first.get("playlist") or item["label"]
        item["status"] = "cancelada" if R.phase == "Cancelado" else "con error" if R.error else "lista"
        if item.get("kind", "descarga") in ("descarga", "biblioteca", "nuevas"):
            A.last_paths = list(R.done_paths)
        snap = R.snapshot()
        with A.lock:
            A.done_seq += 1
            A.done_log = (A.done_log + [{"seq": A.done_seq, "kind": item.get("kind", "descarga"), "label": item["label"], "status": item["status"],
                                         "counts": snap["counts"], "tracks": len(snap["tracks"])}])[-20:]
            entry, more = A.done_log[-1], any(q["status"] == "en cola" for q in A.queue)
        try:
            notify.job_done(entry, more, om.C["cfg"].get("notify_done", True) is not False)
        except Exception:
            pass


def queue_state():
    out = []
    waiting = [q["id"] for q in A.queue if q["status"] == "en cola"]
    for q in A.queue[-30:]:
        snap = q["run"].snapshot() if q["run"] else None
        first = (snap["tracks"][0].get("playlist") if snap and snap["tracks"] and q.get("kind", "descarga") == "descarga" else None)
        out.append({"id": q["id"], "label": first or q["label"], "status": q["status"], "dest": q["dest"],
                    "n_urls": len(q["urls"]), "run": snap, "kind": q.get("kind", "descarga"),
                    "position": waiting.index(q["id"]) + 1 if q["id"] in waiting else None,
                    "started": snap["started"] if snap else None, "finished": snap["finished"] if snap else None})
    return out


def jobs_summary():
    cur = next((q for q in A.queue if q["status"] == "procesando"), None)
    return {"running": cur["label"] if cur else None, "running_kind": cur.get("kind", "descarga") if cur else None,
            "waiting": sum(1 for q in A.queue if q["status"] == "en cola")}


def find_track(key: str, item_id=None):
    for q in reversed(A.queue):
        if q["run"] and (item_id is None or q["id"] == item_id) and key in q["run"].tracks:
            return q, q["run"].tracks[key]
    if A.run and key in A.run.tracks:
        return None, A.run.tracks[key]
    return None, None


def retry(body: dict):
    """Reintenta canciones que fallaron al descargar: se agregan a la cola como una playlist más."""
    groups = {}
    keys = body.get("keys")
    for q in A.queue:
        R = q["run"]
        if not R or (body.get("item") and q["id"] != body["item"]):
            continue
        for k, t in list(R.tracks.items()):
            if t.get("retry") and t.get("url") and (not keys or k in keys) and t["status"] in (pipeline.ERROR, pipeline.SKIPPED):
                g = groups.setdefault(t.get("playlist") or q["label"], {"urls": [], "dest": q["dest"], "steps": q["steps"]})
                if t["url"] not in g["urls"]:
                    g["urls"].append(t["url"])
                    R.set(k, step="Reintentando: en cola", retry=False)
    if not groups:
        return {"ok": False, "error": "No hay canciones fallidas para reintentar"}
    for pl, g in groups.items():
        enqueue(g["urls"], f"Reintento: {pl}", g["steps"], g["dest"], pname=pl)
    return {"ok": True, "queued": sum(len(g["urls"]) for g in groups.values())}


def job_label(paths, steps=()) -> str:
    """Nombre de un trabajo sobre canciones (nunca la carpeta): 1 -> "Acción: Artista - Título"; varias -> "N canciones ..."."""
    exp = list(steps or []) == ["exportar"]
    if len(paths) == 1:
        return f"{'Exportando' if exp else 'Procesando'}: {Path(paths[0]).stem}"
    return f"{len(paths)} canciones {'exportándose' if exp else 'procesándose'}"


def start_library(body: dict):
    from djhub.core import catalog
    paths = list(body.get("paths") or [])      # exactamente lo elegido; lista vacía no significa "todas"
    if not paths and not body.get("pendientes"):
        return {"ok": False, "error": "No seleccionaste canciones"}
    if body.get("pendientes"):
        data = catalog.scan()
        steps = body.get("steps") or []
        paths = [t["path"] for t in data["tracks"] if
                 ("analisis" in steps and (not t["analyzed"] or not t["camelot"])) or ("cues" in steps and not t["cues"])
                 or ("nombre" in steps and not t["name_ok"])
                 or ("genero" in steps and t["analyzed"] and t["suggested"] and not t["genre_ok"]) or ("exportar" in steps and not t["in_vdj"] and not t["in_rb"])]
    if not paths:
        return {"ok": False, "error": "No hay canciones que procesar con esos pasos"}
    steps = body.get("steps") or []
    target = body.get("target") if body.get("target") in ("virtualdj", "rekordbox") else None

    def job(R):
        catalog.process(R, paths, steps, target=target)

    return enqueue_job("biblioteca", job_label(paths, steps), job, key=(tuple(paths), tuple(steps)))


IMPORT_EXT = {".mp3", ".wav", ".flac", ".aiff", ".aif", ".m4a", ".ogg"}
IMPORT_MAX = 500 * 1024 * 1024


def save_import(name: str, stream, length: int) -> dict:
    """Guarda un audio soltado en la ventana dentro de la bandeja (Nuevas). Nunca pisa: si existe, añade " (2)"."""
    base = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    ext = Path(base).suffix.lower()
    if ext not in IMPORT_EXT:
        return {"ok": False, "error": f"Formato no admitido: {ext or base}"}
    if length <= 0 or length > IMPORT_MAX:
        return {"ok": False, "error": "El archivo está vacío" if length <= 0 else "El archivo pesa más de 500 MB"}
    stem = om.safe_name(Path(base).stem) or "audio"
    d = om.C["inbox"]
    d.mkdir(parents=True, exist_ok=True)
    n, dest, f = 1, d / (stem + ext), None
    while f is None:
        try:
            f = open(dest, "xb")
        except FileExistsError:
            n += 1
            dest = d / f"{stem} ({n}){ext}"
    got = 0
    try:
        with f:
            while got < length:
                b = stream.read(min(1 << 20, length - got))
                if not b:
                    break
                f.write(b)
                got += len(b)
    except OSError as e:
        got = -1
        err = str(e)
    if got != length:
        with contextlib.suppress(OSError):
            dest.unlink()
        return {"ok": False, "error": "Se cortó la subida" if got >= 0 else f"No se pudo guardar: {err}"}
    return {"ok": True, "path": str(dest), "name": dest.name}


def missing_action(action: str, body: dict):
    from djhub.core import missing
    ids = body.get("ids")             # None = todas; [] = ninguna seleccionada
    if action in ("search", "download") and ids is not None and not ids:
        return {"ok": False, "error": "No hay canciones seleccionadas con versión elegida"}
    if action == "pick":
        y = yt_id(body.get("yt") or "") if body.get("yt") else None
        if body.get("yt") and not y:
            return {"ok": False, "error": "No entendí ese link de YouTube"}
        missing.set_pick(body.get("id", ""), y)
        return {"ok": True}
    if action == "remove":
        return {"ok": True, "removed": missing.remove(ids or [])}
    if action == "txt":
        files = missing.export_txt()
        if not files:
            return {"ok": False, "error": "No hay faltantes que exportar"}
        try:
            open_path(files[0].parent)
        except Exception:  # sin entorno gráfico: igual quedan guardados
            pass
        return {"ok": True, "folder": str(files[0].parent), "files": [f.name for f in files]}
    if action in ("search", "download"):
        label = "Faltantes: " + ("buscar en YouTube" if action == "search" else "descargar de YouTube")
        if action == "search":
            return enqueue_job("faltantes", label, lambda R: missing.search(R, ids))
        steps = {k: bool(v) for k, v in (body.get("steps") or {}).items() if k in pipeline.STEPS}
        dl_ids = ids or [i["id"] for i in missing.load() if i.get("pick")]
        return enqueue_job("faltantes", label, lambda R: missing.download(R, dl_ids, steps))
    return {"ok": False, "error": "Acción desconocida"}


def clear_queue(body: dict):
    if A.busy:
        return {"ok": False, "error": "Espera a que termine el proceso en curso"}
    keys = body.get("keys")
    n = pipeline.clear_queue(A.run, keys if keys else None)
    if not keys:                      # limpiar todo: también las listas de la pantalla y la revisión
        n += len(om.load_review())
        om.save_review([])
        A.run = None
        A.queue = [q for q in A.queue if q["status"] in ("en cola", "procesando")]
    return {"ok": True, "removed": n}


def yt_id(text: str):
    t = (text or "").strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{6,20}", t):
        return t
    m = re.search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{11})(?:[&?/]|$)", t)
    return m.group(1) if m else None


def apply_review(answers: list):
    """Aplica las respuestas de la revisión. Las de YouTube descargan y pasan por el flujo completo."""
    for a in answers:
        if a.get("type") == "yt" and a.get("yt_id"):
            a["yt_id"] = yt_id(a["yt_id"])
    yt = [a for a in answers if a.get("type") == "yt"]
    rest = [a for a in answers if a.get("type") != "yt"]
    if not [a for a in yt if a.get("yt_id")]:      # nada que descargar: se aplica al instante
        if A.busy:
            return {"ok": False, "error": "Espera a que termine el proceso en curso"}
        w = LogWriter()
        with contextlib.redirect_stdout(w), contextlib.redirect_stderr(w):
            if rest:
                om.jsave(om.C["cfgdir"] / "decisiones.json", {"answers": rest})
                om.cmd_apply(argparse.Namespace(config=None, file=None))
            if yt:
                pipeline.apply_youtube(pipeline.Run("revisión"), yt)
        reload_config()
        return {"ok": True, "applied": len(answers)}
    R = pipeline.Run("Revisión: descargas de YouTube")

    def job():
        if rest:
            om.jsave(om.C["cfgdir"] / "decisiones.json", {"answers": rest})
            om.cmd_apply(argparse.Namespace(config=None, file=None))
        pipeline.apply_youtube(R, yt)

    return start(R, job)


# ------------------------------------------------------------------- estado
def get_state(since=0):
    first = not hubcfg.config_path().exists()
    st = {"first_run": first, "config_ok": A.config_ok, "config_msg": A.config_msg, "doctor": doctor(),
          "busy": A.busy, "run": A.run.snapshot() if A.run else None, "hardware": A.hardware, "vpn": A.vpn,
          "queue": queue_state(), "queue_busy": A.queue_busy, "jobs": jobs_summary(),
          "log": A.log[since:], "log_next": len(A.log), "example": hubcfg.example(), "ytdlp": dict(ytdlp_update.STATE),
          "update": dict(app_update.STATE), "done_seq": A.done_seq, "done_log": list(A.done_log)}
    if A.config_ok:
        review = om.load_review() if not A.busy else []
        if any(i.get("type") == "genre" for i in review):          # punto de escucha para el ▶ de la revisión
            from djhub import exporters
            from djhub.core.catalog import _preview_at
            cache = {os.path.normcase(k): v for k, v in exporters.load_cache().items()}
            for i in review:
                if i.get("type") == "genre":
                    v = cache.get(os.path.normcase(i.get("path", "")))
                    i["preview_at"] = _preview_at(v) if v else 0
        yt_left = [i for i in review if i.get("type") == "yt"]
        if yt_left:
            from djhub.core import youtube
            st["claude_prompt"] = youtube.claude_prompt(yt_left)
        from djhub.core import missing
        st["missing_count"] = len(missing.load())
        st.update(config=om.C["raw"], last_count=len(A.last_paths), review=review,
                  inbox_count=len(om.audio_files(om.C["inbox"])), counts=om.count_collection() if not A.busy else {},
                  music_root=str(om.C["root"]), folder_options=om.folder_options(),
                  all_folders=sorted(x.name for x in om.C["root"].iterdir() if x.is_dir() and not x.name.startswith((".", "_"))
                                     and x.resolve() != om.C["inbox"].resolve()),
                  excluded=om.C["cfg"].get("exclude", []))
    return st


def save_config(raw):
    if not isinstance(raw, dict) or not raw.get("music_root"):
        return {"ok": False, "error": "Falta la carpeta de música"}
    base = hubcfg.load_raw(None) or hubcfg.example()
    merged = {**base, **raw}
    root = Path(merged["music_root"]).expanduser()
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return {"ok": False, "error": f"No pude crear {root}: {e}"}
    hubcfg.save_raw(merged)
    ok = reload_config()
    return {"ok": ok, "error": A.config_msg}


def rename_genre(old: str, new: str):
    """Renombrar o fusionar una carpeta de género desde ajustes."""
    from djhub.core import genres
    if A.busy:
        return {"ok": False, "error": "Espera a que termine el proceso en curso"}
    raw = hubcfg.load_raw({})
    res = genres.rename_folder(raw, om.C["root"], old, new, om.safe_name)
    if not res["ok"]:
        return res
    hubcfg.save_raw(raw)
    # la caché del analizador usa la ruta: actualizarla para no volver a analizar
    from djhub.analyzer import cache as acache
    a, b = str(om.C["root"] / old) + os.sep, str(om.C["root"] / om.safe_name(new)) + os.sep

    def fn(c):
        for k in [k for k in c if k.startswith(a)]:
            c[b + k[len(a):]] = c.pop(k)
    acache.update(fn)
    reload_config()
    om.collection_index()
    return res


def share_job(kind: str, body: dict):
    """Exportar (rekordbox / paquete para compartir) o importar un paquete, en segundo plano."""
    from djhub import exporters
    names = {"rekordbox": "Exportar a rekordbox", "paquete": "Paquete para compartir", "importar": "Importar paquete"}
    R = pipeline.Run(names[kind])
    R.phase = names[kind]

    def job():
        raw = om.C["raw"]
        if kind == "rekordbox":
            out = exporters.export_rekordbox(raw, log=om.say)
            R.note(f"XML listo: {out}")
        elif kind == "paquete":
            paths = None
            if body.get("ultima") and A.last_paths:
                paths = A.last_paths
            out = exporters.export_pack(raw, folder=body.get("carpeta") or None, paths=paths,
                                        audio=bool(body.get("audio", True)), log=om.say)
            R.note(f"Paquete listo: {out}")
            open_path(out.parent)
        else:
            res = exporters.import_pack(raw, Path(body["path"]), log=om.say)
            R.note(f"Importadas {res['importadas']}, ya estaban {res['ya_estaban']}, sin archivo {res['sin_archivo']}")
            exporters.after_import(raw, log=om.say)
            om.collection_index()
        R.phase, R.finished = "Terminado", time.time()

    return start(R, job)


def pick_file(initial=""):
    try:
        import tkinter
        from tkinter import filedialog
    except Exception:
        return None
    root = tkinter.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        path = filedialog.askopenfilename(initialdir=initial or None, title="Elige el paquete",
                                          filetypes=[("Paquete de DJ hub", "*.zip"), ("Todos", "*.*")])
    finally:
        root.destroy()
    return path or ""


def pick_folder(initial=""):
    """Diálogo nativo para elegir carpeta (tkinter). None si no hay entorno gráfico."""
    try:
        import tkinter
        from tkinter import filedialog
    except Exception:
        return None
    root = tkinter.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        path = filedialog.askdirectory(initialdir=initial or None, title="Elige la carpeta")
    finally:
        root.destroy()
    return path or ""


def open_folder(what):
    c = om.C
    path = {"root": c["root"], "inbox": c["inbox"], "trash": c["trash"], "export": c["export"]}.get(what)
    if not path:
        return False
    path.mkdir(parents=True, exist_ok=True)
    return open_path(path)


def reveal_file(raw):
    """Abre el Explorador con la canción seleccionada (solo archivos de la biblioteca)."""
    f = Path(raw)
    try:
        f.resolve().relative_to(om.C["root"].resolve())
    except (ValueError, OSError):
        return {"ok": False, "error": "La canción no está en tu biblioteca"}
    if not f.exists():
        return {"ok": False, "error": "El archivo ya no existe"}
    if sys.platform.startswith("win"):
        subprocess.Popen(["explorer", "/select,", str(f)])
        return {"ok": True}
    return {"ok": open_path(f.parent)}


def open_path(path):
    if sys.platform.startswith("win"):
        os.startfile(str(path))  # noqa
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])
    return True


# -------------------------------------------------------------------- HTTP
class H(BaseHTTPRequestHandler):
    def log_message(self, *a):  # silencio
        pass

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False, default=str))

    def _host_ok(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")

    def _auth(self):
        if self.path.startswith(("/api/audio?", "/api/cover?")):   # <audio>/<img> no mandan cabeceras: token en la URL
            from urllib.parse import parse_qs, urlsplit
            return self._host_ok() and parse_qs(urlsplit(self.path).query).get("t", [""])[0] == TOKEN
        return self._host_ok() and self.headers.get("X-Token") == TOKEN

    def _audio(self):
        """Sirve un archivo de la biblioteca para escucharlo (con Range, para poder adelantar)."""
        from urllib.parse import parse_qs, urlsplit
        q = parse_qs(urlsplit(self.path).query)
        p = Path(q.get("p", [""])[0])
        try:
            p.resolve().relative_to(om.C["root"].resolve())
        except ValueError:
            return self._send(403, "forbidden", "text/plain")
        if not p.is_file():
            return self._send(404, "not found", "text/plain")
        ctype = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac", ".flac": "audio/flac", ".wav": "audio/wav",
                 ".ogg": "audio/ogg", ".opus": "audio/ogg", ".webm": "audio/webm"}.get(p.suffix.lower(), "application/octet-stream")
        size = p.stat().st_size
        start, end = 0, size - 1
        m = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
        if m:
            if m.group(1):
                start = int(m.group(1))
                end = int(m.group(2)) if m.group(2) else end
            elif m.group(2):
                start = max(0, size - int(m.group(2)))
        end = min(end, size - 1)
        self.send_response(206 if m else 200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if m:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        try:
            with open(p, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(65536, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (ConnectionError, OSError):
            pass

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, "forbidden", "text/plain")
        path = self.path.split("?")[0]
        if path == "/":
            html = (STATIC / "index.html").read_text("utf-8")
            return self._send(200, html.replace("__TOKEN__", TOKEN), "text/html")
        if path in _ICONS:                       # íconos de la ventana (barra de tareas nítida)
            name, ctype = _ICONS[path]
            data = (STATIC / name).read_bytes() if name else json.dumps(_MANIFEST).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "max-age=86400")
            self.end_headers()
            with contextlib.suppress(ConnectionError, OSError):
                self.wfile.write(data)
            return
        if not self._auth():
            return self._json({"error": "token"}, 403)
        if path == "/api/audio" and A.config_ok:
            return self._audio()
        if path == "/api/cover" and A.config_ok:
            from urllib.parse import parse_qs, urlsplit
            from djhub.core import catalog
            q = parse_qs(urlsplit(self.path).query)
            c = catalog.cover(q.get("p", [""])[0], int(q.get("s", ["0"])[0] or 0))
            if not c:
                self.send_response(204)
                self.send_header("Cache-Control", "max-age=600")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", c[1])
            self.send_header("Content-Length", str(len(c[0])))
            self.send_header("Cache-Control", "max-age=86400")
            self.end_headers()
            with contextlib.suppress(ConnectionError, OSError):
                self.wfile.write(c[0])
            return
        if path == "/api/track_log":
            from urllib.parse import parse_qs, urlsplit
            q = parse_qs(urlsplit(self.path).query)
            key = q.get("key", [""])[0]
            item = int(q["item"][0]) if q.get("item") else None
            qi, t = find_track(key, item)
            runs = [qi["run"]] if qi else [x["run"] for x in A.queue if x["run"]] + ([A.run] if A.run else [])
            log = next((r.logs.get(key) for r in runs if r and r.logs.get(key)), "")
            return self._json({"log": log, "detail": (t or {}).get("detail", ""), "title": (t or {}).get("title", "")})
        if path == "/api/history" and A.config_ok:
            from djhub.core import history
            return self._json({"items": history.load()})
        if path == "/api/missing" and A.config_ok:
            from djhub.core import missing
            items = missing.load()
            return self._json({"items": items, "claude_prompt": missing.claude_prompt([i["id"] for i in items if not i.get("pick")]),
                               "txt": missing.playlists_text()})
        if path == "/api/library/styles" and A.config_ok:
            from djhub.core import catalog
            return self._json({"styles": catalog.known_styles(), "tags": catalog.known_tags()})
        if path == "/api/library/track" and A.config_ok:
            from urllib.parse import parse_qs, urlsplit
            from djhub.core import catalog
            return self._json(catalog.track_detail(parse_qs(urlsplit(self.path).query).get("p", [""])[0]))
        if path == "/api/library" and A.config_ok:
            from djhub.core import catalog
            return self._json(catalog.scan())
        if path == "/api/state":
            A.last_seen = time.time()
            m = re.search(r"since=(\d+)", self.path)
            return self._json(get_state(int(m.group(1)) if m else 0))
        self._send(404, "not found", "text/plain")

    def do_POST(self):
        if not self._auth():
            return self._json({"error": "token"}, 403)
        if self.path.startswith("/api/import_file?"):
            from urllib.parse import parse_qs, urlsplit
            n = int(self.headers.get("Content-Length") or 0)
            if not A.config_ok:
                return self._json({"ok": False, "error": "Primero completa la configuración"})
            if n > IMPORT_MAX:
                self.close_connection = True
                return self._json({"ok": False, "error": "El archivo pesa más de 500 MB"})
            return self._json(save_import(parse_qs(urlsplit(self.path).query).get("name", [""])[0], self.rfile, n))
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return self._json({"ok": False, "error": "JSON inválido"}, 400)
        p = self.path
        if p == "/api/config":
            return self._json(save_config(body.get("config")))
        if p == "/api/doctor":
            return self._json(doctor(force=True))
        if p == "/api/ytdlp/check":
            return self._json({"ok": True, **ytdlp_update.check(force=True)})
        if p == "/api/ytdlp/update":
            if A.busy:
                return self._json({"ok": False, "error": "Hay descargas en curso: actualiza cuando terminen"})
            return self._json(ytdlp_update.update(on_done=lambda: doctor(force=True)))
        if p == "/api/focus":
            notify.set_focus(body.get("focused", True))
            return self._json({"ok": True})
        if p == "/api/update/check":
            return self._json({"ok": True, **app_update.check(force=True)})
        if p == "/api/update/notes":
            return self._json(app_update.notes_for(str(body.get("version") or "")))
        if p == "/api/update/download":
            return self._json(app_update.download())
        if p == "/api/update/install":
            if A.busy:
                return self._json({"ok": False, "error": "Hay procesos en curso: instala cuando terminen"})
            return self._json(app_update.install())
        if p == "/api/pickfolder":
            path = pick_folder(body.get("initial", ""))
            return self._json({"ok": path is not None, "path": path or ""})
        if not A.config_ok:
            return self._json({"ok": False, "error": "Primero completa la configuración"})
        if p == "/api/run":
            steps = {k: bool(v) for k, v in (body.get("steps") or {}).items() if k in pipeline.STEPS}
            return self._json(start_run(body.get("source", ""), bool(body.get("force")), steps, body.get("dest") or ""))
        if p == "/api/cancel":
            if body.get("all"):
                for q in A.queue:
                    if q["status"] == "en cola":
                        q["status"] = "cancelada"
            pipeline.cancel(A.run)
            return self._json({"ok": True})
        if p == "/api/cancel_track":
            q, t = find_track(body.get("key", ""), body.get("item"))
            if not t or not t.get("url"):
                return self._json({"ok": False, "error": "Esa canción no se está descargando"})
            om.cancel_url(t["url"])
            return self._json({"ok": True})
        if p == "/api/queue/remove":
            A.queue = [q for q in A.queue if not (q["id"] == body.get("id") and q["status"] == "en cola")]
            return self._json({"ok": True})
        if p == "/api/queue/clear_queued":
            A.queue = [q for q in A.queue if q["status"] != "en cola"]
            return self._json({"ok": True})
        if p == "/api/queue/clear_done":
            A.queue = [q for q in A.queue if q["status"] in ("en cola", "procesando")]
            return self._json({"ok": True})
        if p == "/api/retry":
            return self._json(retry(body))
        if p.startswith("/api/missing/"):
            return self._json(missing_action(p.rsplit("/", 1)[1], body))
        if p == "/api/queue/clear":
            return self._json(clear_queue(body))
        if p == "/api/library/dismiss":
            from djhub.core import catalog
            if A.busy:
                return self._json({"ok": False, "error": "Espera a que termine el proceso en curso"})
            return self._json({"ok": True, "n": catalog.dismiss(body.get("paths") or [])})
        if p == "/api/library/dupok":
            from djhub.core import catalog
            return self._json(catalog.dup_keep(body.get("paths") or []))
        if p == "/api/library/delete":
            from djhub.core import catalog
            if A.busy:
                return self._json({"ok": False, "error": "Espera a que termine el proceso en curso"})
            return self._json(catalog.delete(body.get("paths") or []))
        if p == "/api/library/undo":
            from djhub.core import catalog
            if A.busy:
                return self._json({"ok": False, "error": "Espera a que termine el proceso en curso"})
            res = catalog.undo(body.get("moved") or {})
            om.collection_index()
            return self._json(res)
        if p in ("/api/library/edit", "/api/library/bulk"):
            from djhub.core import catalog
            if A.busy:
                return self._json({"ok": False, "error": "Espera a que termine el proceso en curso"})
            try:
                if p.endswith("edit"):
                    res = catalog.edit(body.get("path", ""), body.get("changes") or {})
                else:
                    res = catalog.bulk_edit(body.get("paths") or [], body.get("changes") or {})
            except (ValueError, TypeError) as e:
                return self._json({"ok": False, "error": f"Valor inválido: {e}"})
            om.collection_index()
            return self._json(res)
        if p == "/api/library/process":
            return self._json(start_library(body))
        if p == "/api/review":
            return self._json(apply_review(body.get("answers") or []))
        if p == "/api/export":
            kind = body.get("tipo")
            if kind not in ("rekordbox", "paquete"):
                return self._json({"ok": False, "error": "Tipo de exportación desconocido"})
            return self._json(share_job(kind, body))
        if p == "/api/import":
            if not body.get("path") or not Path(body["path"]).is_file():
                return self._json({"ok": False, "error": "Elige el archivo .zip del paquete"})
            return self._json(share_job("importar", body))
        if p == "/api/pickfile":
            path = pick_file(body.get("initial", ""))
            return self._json({"ok": path is not None, "path": path or ""})
        if p == "/api/genres/create":
            name = om.safe_name((body.get("name") or "").strip())
            if not name or name.startswith((".", "_")):
                return self._json({"ok": False, "error": "Escribe un nombre válido"})
            d = om.C["root"] / name
            if d.exists():
                return self._json({"ok": False, "error": f"Ya existe la carpeta {name}"})
            d.mkdir(parents=True)
            return self._json({"ok": True, "name": name})
        if p == "/api/genres/rename":
            return self._json(rename_genre(body.get("old", ""), body.get("new", "")))
        if p == "/api/open":
            try:
                if body.get("reveal"):
                    return self._json(reveal_file(body["reveal"]))
                return self._json({"ok": open_folder(body.get("what"))})
            except Exception as e:  # noqa
                return self._json({"ok": False, "error": str(e)})
        self._send(404, "not found", "text/plain")


def _find_app_browser():
    """Edge o Chrome para abrir DJ hub en su propia ventana (modo app, sin pestañas ni barra)."""
    if os.name != "nt":
        return shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("microsoft-edge")
    for base in (os.environ.get("PROGRAMFILES(X86)"), os.environ.get("PROGRAMFILES"), os.environ.get("LOCALAPPDATA")):
        for rel in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
            if base and Path(base, rel).is_file():
                return str(Path(base, rel))
    return None


def open_ui(url: str, app: bool):
    exe = _find_app_browser() if app else None
    if exe:
        prof = hubcfg.data_dir() / "ventana"                     # perfil propio: recuerda tamaño y posición
        try:
            subprocess.Popen([exe, f"--app={url}?app=1", f"--user-data-dir={prof}", "--window-size=1400,900", "--no-first-run"],
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if sys.platform.startswith("win"):
                threading.Thread(target=_fix_taskbar_icon, daemon=True).start()
            return
        except OSError:
            pass
    webbrowser.open(url)


_ICONS = {"/favicon.ico": ("images.ico", "image/x-icon"), "/icon-192.png": ("icon-192.png", "image/png"),
          "/icon-512.png": ("icon-512.png", "image/png"), "/manifest.json": ("", "application/manifest+json")}
_MANIFEST = {"name": "DJ hub", "short_name": "DJ hub", "display": "standalone", "background_color": "#0D0D1F",
             "theme_color": "#0D0D1F", "icons": [{"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"},
                                                 {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png"}]}


def _find_window(title: str = "DJ hub"):
    """Windows: hwnd de la ventana visible con ese título exacto, o None."""
    if not sys.platform.startswith("win"):
        return None
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        found = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def cb(hwnd, _):
            if user32.IsWindowVisible(hwnd):
                n = user32.GetWindowTextLengthW(hwnd)
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                if buf.value == title:
                    found.append(hwnd)
                    return False
            return True
        user32.EnumWindows(cb, 0)
        return found[0] if found else None
    except Exception:
        return None


def _focus_window(title: str = "DJ hub") -> bool:
    """Windows: si la ventana de DJ hub ya está abierta, la trae al frente (en vez de abrir otra)."""
    hwnd = _find_window(title)
    if not hwnd:
        return False
    try:
        import ctypes
        user32 = ctypes.windll.user32
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)           # SW_RESTORE
        user32.keybd_event(0x12, 0, 0, 0)        # Alt: Windows permite pasar el foco
        user32.keybd_event(0x12, 0, 2, 0)
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


def _set_app_id(hwnd, app_id="DJhub.App"):
    """AppUserModelID de la ventana = el del acceso directo: se agrupan en la barra de tareas."""
    import ctypes
    from ctypes import wintypes
    class GUID(ctypes.Structure):
        _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]

    class KEY(ctypes.Structure):
        _fields_ = [("fmtid", GUID), ("pid", wintypes.DWORD)]

    class PV(ctypes.Structure):          # PROPVARIANT: VT_LPWSTR (31) + puntero
        _fields_ = [("vt", ctypes.c_ushort), ("r", ctypes.c_ushort * 3), ("p", ctypes.c_void_p), ("pad", ctypes.c_void_p)]
    iid = GUID(0x886D8EEB, 0x8CF2, 0x4446, (ctypes.c_ubyte * 8)(0x8D, 0x02, 0xCD, 0xBA, 0x1D, 0xBD, 0xCF, 0x99))   # IPropertyStore
    key = KEY(GUID(0x9F4C2855, 0x9F79, 0x4B39, (ctypes.c_ubyte * 8)(0xA8, 0xD0, 0xE1, 0xD4, 0x2D, 0xE1, 0xD5, 0xF3)), 5)
    ps = ctypes.c_void_p()
    shell32 = ctypes.windll.shell32
    shell32.SHGetPropertyStoreForWindow.argtypes = [wintypes.HWND, ctypes.c_void_p, ctypes.c_void_p]
    hr = shell32.SHGetPropertyStoreForWindow(hwnd, ctypes.byref(iid), ctypes.byref(ps))
    if hr != 0 or not ps:
        return f"sin almacén hr={hr}"
    buf = ctypes.create_unicode_buffer(app_id)
    pv = PV(31, (ctypes.c_ushort * 3)(), ctypes.cast(buf, ctypes.c_void_p).value, 0)
    vt = ctypes.cast(ctypes.cast(ps, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
    set_value = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(vt[6])
    set_value(ps, ctypes.byref(key), ctypes.byref(pv))
    ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vt[2])(ps)     # Release
    return 0


def _set_window_icon(hwnd, ico: str):
    """Edge/Chrome en modo app usan el favicon (pixelado en la barra de tareas): pone images.ico en grande y pequeño."""
    import ctypes
    user32 = ctypes.windll.user32
    user32.LoadImageW.restype = ctypes.c_void_p
    big = user32.LoadImageW(None, ico, 1, 256, 256, 0x10)        # IMAGE_ICON, LR_LOADFROMFILE
    small = user32.LoadImageW(None, ico, 1, user32.GetSystemMetrics(49), user32.GetSystemMetrics(50), 0x10)   # SM_CXSMICON/CYSMICON
    user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
    user32.SetClassLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
    for h, kind, gcl in ((big, 1, -14), (small, 0, -34)):
        if h:
            user32.SendMessageW(hwnd, 0x0080, kind, h)           # WM_SETICON
            user32.SetClassLongPtrW(hwnd, gcl, h)
    return (big, small)


def _fix_taskbar_icon():
    """Hilo: espera la ventana de DJ hub (hasta ~20 s) y le pone el icono bueno; lo repite porque Edge lo pisa al cargar el favicon."""
    if not sys.platform.startswith("win"):
        return
    try:
        ico = str(Path(__file__).parent / "static" / "images.ico")
        end, hwnd = time.time() + 20, None
        while not hwnd and time.time() < end:
            hwnd = _find_window()
            if not hwnd:
                time.sleep(0.5)
        notify.dlog(f"icono ventana: encontrada={bool(hwnd)} hwnd={hwnd}")
        if not hwnd:
            return
        try:
            notify.dlog(f"icono ventana: AUMID hr={_set_app_id(hwnd)}")
        except Exception as e:
            notify.dlog(f"icono ventana: AUMID error {e!r}")
        for i in range(4):
            try:
                notify.dlog(f"icono ventana: intento {i + 1} manijas={_set_window_icon(hwnd, ico)}")
            except Exception as e:
                notify.dlog(f"icono ventana: error {e!r}")
            time.sleep(3)
    except Exception as e:
        notify.dlog(f"icono ventana: {e!r}")


def _running_instance(port: int) -> bool:
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1.5) as r:
            return b"<title>DJ hub</title>" in r.read(4096)
    except Exception:
        return False


def _hide_consoles():
    """Con pythonw (acceso directo) no hay consola: que ffmpeg, yt-dlp, etc. tampoco abran ventanas negras."""
    if os.name != "nt":
        return
    orig = subprocess.Popen.__init__

    def init(self, *a, **kw):
        kw["creationflags"] = kw.get("creationflags", 0) | subprocess.CREATE_NO_WINDOW
        orig(self, *a, **kw)
    subprocess.Popen.__init__ = init


def main(argv=None):
    ap = argparse.ArgumentParser(prog="djhub")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-open", action="store_true")
    ap.add_argument("--app", action="store_true", help="abrir en ventana propia (Edge/Chrome en modo app)")
    ap.add_argument("--auto-cerrar", action="store_true", help="cerrar el servidor cuando se cierra la ventana y no hay nada procesándose")
    args = ap.parse_args(argv)
    if sys.executable.lower().endswith("pythonw.exe"):
        _hide_consoles()
    if _running_instance(args.port):                 # ya está abierto: traer su ventana al frente
        if not args.no_open and not (args.app and _focus_window()):
            open_ui(f"http://127.0.0.1:{args.port}/", args.app)
        return 0
    if hubcfg.config_path().exists():
        reload_config()
    srv = None
    for port in (args.port, 0):
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", port), H)
            break
        except OSError:
            continue
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    print(f"DJ hub en {url}   (Ctrl+C para cerrar)")
    def detect_hw():
        from djhub import hardware
        hw = hardware.detect()
        A.hardware = {**hw, "plan": hardware.plan(hw)}
    threading.Thread(target=detect_hw, daemon=True).start()

    def watch_vpn():
        from djhub.core import vpn
        while True:
            try:
                A.vpn = vpn.status(om.C.get("raw") if om.C else {}, max_age=0)
            except Exception:
                A.vpn = None
            time.sleep(10)
    threading.Thread(target=watch_vpn, daemon=True).start()
    if not os.environ.get("DJHUB_YTDLP"):
        threading.Thread(target=ytdlp_update.watch, daemon=True).start()
    if sys.platform.startswith("win"):
        threading.Thread(target=notify.setup, args=(Path(__file__).resolve().parent.parent.parent, Path(__file__).parent / "static" / "images.ico"), daemon=True).start()
    if not os.environ.get("DJHUB_NOUPDATE"):
        threading.Thread(target=app_update.watch, daemon=True).start()
    d = doctor()
    if not d["ok"]:
        print(f"! Faltan herramientas: {', '.join(d['missing'])}. {d['help']}")
    if not args.no_open:
        open_ui(url, args.app)
    if args.auto_cerrar:
        def idle_exit():
            A.last_seen = time.time()
            while True:
                time.sleep(15)
                idle = time.time() - (getattr(A, "last_seen", 0) or 0)
                if idle > 90 and not A.busy:
                    os._exit(0)
        threading.Thread(target=idle_exit, daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
