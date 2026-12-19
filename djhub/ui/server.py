#!/usr/bin/env python3
"""
Interfaz de DJ hub en el navegador. Sin dependencias extra.

    python -m djhub                   # abre http://127.0.0.1:8765 en el navegador
    python -m djhub --app             # ventana propia sin marco (pywebview)
    python -m djhub --solo-servidor   # desarrollo: solo el servidor, imprime la URL
    python -m djhub --no-open         # sin abrir nada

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
from djhub.core import app_update, huh, notify, ytdlp_update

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


def falta_componente(*ids: str):
    """Si falta alguno de los componentes `ids` -> respuesta para el cliente {ok: False, falta, error}; si no, None."""
    from djhub.core import componentes
    f = componentes.faltante(*ids)
    return {"ok": False, "falta": f, "error": str(componentes.ComponenteFaltante(f))} if f else None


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
    if any((steps or {}).get(k) for k in ("analisis", "cues")):    # lo pidió: avisa en vez de descargar sin analizar
        if (f := falta_componente("analisis")):
            return f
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
        if item.get("kind", "descarga") in ("descarga", "reintento", "biblioteca", "nuevas"):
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


# Trabajos que son de canciones de una playlist y que inicia la app (no el usuario pegando links).
SONG_KINDS = ("reintento", "reintentar", "equivalentes", "faltantes")


def playlist_state(items=None):
    """Lista de playlists de Descarga: solo las que el usuario pegó (kind "descarga"). Lo que inicia la app
    (reintentos, YouTube, VPN, Equivalentes, Faltantes) no agrega filas: sus canciones se ven en la playlist a la
    que pertenecen, que aparece «procesando» mientras corre el trabajo. Sin playlist original (p. ej. tras
    reiniciar) se crea una entrada por nombre de playlist. Los trabajos siguen intactos en `A.queue`."""
    items = queue_state() if items is None else items
    out = [{**i, "jobs": [i["id"]]} for i in items if i["kind"] == "descarga"]

    def stub(name, it):
        return {"id": it["id"], "label": name, "status": it["status"], "dest": "", "n_urls": 0, "kind": "descarga",
                "position": it["position"], "started": it["started"], "finished": it["finished"],
                "virtual": True, "jobs": [],
                "run": {"source": "", "phase": it["run"]["phase"], "tracks": [], "counts": {}, "notes": [],
                        "started": it["started"], "finished": it["finished"], "error": ""}}

    for it in items:
        if it["kind"] not in SONG_KINDS or not it["run"] or not it["run"]["tracks"]:
            continue
        groups = {}
        for t in it["run"]["tracks"]:
            groups.setdefault(t.get("playlist") or it["label"], []).append(t)
        for name, tracks in groups.items():
            host = next((o for o in reversed(out) if o["label"] == name
                         or any(t.get("playlist") == name for t in (o["run"] or {}).get("tracks", []))), None)
            if host is None:
                host = stub(name, it)
                out.append(host)
            if it["id"] not in host["jobs"]:
                host["jobs"].append(it["id"])
            run = host["run"] = dict(host["run"] or stub(name, it)["run"])
            merged = list(run["tracks"])
            for t in tracks:
                pos = next((n for n, x in enumerate(merged) if x["key"] == t["key"]), None)
                if pos is None:
                    merged.append(t)
                else:
                    merged[pos] = t
            counts = {}
            for t in merged:
                counts[t["status"]] = counts.get(t["status"], 0) + 1
            run.update(tracks=merged, counts=counts)
            if it["status"] == "procesando":
                host["status"] = "procesando"
                run.update(phase=it["run"]["phase"], finished=None)
    return out


def jobs_summary():
    cur = next((q for q in A.queue if q["status"] == "procesando"), None)
    return {"running": cur["label"] if cur else None, "running_kind": cur.get("kind", "descarga") if cur else None,
            "waiting": sum(1 for q in A.queue if q["status"] == "en cola")}


def find_track(key: str, item_id=None):
    ids = None
    if item_id is not None:            # la playlist que se ve puede incluir canciones de otros trabajos
        ids = {item_id} | {j for p in playlist_state() if p["id"] == item_id for j in p["jobs"]}
    for q in reversed(A.queue):
        if q["run"] and (ids is None or q["id"] in ids) and key in q["run"].tracks:
            return q, q["run"].tracks[key]
    if A.run and key in A.run.tracks:
        return None, A.run.tracks[key]
    return None, None


def retry(body: dict):
    """Reintenta canciones que fallaron al descargar: se agregan a la cola como una playlist más."""
    groups = {}
    keys = body.get("keys")
    ids = {body["item"]} if body.get("item") else None
    if ids:                            # la playlist que se ve puede incluir canciones de otros trabajos
        ids |= {j for p in playlist_state() if p["id"] == body["item"] for j in p["jobs"]}
    for q in A.queue:
        R = q["run"]
        if not R or (ids and q["id"] not in ids):
            continue
        for k, t in list(R.tracks.items()):
            if t.get("retry") and t.get("url") and (not keys or k in keys) and t["status"] in (pipeline.ERROR, pipeline.SKIPPED):
                g = groups.setdefault(t.get("playlist") or q["label"], {"urls": [], "dest": q["dest"], "steps": q["steps"]})
                if t["url"] not in g["urls"]:
                    g["urls"].append(t["url"])
                    R.set(k, step="En cola", retry=False)
    if not groups:
        return {"ok": False, "error": "No hay canciones fallidas para reintentar"}
    for pl, g in groups.items():
        enqueue(g["urls"], f"Reintento: {pl}", g["steps"], g["dest"], pname=pl, kind="reintento")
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
    if "analisis" in steps or "cues" in steps:
        if (f := falta_componente("analisis")):
            return f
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


def equivalentes_action(action: str, body: dict):
    """Sí/No de la pestaña Equivalentes. Bajar un pendiente va por la cola, con progreso."""
    from djhub.core import equivalentes as eq
    if action in ("confirmar", "rechazar"):
        key = str(body.get("key") or "")
        if not key:
            return {"ok": False, "error": "Falta la canción"}
        if action == "rechazar":
            return _ok(eq.rechazar_pendiente(key))
        y = yt_id(body.get("yt_id") or "") if body.get("yt_id") else None
        label = "Equivalentes: descargar de YouTube"
        return enqueue_job("equivalentes", label, lambda R: eq.confirmar_pendiente(R, key, y), key=key)
    if action in ("confirmar_bajada", "rechazar_bajada"):
        path = str(body.get("path") or "")
        if not path:
            return {"ok": False, "error": "Falta la canción"}
        if action == "confirmar_bajada":
            return _ok(eq.confirmar_bajada(path))
        if A.busy:
            return {"ok": False, "error": "Espera a que termine el proceso en curso"}
        res = _ok(eq.rechazar_bajada(path))
        om.collection_index()
        return res
    return {"ok": False, "error": "Acción desconocida"}


def _ok(done: bool):
    return {"ok": True} if done else {"ok": False, "error": "Ya no está pendiente"}


def clear_queue(body: dict):
    if A.busy:
        return {"ok": False, "error": "Espera a que termine el proceso en curso"}
    keys = body.get("keys")
    n = pipeline.clear_queue(A.run, keys if keys else None)
    if not keys:                      # limpiar todo: también las listas de la pantalla y la revisión
        rev = om.load_review()          # los equivalentes de YouTube por confirmar se quedan: viven en su pestaña
        n += len([i for i in rev if i.get("type") != "yt"])
        om.save_review([i for i in rev if i.get("type") == "yt"])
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


def _vdj_movidas(res: dict, movidas: dict):
    """Lo que la Biblioteca movió cambia de ruta en VirtualDJ (no pierde cues ni historial). Con VirtualDJ abierto
    queda pendiente y la respuesta lleva un aviso corto."""
    pares = [(a, b) for a, b in movidas.items() if a and b and os.path.normcase(a) != os.path.normcase(b)]
    if not pares:
        return
    from djhub.analyzer import vdj
    try:
        est = vdj.registrar_movidas(pares, om.C["root"], (om.C.get("raw") or {}).get("analyzer", {}).get("virtualdj_db", ""))
    except Exception as e:                                             # noqa: BLE001 (la música ya está movida)
        notify.dlog(f"vdj: no pude actualizar rutas {e!r}")
        return
    if est == "pendiente":
        res["aviso"] = "VirtualDJ está abierto: el cambio se guarda cuando lo cierres"


def _vdj_vigilar():
    """Si quedaron rutas pendientes (se movió con VirtualDJ abierto), las escribe en cuanto VirtualDJ se cierra."""
    from djhub.analyzer import vdj
    while True:
        time.sleep(60)
        try:
            if om.C and vdj.pendientes() and not vdj.virtualdj_running():
                vdj.registrar_movidas([], om.C["root"], (om.C.get("raw") or {}).get("analyzer", {}).get("virtualdj_db", ""))
        except Exception as e:                                         # noqa: BLE001 (se reintenta en la próxima vuelta)
            notify.dlog(f"vdj: rutas pendientes {e!r}")


# ------------------------------------------------------------------ sharing
def sharing_estado_ligero():
    """`sharing` de get_state: sin red (solo lo que el motor ya tiene en memoria)."""
    from djhub.sharing import sync
    s = sync.instancia()
    e = s.estado()
    cont = (e.get("resumen") or {}).get("contadores") or {}
    return {"configurado": e["configurado"], "biblioteca": e["biblioteca"], "rol": e["rol"],
            "puede_subir": bool(e["configurado"] and s.puede_subir()), "puede_invitar": e["puede_invitar"],
            "es_creador": e["es_creador"], "error": e["error"], "error_codigo": e["error_codigo"], "correo": e["correo"], "subida": e["subida"], "bajada": e["bajada"],
            "sincronia": e["sincronia"],
            "contadores": cont or None, "para_bajar_n": cont.get("para_bajar", 0), "sugerencias": e["sugerencias"],
            "backend": e["backend"] or s.ajustes().get("backend")}


def sharing_error(e: Exception) -> dict:
    """Excepción del motor -> {ok:false, error, codigo?, url?} con texto corto para el usuario."""
    from djhub.sharing import cloudflare, drive, invites, storage, sync
    notify.dlog(f"sharing: {type(e).__name__}: {e!r} causa={e.__cause__!r}"[:600])
    if isinstance(e, cloudflare.R2NoActivado):
        return {"ok": False, "error": str(e), "codigo": "r2_no_activado", "url": e.url}
    if isinstance(e, cloudflare.CloudflareError):
        if e.codigo == "red" or (e.status is None and "conexi" in str(e).lower()):
            return {"ok": False, "error": "Sin internet: revisa tu conexión e inténtalo de nuevo", "codigo": "sin_internet"}
        if e.status in (400, 401, 403) or e.codigo in (6003, 9109, 10000):
            return {"ok": False, "codigo": "token_invalido",
                    "error": "Ese token no sirve: revisa que lo copiaste completo y que tiene los permisos del asistente"}
        return {"ok": False, "error": f"Cloudflare dice: {e}"}
    if isinstance(e, drive.SesionCaducada):
        return {"ok": False, "codigo": "drive_sesion_caducada", "error": str(e)}
    if isinstance(e, sync.DriveNoConfigurado):
        return {"ok": False, "codigo": "drive_sin_configurar", "error": str(e)}
    if isinstance(e, storage.AccesoDenegado):
        return {"ok": False, "codigo": "revocado", "error": "Tu acceso a la biblioteca fue revocado o no alcanza para esto"}
    if isinstance(e, invites.NombreEnUso):
        return {"ok": False, "codigo": "nombre_en_uso", "error": str(e)}
    if isinstance(e, invites.CodigoInvalido):
        return {"ok": False, "codigo": "codigo_invalido", "error": str(e)}
    if isinstance(e, (OSError, ConnectionError, TimeoutError)) or (
            isinstance(e, storage.StorageError) and str(e).startswith(("Error de red", "Sin conexión"))):
        return {"ok": False, "codigo": "sin_internet", "error": "Sin internet: revisa tu conexión e inténtalo de nuevo"}
    if isinstance(e, storage.StorageError):                            # los de Drive ya vienen cortos y en español
        return {"ok": False, "error": str(e)}
    if isinstance(e, KeyError):
        return {"ok": False, "error": str(e.args[0]) if e.args else "No encontrado"}
    if isinstance(e, (PermissionError, ValueError, RuntimeError)):
        return {"ok": False, "error": str(e)}
    return {"ok": False, "error": f"No pude completar la acción ({type(e).__name__}): {e}"}


def _sharing_hashes(body) -> list:
    h = body.get("hashes")
    if not isinstance(h, list) or not h or not all(isinstance(x, str) and x for x in h):
        raise ValueError("No elegiste canciones")
    return h


def _sharing_bajar_job(s, hashes: list, destino: str | None = None):
    meta = s.catalogo_nube(refrescar=False)
    R = pipeline.Run("Bajar de Sharing")
    R.phase = "Bajando de Sharing"
    for h in hashes:
        m = meta.get(h) or {}
        R.add(h, m.get("artista", ""), m.get("titulo", "") or h[:8])
        R.set(h, step="En cola para bajar")

    def job():
        parar = threading.Event()

        def vigilar():                                   # el motor no avisa canción a canción: se lee su avance
            while not parar.wait(0.5):
                b = s._bajada
                if b:
                    R.phase = f"Bajando {min(b['hechas'] + 1, b['total'])} de {b['total']}" + (f": {b['actual']}" if b["actual"] else "")
        threading.Thread(target=vigilar, daemon=True).start()
        try:
            res = s.bajar(hashes, log=om.say, destino=destino)
        finally:
            parar.set()
        malas = {e.get("hash"): e["error"] for e in res["errores"] if e.get("hash")}
        for h in hashes:
            if h in malas:
                R.set(h, pipeline.ERROR, "No se pudo bajar", detail=str(malas[h])[:160])
            else:
                R.set(h, pipeline.DONE, "Lista")
        partes = [f"{n} {t}" for n, t in ((res["bajadas"], "bajadas"), (res["saltadas"], "ya las tenías"), (len(res["errores"]), "con error")) if n]
        if partes:
            R.note(" · ".join(partes))
        for e in res["errores"]:
            if not e.get("hash"):
                R.note(e["error"])
        if res["bajadas"]:
            om.collection_index()
        if res["errores"] and not res["bajadas"] and not res["saltadas"]:
            R.error = "No se pudo bajar ninguna canción"
        R.phase, R.finished = "Terminado", time.time()

    return enqueue_job("sharing", f"Bajar {len(hashes)} canciones de Sharing", lambda _R: job(),
                       key=tuple(sorted(hashes)), run=R)


def _sharing_sincronizar_job(s, miembro: str):
    """«Sincronizar con…»: mueve y baja en la cola, con el avance en la fase del trabajo."""
    plan = s.plan_sincronizar(miembro)
    if not plan["mover"] and not plan["bajar"]:
        return {"ok": False, "error": "No hay nada que sincronizar"}
    if plan["mover"]:
        from djhub.analyzer import vdj
        if vdj.database_for(s._root(), (s.raw.get("analyzer") or {}).get("virtualdj_db", "")) and vdj.virtualdj_running():
            return {"ok": False, "error": "Cierra VirtualDJ antes de sincronizar"}
    R = pipeline.Run(f"Sincronizar con {plan['miembro']}")
    R.phase = "Sincronizando"

    def job():
        parar = threading.Event()

        def vigilar():
            while not parar.wait(0.5):
                m, b = s._sincronia, s._bajada
                if m:
                    R.phase = f"Moviendo {min(m['hechas'] + 1, m['total'])} de {m['total']}" + (f": {m['actual']}" if m["actual"] else "")
                elif b:
                    R.phase = f"Bajando {min(b['hechas'] + 1, b['total'])} de {b['total']}" + (f": {b['actual']}" if b["actual"] else "")
        threading.Thread(target=vigilar, daemon=True).start()
        try:
            res = s.sincronizar(plan["miembro"], log=om.say, plan=plan)
        finally:
            parar.set()
        partes = [f"{n} {t}" for n, t in ((res["movidas"], "movidas"), (res["bajadas"], "bajadas"), (res["saltadas"], "ya las tenías"), (len(res["errores"]), "con error")) if n]
        if partes:
            R.note(" · ".join(partes))
        for e in res["errores"][:10]:
            R.note(e["error"])
        if res["movidas"] or res["bajadas"]:
            om.collection_index()
        if res["errores"] and not res["movidas"] and not res["bajadas"]:
            R.error = "No se pudo sincronizar"
        R.phase, R.finished = "Terminado", time.time()

    return enqueue_job("sharing", f"Sincronizar con {plan['miembro']}", lambda _R: job(),
                       key=("sincronizar", plan["miembro"]), run=R)


def _sharing_ya_configurado(s):
    if s.configurado:
        raise ValueError("Ya estás en una biblioteca compartida")


def sharing_salir(s):
    """Desconecta este PC de la biblioteca: detiene el vigilante y la subida y borra la conexión y el estado local.
    No toca la nube ni la música."""
    from djhub import config as _hc
    from djhub.sharing import sync
    s.detener_vigilante()
    if s.configurado:
        s.pausar()
    fin = time.time() + 15
    while s._activa and time.time() < fin:               # la canción en curso termina de subir
        time.sleep(0.05)
    sync.conn_path().unlink(missing_ok=True)
    for f in _hc.data_dir().glob("sharing_*.json"):
        f.unlink(missing_ok=True)
    sync.reiniciar_instancia()
    return {"ok": True, "estado": sync.instancia().estado()}


def _sharing_arrancar(s):
    """Tras crear la biblioteca o unirse: relee la conexión y arranca el vigilante."""
    s.recargar()
    s.iniciar_vigilante()
    return {"ok": True, "estado": s.estado()}


_DRIVE_LOGIN = None
_DRIVE_LOGIN_LOCK = threading.Lock()


def _abrir_navegador(url: str):
    webbrowser.open(url)


def _drive_login(s, crear: bool = True):
    """La sesión de login con Google de este proceso (una sola). Sin `client_id` en la config -> DriveNoConfigurado."""
    from djhub.sharing import drive_login, sync
    global _DRIVE_LOGIN
    with _DRIVE_LOGIN_LOCK:
        if not crear and _DRIVE_LOGIN is None:
            return None
        cid, secreto = sync.drive_config(s.raw)
        if _DRIVE_LOGIN is None or _DRIVE_LOGIN._id != cid or _DRIVE_LOGIN._secret != secreto:
            _DRIVE_LOGIN = drive_login.SesionLogin(cid, secreto)
        return _DRIVE_LOGIN


def _drive_texto(body: dict, clave: str, maximo: int, falta: str) -> str:
    v = body.get(clave)
    if not isinstance(v, str) or not v.strip():
        raise ValueError(falta)
    v = v.strip()
    if len(v) > maximo or any(ord(c) < 32 for c in v):
        raise ValueError(falta)
    return v


def _sharing_drive_api(method: str, accion: str, s, body: dict) -> dict:
    """/api/sharing/drive/<accion>: login con Google, crear la biblioteca, unirse, reconectar, invitar y revocar."""
    from djhub.sharing import invites, sync
    if method == "GET":
        if accion != "estado":
            return {"ok": False, "error": "No existe esa acción"}
        try:
            sync.drive_config(s.raw)
            configurado = True
        except sync.DriveNoConfigurado:
            configurado = False
        login = _drive_login(s, crear=False) if configurado else None
        return {"ok": True, "configurado": configurado, **(login.estado() if login else {"estado": "inactivo", "correo": None})}
    if accion == "iniciar":
        url = _drive_login(s).iniciar()
        if body.get("abrir", True) is not False:
            try:
                _abrir_navegador(url)
            except Exception:                                          # noqa: BLE001 (la interfaz muestra el enlace)
                pass
        return {"ok": True, "url": url, "estado": "esperando"}
    if accion == "cancelar":
        login = _drive_login(s, crear=False)
        if login:
            login.cancelar()
        return {"ok": True}
    if accion in ("crear", "unirse", "reconectar"):
        login = _drive_login(s)
        if accion == "reconectar":
            if not (s.configurado and (s.conn or {}).get("backend") == "drive"):
                raise ValueError("Esta biblioteca no está en Google Drive")
        else:
            _sharing_ya_configurado(s)
        if accion == "crear":
            nb = _drive_texto(body, "nombre_bib", 100, "Escribe el nombre de la biblioteca")
            yo = _drive_texto(body, "mi_nombre", 60, "Escribe tu nombre")
            rt, correo = login.tomar()
            sync.crear_biblioteca_drive(nb, yo, rt, correo, raw=s.raw)
        elif accion == "unirse":
            codigo = body.get("codigo")
            if not isinstance(codigo, str) or not codigo.strip():
                raise ValueError("Pega el código de invitación")
            yo = body.get("mi_nombre")
            yo = yo.strip()[:60] if isinstance(yo, str) and yo.strip() else None
            rt, correo = login.tomar()
            invites.unirse_drive(codigo, yo, rt, correo, raw=s.raw)
        else:
            rt, correo = login.tomar()
            sync.reconectar_drive(rt, correo, raw=s.raw)
        login.olvidar()
        return _sharing_arrancar(s)
    s._exigir()
    if (s.conn or {}).get("backend") != "drive":
        raise ValueError("Esta biblioteca no está en Google Drive")
    if accion == "invitar":
        correo = body.get("correo")
        nombre = body.get("nombre")
        if not isinstance(correo, str) and not body.get("es_para_mi"):
            raise ValueError("Escribe el correo de Google de la persona")
        codigo = s.invitar(str(body.get("rol") or ""), bool(body.get("es_para_mi")),
                           nombre.strip() if isinstance(nombre, str) and nombre.strip() else None,
                           correo=correo if isinstance(correo, str) else None)
        return {"ok": True, "codigo": codigo}
    if accion == "revocar":
        s.revocar(str(body.get("id") or ""))
        return {"ok": True}
    return {"ok": False, "error": "No existe esa acción"}


def sharing_api(method: str, path: str, q: dict, body: dict) -> dict:
    """Endpoints /api/sharing/*. `q`: query string ya separada (listas de parse_qs); `body`: JSON del POST."""
    from djhub.sharing import cloudflare, invites, sync
    s = sync.instancia()
    name = path[len("/api/sharing"):].strip("/")
    try:
        if name.startswith("drive/"):
            return _sharing_drive_api(method, name[len("drive/"):], s, body)
        if method == "GET":
            if name == "":
                res = None
                if s.configurado:
                    try:
                        res = s.comparar(refrescar=False)
                    except Exception:                                  # noqa: BLE001 (sin copia de la nube todavía)
                        res = None
                return {"ok": True, **s.estado(), "comparar": res}
            if name == "token_url":
                return {"ok": True, "url": cloudflare.token_url(), "permisos": list(cloudflare.PERMISOS_LEGIBLES)}
            if name == "resumen_subida":
                ex = q.get("excluir", [None])[0]
                excluir = None if ex is None else [x.strip() for x in ex.split(",") if x.strip()]
                solo = q.get("faltan", ["0"])[0] in ("1", "true")
                fresca = q.get("refrescar", ["0"])[0] in ("1", "true")
                return {"ok": True, **s.resumen_subida(excluir, solo_faltan=solo, refrescar=solo and fresca)}
            if name == "carpetas":
                root, inbox = om.C["root"], om.C["inbox"].resolve()
                return {"ok": True, "carpetas": sorted(
                    x.name for x in root.iterdir()
                    if x.is_dir() and not x.name.startswith((".", "_")) and x.resolve() != inbox)}
            if name == "miembros":
                return {"ok": True, "miembros": s.miembros(refrescar=True) if s.configurado else []}
            if name == "organizaciones":
                return {"ok": True, "organizaciones": s.organizaciones() if s.configurado else []}
            if name == "sincronizar_plan":
                s._exigir()
                miembro = str(q.get("miembro", [""])[0]).strip()
                if not miembro:
                    raise ValueError("Elige con quién sincronizar")
                return {"ok": True, **s.resumen_plan(s.plan_sincronizar(miembro))}
            if name == "sugerencias":
                if not s.configurado:
                    return {"ok": True, "sugerencias": []}
                return {"ok": True, "sugerencias": s.sugerencias(ruta=q.get("ruta", [None])[0] or None)}
            if name == "vdj":
                return {"ok": True, "local": s.vdj_local(),
                        "compartidas": s.vdj_disponibles() if s.configurado else [],
                        "puede_subir": bool(s.configurado and s.puede_subir())}
            return {"ok": False, "error": "No existe esa acción"}

        # ---- POST
        if name == "comparar":
            s._exigir()
            return {"ok": True, **s.comparar(refrescar=True)}
        if name == "verificar_token":
            token = str(body.get("token") or "").strip()
            if not token:
                raise ValueError("Pega el token de Cloudflare")
            cf = cloudflare.Cloudflare(token)
            cf.verify()
            return {"ok": True, "cuentas": cf.accounts()}
        if name == "salir":
            return sharing_salir(s)
        if name == "crear":
            _sharing_ya_configurado(s)
            token, nb, yo = (str(body.get(k) or "").strip() for k in ("token", "nombre_bib", "mi_nombre"))
            if not token or not nb or not yo:
                raise ValueError("Faltan el token, el nombre de la biblioteca o tu nombre")
            sync.crear_biblioteca(token, nb, yo, cuenta=str(body.get("cuenta") or "") or None, log=om.say)
            return _sharing_arrancar(s)
        if name == "crear_local":
            if s.ajustes().get("backend") != "local":
                return {"ok": False, "error": "No existe esa acción"}
            _sharing_ya_configurado(s)
            carpeta, nb, yo = (str(body.get(k) or "").strip() for k in ("carpeta", "nombre_bib", "mi_nombre"))
            if not carpeta or not nb or not yo:
                raise ValueError("Faltan la carpeta, el nombre de la biblioteca o tu nombre")
            sync.crear_biblioteca_local(carpeta, nb, yo)
            return _sharing_arrancar(s)
        if name == "decodificar":
            d = invites.decodificar_codigo(str(body.get("codigo") or ""))
            return {"ok": True, "nombre_biblioteca": d["nombre_biblioteca"], "rol": d["rol"],
                    "es_para_mi": bool(d.get("es_para_mi")), "nombre": d.get("nombre") or "",
                    "backend": d.get("backend") or "r2"}
        if name == "unirse":
            _sharing_ya_configurado(s)
            invites.unirse(str(body.get("codigo") or ""), str(body.get("mi_nombre") or "").strip() or None)
            return _sharing_arrancar(s)

        s._exigir()                                      # desde aquí hace falta una biblioteca
        if name == "primera_subida":
            if not s.puede_subir():
                raise PermissionError("Tu rol solo permite escuchar: no puedes subir canciones")
            excluir = [str(x) for x in (body.get("excluir") or [])]
            if body.get("modo") == "todo":
                n = s.encolar_biblioteca(excluir)          # también guarda `excluir` en los ajustes
            elif body.get("modo") == "nuevo":              # solo lo que se procese de aquí en adelante
                s.set_ajuste("excluir", excluir)
                n = 0
            else:
                raise ValueError("Elige si subir todo o solo lo nuevo")
            _sharing_ajuste_en_memoria("excluir", excluir)
            return {"ok": True, "encoladas": n, "estado": s.estado()}
        if name == "carpetas_subida":
            excluir = body.get("excluir")
            if not isinstance(excluir, list) or not all(isinstance(x, str) for x in excluir):
                raise ValueError("Valor no válido")
            n = s.cambiar_carpetas(excluir)
            _sharing_ajuste_en_memoria("excluir", excluir)
            return {"ok": True, "encoladas": n, "estado": s.estado()}
        if name == "subida":
            accion = body.get("accion")
            if accion == "pausar":
                s.pausar()
            elif accion == "reanudar":
                s.reanudar()
            elif accion == "reintentar":
                s.reintentar_errores()
            else:
                raise ValueError("Acción de subida desconocida")
            return {"ok": True, "estado": s.estado()}
        if name == "subir":
            rutas = body.get("rutas")
            if not isinstance(rutas, list) or not rutas:
                raise ValueError("No elegiste canciones")
            if not s.puede_subir():
                raise PermissionError("Tu rol solo permite escuchar: no puedes subir canciones")
            return {"ok": True, "encoladas": s.encolar_subida([str(r) for r in rutas]), "estado": s.estado()}
        if name == "bajar":
            destino = body.get("destino")
            if destino is not None and not isinstance(destino, str):
                raise ValueError("Destino no válido")
            return _sharing_bajar_job(s, _sharing_hashes(body), destino or None)
        if name == "sincronizar":
            miembro = body.get("miembro")
            if not isinstance(miembro, str) or not miembro.strip():
                raise ValueError("Elige con quién sincronizar")
            return _sharing_sincronizar_job(s, miembro.strip())
        if name == "descartar":
            return {"ok": True, "descartadas": s.descartar(_sharing_hashes(body))}
        if name == "ajuste":
            clave, valor = body.get("clave"), body.get("valor")
            if clave in ("auto_compartir", "auto_bajar", "ver_sugerencias"):
                if not isinstance(valor, bool):
                    raise ValueError("Valor no válido")
            elif clave == "excluir":
                if not isinstance(valor, list) or not all(isinstance(x, str) for x in valor):
                    raise ValueError("Valor no válido")
            else:
                raise ValueError("Ese ajuste no existe")
            s.set_ajuste(clave, valor)
            _sharing_ajuste_en_memoria(clave, valor)
            return {"ok": True, "estado": s.estado()}
        if name == "invitar":
            codigo = s.invitar(str(body.get("rol") or ""), bool(body.get("es_para_mi")),
                               str(body.get("nombre") or "").strip() or None,
                               correo=body.get("correo") if isinstance(body.get("correo"), str) else None)
            return {"ok": True, "codigo": codigo}
        if name == "rol":
            return {"ok": True, **s.cambiar_rol(str(body.get("id") or ""), str(body.get("rol") or ""))}
        if name == "revocar":
            s.revocar(str(body.get("id") or ""))
            return {"ok": True}
        if name == "usar_la_suya":
            campos = body.get("campos")
            aplicados = s.usar_la_suya(str(body.get("hash") or ""), str(body.get("autor") or ""),
                                       campos if isinstance(campos, list) else None)
            return {"ok": True, "campos": aplicados}
        if name == "vdj/publicar":
            items = body.get("items")
            if items is not None and (not isinstance(items, list) or not all(isinstance(x, str) for x in items)):
                raise ValueError("Elige qué elementos compartir")
            zp = body.get("zip_path")
            if zp is not None and not isinstance(zp, str):
                raise ValueError("Ruta de zip no válida")
            return {"ok": True, **s.publicar_vdj(items=items, zip_path=(zp or "").strip() or None)}
        if name == "vdj/aplicar":
            miembro = body.get("miembro")
            if not isinstance(miembro, str) or not miembro.strip():
                raise ValueError("Elige de quién aplicar la configuración")
            items = body.get("items")
            if items is not None and (not isinstance(items, list) or not all(isinstance(x, str) for x in items)):
                raise ValueError("Elige qué elementos aplicar")
            return {"ok": True, **s.aplicar_vdj(miembro.strip(), items=items)}
        return {"ok": False, "error": "No existe esa acción"}
    except Exception as e:                                             # noqa: BLE001
        return sharing_error(e)


def _sharing_ajuste_en_memoria(clave, valor):
    """`set_ajuste` escribe en config.json: se refleja en la copia en memoria para que guardar los Ajustes
    desde la interfaz no pise el cambio con una copia vieja."""
    if om.C and isinstance(om.C.get("raw"), dict):
        om.C["raw"].setdefault("sharing", {})[clave] = valor


def sharing_subir_ediciones():
    """Tras editar una canción a mano: sube las ediciones en un hilo, sin bloquear la respuesta."""
    try:
        from djhub.sharing import sync
        s = sync.instancia()
        if s.configurado and s.puede_subir():
            threading.Thread(target=lambda: _ignorar(s.subir_ediciones), daemon=True, name="djhub-sharing-ediciones").start()
    except Exception:                                                  # noqa: BLE001
        pass


def _ignorar(fn):
    try:
        fn()
    except Exception:                                                  # noqa: BLE001 (se reintenta en la próxima revisión)
        pass


# ------------------------------------------------------------------- estado
def get_state(since=0):
    first = not hubcfg.config_path().exists()
    st = {"first_run": first, "config_ok": A.config_ok, "config_msg": A.config_msg, "doctor": doctor(),
          "busy": A.busy, "run": A.run.snapshot() if A.run else None, "hardware": A.hardware, "vpn": A.vpn,
          "queue": queue_state(), "playlists": playlist_state(), "queue_busy": A.queue_busy, "jobs": jobs_summary(),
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
        from djhub.core import equivalentes
        pend = equivalentes.pendientes_equivalentes()
        st["equiv_count"] = len(pend["por_confirmar"]) + len(pend["bajadas"])
        st["yt_retry_count"] = len(equivalentes.reintentos())
        st["vpn_wait_count"] = len(equivalentes.esperan_vpn())
        try:
            st["sharing"] = sharing_estado_ligero()
        except Exception:  # noqa: BLE001 (Sharing nunca debe tumbar el estado)
            st["sharing"] = None
        st.update(config=om.C["raw"], last_count=len(A.last_paths), review=review,
                  inbox_count=len(om.audio_files(om.C["inbox"])), counts=om.count_collection() if not A.busy else {},
                  music_root=str(om.C["root"]), folder_options=om.folder_options(),
                  all_folders=sorted(x.name for x in om.C["root"].iterdir() if x.is_dir() and not x.name.startswith((".", "_"))
                                     and x.resolve() != om.C["inbox"].resolve()),
                  excluded=om.C["cfg"].get("exclude", []), dj=dj_state(om.C["raw"], om.C["root"]))
    return st


def save_config(raw):
    """Guarda la config. Acepta un cambio parcial (p. ej. solo `export`): se junta con la guardada."""
    if not isinstance(raw, dict):
        return {"ok": False, "error": "Config inválida"}
    base = hubcfg.load_raw(None) or hubcfg.example()
    merged = {**base, **raw}
    if not merged.get("music_root"):
        return {"ok": False, "error": "Falta la carpeta de música"}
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
    from djhub.core import listas
    listas.renombrar_prefijo(a, b)               # las rutas a mano de las listas siguen a la carpeta
    reload_config()
    om.collection_index()
    return res


def _listas_filas() -> list[dict]:
    """Filas {path, folder, subgenero, name} de toda la biblioteca, con el mismo subgénero que usa la exportación."""
    from djhub import exporters
    from djhub.core import listas
    root = om.C["root"]
    cache = {os.path.normcase(k): v for k, v in exporters.load_cache().items()}
    tracks = []
    for folder in om.music_folders():
        for p in om.audio_files(root / folder, recursive=True):
            v = cache.get(os.path.normcase(str(p))) or {}
            tracks.append((p, v if (v.get("cues") or v.get("bpm") or v.get("subgenero_manual")) else {}))
    return listas.filas_desde_tracks(root, tracks)


def _listas_item(x: dict, filas: list[dict]) -> dict:
    from djhub.core import listas
    rutas = listas.canciones(x, filas)
    existen = {os.path.normcase(os.path.normpath(f["path"])) for f in filas}
    faltan = [p for p in (x.get("agregadas") or []) + (x.get("sacadas") or [])
              if os.path.normcase(os.path.normpath(p)) not in existen]
    return {"id": x["id"], "nombre": x["nombre"], "carpetas": x["carpetas"], "subgeneros": x["subgeneros"],
            "agregadas": x["agregadas"], "sacadas": x["sacadas"], "total": len(rutas), "rutas": rutas,
            "no_encontradas": faltan}


def listas_estado() -> dict:
    from djhub.core import listas
    filas = _listas_filas()
    carpetas: dict[str, int] = {}
    for f in filas:
        if f["folder"]:
            carpetas[f["folder"]] = carpetas.get(f["folder"], 0) + 1
    subs = listas.conteos_subgeneros(filas)
    return {"listas": [_listas_item(x, filas) for x in listas.cargar()],
            "carpetas": [{"nombre": n, "n": carpetas.get(n, 0)} for n in om.music_folders()],
            "subgeneros": [{"nombre": n, "n": c} for n, c in sorted(subs.items(), key=lambda t: t[0].casefold())]}


def listas_api(p: str, body: dict) -> dict:
    """POST /api/listas/<accion>. Nunca toca la música: solo `_config/listas.json`."""
    from djhub.core import listas
    try:
        filas = _listas_filas()
        if p == "guardar":
            x = listas.guardar_lista(body)
            return {"ok": True, "lista": _listas_item(x, filas)}
        if p == "borrar":
            if not listas.borrar(str(body.get("id") or "")):
                return {"ok": False, "error": "La lista ya no existe"}
            return {"ok": True}
        if p in ("agregar", "sacar"):
            rutas = [str(r) for r in body.get("rutas") or []]
            id = str(body.get("id") or "")
            x = listas.agregar(id, rutas) if p == "agregar" else listas.sacar(id, rutas, filas)
            return {"ok": True, "n": len(rutas), "lista": _listas_item(listas._norm(x), filas)}
        if p == "vista":
            tmp = {k: [str(v) for v in body.get(k) or []] for k in ("carpetas", "subgeneros", "agregadas", "sacadas")}
            return {"ok": True, "n": len(listas.canciones(tmp, filas))}
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": False, "error": "Acción desconocida"}


def share_job(kind: str, body: dict):
    """Exportar (rekordbox / paquete para compartir) o importar un paquete, en segundo plano."""
    from djhub import exporters
    names = {"rekordbox": "Exportar a rekordbox", "paquete": "Paquete para compartir", "importar": "Importar paquete"}
    lista_paths = None
    if kind == "paquete" and body.get("lista"):
        from djhub.core import listas
        x = listas.obtener(str(body["lista"]))
        if x is None:
            return {"ok": False, "error": "La lista ya no existe"}
        lista_paths = listas.canciones(x, _listas_filas())
        if not lista_paths:                     # sin rutas, export_pack tomaría toda la biblioteca
            return {"ok": False, "error": "Esa lista no tiene canciones"}
    R = pipeline.Run(names[kind])
    R.phase = names[kind]

    def job():
        raw = om.C["raw"]
        if kind == "rekordbox":
            out = exporters.export_rekordbox(raw, log=om.say, nota=R.note)
            R.note(f"XML listo: {out}")
        elif kind == "paquete":
            paths = None
            if lista_paths is not None:
                paths = lista_paths
            elif body.get("ultima") and A.last_paths:
                paths = A.last_paths
            out = exporters.export_pack(raw, folder=body.get("carpeta") or None, paths=paths,
                                        audio=bool(body.get("audio", True)), log=om.say)
            R.note(f"Paquete listo: {out}")
            open_path(out.parent)
        else:
            res = exporters.import_pack(raw, Path(body["path"]), log=om.say)
            partes = [f"{n} {t}" for n, t in ((res["importadas"], "importadas"), (res["ya_estaban"], "ya estaban"), (res["sin_archivo"], "sin archivo")) if n]
            R.note(" · ".join(partes) or "Nada que importar")
            exporters.after_import(raw, log=om.say)
            om.collection_index()
        R.phase, R.finished = "Terminado", time.time()

    return start(R, job)


def pick_file(initial="", title="Elige el paquete", filetypes=None):
    """Diálogo nativo para elegir un archivo (tkinter). filetypes: [[nombre, patrón], ...]. None si no hay entorno gráfico."""
    try:
        import tkinter
        from tkinter import filedialog
    except Exception:
        return None
    root = tkinter.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    tipos = [tuple(t) for t in (filetypes or []) if isinstance(t, (list, tuple)) and len(t) == 2]         or [("Paquete de DJ hub", "*.zip")]
    try:
        initial = str(initial or "")
        if initial and not os.path.isdir(initial):
            initial = os.path.dirname(initial)
        path = filedialog.askopenfilename(initialdir=initial if initial and os.path.isdir(initial) else None,
                                          title=str(title or "Elige el archivo"), filetypes=tipos + [("Todos", "*.*")])
    finally:
        root.destroy()
    return path or ""


def dj_check(target, ruta="", music_root=None, raw=None):
    """Estado del programa DJ elegido: {target, ruta, estado}. estado: detectado | no_encontrado | sin_configurar | invalido.
    VirtualDJ: busca su database.xml (la configurada, la del disco de la música o la de Documentos).
    rekordbox no se detecta: la ruta (o la de `exporters.rekordbox_path`) vale si existe la carpeta de música."""
    from djhub.analyzer import vdj
    ruta = str(ruta or "").strip()
    if target == "virtualdj":
        found = vdj.database_for(music_root or "", ruta) if music_root else (ruta if ruta and os.path.exists(ruta) else "")
        if found:
            try:
                with open(found, "rb") as f:
                    if b"VirtualDJ_Database" not in f.read(4096):
                        return {"target": target, "ruta": found, "estado": "invalido"}
            except OSError:
                return {"target": target, "ruta": found, "estado": "no_encontrado"}
            return {"target": target, "ruta": found, "estado": "detectado"}
        return {"target": target, "ruta": ruta, "estado": "no_encontrado" if ruta else "sin_configurar"}
    if target == "rekordbox":
        if not ruta and music_root:
            from djhub import exporters
            ruta = str(exporters.rekordbox_path({"base_dir": (raw or {}).get("base_dir"), "music_root": music_root}))
        ok = bool(music_root) and Path(music_root).is_dir()
        return {"target": target, "ruta": ruta, "estado": "detectado" if ok and ruta else "sin_configurar"}
    return {"target": "ninguno", "ruta": "", "estado": "sin_configurar"}


def dj_state(raw, root):
    """dj_check según la config guardada (misma regla de «target» que la interfaz)."""
    exp = (raw or {}).get("export") or {}
    an = (raw or {}).get("analyzer") or {}
    target = exp.get("target") or ("virtualdj" if an.get("virtualdj_db") else "ninguno")
    ruta = exp.get("rekordbox_xml", "") if target == "rekordbox" else an.get("virtualdj_db", "")
    return dj_check(target, ruta, root, raw)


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
HUH_PUERTO = 0        # puerto del servidor de la guía (0 = no arrancó)


def huh_estado():
    return {"url": f"http://127.0.0.1:{HUH_PUERTO}/" if HUH_PUERTO else "", "version": huh.actual()[1]}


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
            self.send_header("Cache-Control", "no-cache" if path.endswith(".css") else "max-age=86400")
            self.end_headers()
            with contextlib.suppress(ConnectionError, OSError):
                self.wfile.write(data)
            return
        if not self._auth():
            return self._json({"error": "token"}, 403)
        if path == "/api/huh":
            return self._json(huh_estado())
        if path == "/api/componentes":
            from djhub.core import componentes
            return self._json({"componentes": componentes.estado(), "instalacion": componentes.instalacion()})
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
        if path == "/api/equivalentes" and A.config_ok:
            from djhub.core import equivalentes
            return self._json(equivalentes.pendientes_equivalentes())
        if (path == "/api/sharing" or path.startswith("/api/sharing/")) and A.config_ok:
            from urllib.parse import parse_qs, urlsplit
            return self._json(sharing_api("GET", path, parse_qs(urlsplit(self.path).query, keep_blank_values=True), {}))
        if path == "/api/library/styles" and A.config_ok:
            from djhub.core import catalog
            return self._json({"styles": catalog.known_styles(), "tags": catalog.known_tags()})
        if path == "/api/library/track" and A.config_ok:
            from urllib.parse import parse_qs, urlsplit
            from djhub.core import catalog
            return self._json(catalog.track_detail(parse_qs(urlsplit(self.path).query).get("p", [""])[0]))
        if path == "/api/listas" and A.config_ok:
            return self._json(listas_estado())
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
        if p == "/api/huh/revisar":
            huh.revisar()
            return self._json(huh_estado())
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
        if p == "/api/componentes/instalar":
            from djhub.core import componentes
            return self._json(componentes.iniciar(str(body.get("id") or "")))
        if p == "/api/pickfolder":
            path = pick_folder(body.get("initial", ""))
            return self._json({"ok": path is not None, "path": path or ""})
        if not A.config_ok:
            return self._json({"ok": False, "error": "Primero completa la configuración"})
        if p.startswith("/api/sharing/"):
            return self._json(sharing_api("POST", p, {}, body if isinstance(body, dict) else {}))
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
        if p == "/api/youtube/reintentar":
            steps = {k: bool(v) for k, v in (body.get("steps") or {}).items() if k in pipeline.STEPS}
            return self._json(enqueue_job("reintentar", "Reintentar en YouTube",
                                          lambda R: pipeline.reintentar_youtube(R, steps), key="yt"))
        if p == "/api/vpn/reintentar":
            steps = {k: bool(v) for k, v in (body.get("steps") or {}).items() if k in pipeline.STEPS}
            return self._json(enqueue_job("reintentar", "Reintentar en SoundCloud",
                                          lambda R: pipeline.reintentar_soundcloud(R, steps), key="vpn"))
        if p == "/api/vpn/youtube":
            steps = {k: bool(v) for k, v in (body.get("steps") or {}).items() if k in pipeline.STEPS}
            return self._json(enqueue_job("reintentar", "Buscar en YouTube",
                                          lambda R: pipeline.buscar_en_youtube_vpn(R, steps), key="yt"))
        if p == "/api/vpn/a_faltantes":
            from djhub.core import equivalentes
            return self._json({"ok": True, "n": equivalentes.esperan_vpn_a_faltantes()})
        if p == "/api/youtube/a_faltantes":
            from djhub.core import equivalentes
            return self._json({"ok": True, "n": equivalentes.reintentos_a_faltantes()})
        if p.startswith("/api/equivalentes/"):
            return self._json(equivalentes_action(p.rsplit("/", 1)[1], body))
        if p == "/api/queue/clear":
            return self._json(clear_queue(body))
        if p == "/api/library/dismiss":
            from djhub.core import catalog
            # solo marca la carpeta como correcta en el análisis (escritura atómica con candado):
            # se puede hacer con un proceso en curso
            n = catalog.dismiss(body.get("paths") or [])
            if not n:
                return self._json({"ok": False, "error": "Esa canción cambió de lugar. Actualiza la lista"})
            return self._json({"ok": True, "n": n})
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
            _vdj_movidas(res, res.get("moved") or {})
            return self._json(res)
        if p in ("/api/library/edit", "/api/library/bulk"):
            from djhub.core import catalog
            if A.busy:
                return self._json({"ok": False, "error": "Espera a que termine el proceso en curso"})
            try:
                if p.endswith("edit"):
                    res = catalog.edit(body.get("path", ""), body.get("changes") or {})
                    movidas = {body.get("path", ""): res["path"]} if res.get("ok") and res.get("path") else {}
                else:
                    res = catalog.bulk_edit(body.get("paths") or [], body.get("changes") or {})
                    movidas = res.get("moved") or {}
            except (ValueError, TypeError) as e:
                return self._json({"ok": False, "error": f"Valor inválido: {e}"})
            om.collection_index()
            _vdj_movidas(res, movidas)
            sharing_subir_ediciones()
            return self._json(res)
        if p == "/api/library/process":
            return self._json(start_library(body))
        if p == "/api/review":
            return self._json(apply_review(body.get("answers") or []))
        if p.startswith("/api/listas/") and A.config_ok:
            return self._json(listas_api(p.rsplit("/", 1)[1], body))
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
            path = pick_file(body.get("initial", ""), body.get("title") or "Elige el paquete", body.get("filetypes"))
            return self._json({"ok": path is not None, "path": path or ""})
        if p == "/api/djcheck":
            return self._json({"ok": True, **dj_check(body.get("target", ""), body.get("ruta", ""), body.get("music_root") or None, om.C["raw"])})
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


# ------------------------------------------------------------------ ventana propia (pywebview, sin marco)
WIN_MIN = (1040, 700)          # tamaño mínimo (px lógicos)
WIN_DEFAULT = (1400, 900)
_TITLEBAR_STRIP = 40           # alto de la franja de la barra que tiene que quedar visible para poder arrastrar la ventana
_U32 = None
_EDGES = ("n", "s", "e", "w", "ne", "nw", "se", "sw")


def ventana_valida(estado, monitores, minimo=WIN_MIN):
    """Valida el tamaño y la posición guardados contra los monitores actuales (función pura, en píxeles físicos).

    estado: {"x","y","w","h","max"}; monitores: lista de (x, y, ancho, alto) del área de trabajo, el primero es el principal.
    Devuelve {"x","y","w","h","max"} con el tamaño mínimo respetado y sin salirse del monitor; x e y quedan en None
    (centrar) si la barra de título no se vería en ningún monitor. None si el estado no sirve."""
    try:
        w, h = int(estado["w"]), int(estado["h"])
    except (KeyError, TypeError, ValueError):
        return None
    mx = bool(estado.get("max"))
    w, h = max(w, minimo[0]), max(h, minimo[1])
    if not monitores:
        return {"x": None, "y": None, "w": w, "h": h, "max": mx}
    try:
        x, y = int(estado["x"]), int(estado["y"])
    except (KeyError, TypeError, ValueError):
        x = y = None
    if x is not None:
        for (mx0, my0, mw, mh) in monitores:
            ancho = min(x + w, mx0 + mw) - max(x, mx0)                       # parte de la barra que cae dentro del monitor
            alto = min(y + _TITLEBAR_STRIP, my0 + mh) - max(y, my0)
            if ancho >= 120 and alto >= _TITLEBAR_STRIP - 10:
                return {"x": x, "y": y, "w": min(w, max(mw, minimo[0])), "h": min(h, max(mh, minimo[1])), "max": mx}
    _, _, pw, ph = monitores[0]
    return {"x": None, "y": None, "w": min(w, max(pw, minimo[0])), "h": min(h, max(ph, minimo[1])), "max": mx}


def _ventana_json() -> Path:
    return hubcfg.data_dir() / "ventana.json"


def _leer_ventana():
    try:
        return json.loads(_ventana_json().read_text("utf-8"))
    except (OSError, ValueError):
        return None


def _win32():
    """user32 propio (con las firmas que usamos): no se tocan las de ctypes.windll.user32, que usa pywebview."""
    import ctypes
    from ctypes import wintypes
    global _U32
    if _U32 is not None:
        return _U32
    u = ctypes.WinDLL("user32")
    u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
    u.IsZoomed.argtypes = [wintypes.HWND]
    u.IsIconic.argtypes = [wintypes.HWND]
    u.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    u.GetWindowPlacement.argtypes = [wintypes.HWND, ctypes.c_void_p]
    u.GetDpiForWindow.argtypes = [wintypes.HWND]
    u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u.SendMessageW.restype = ctypes.c_ssize_t
    _U32 = u
    return u


def _monitores_trabajo():
    """Áreas de trabajo de los monitores (x, y, ancho, alto) en píxeles físicos; el principal primero."""
    import ctypes
    from ctypes import wintypes

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]
    u = ctypes.windll.user32
    out = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HANDLE, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
    def cb(hmon, _hdc, _rect, _lp):
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        if u.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            r = mi.rcWork
            out.append((bool(mi.dwFlags & 1), (r.left, r.top, r.right - r.left, r.bottom - r.top)))
        return True
    u.EnumDisplayMonitors(None, None, cb, 0)
    out.sort(key=lambda t: not t[0])         # el principal (MONITORINFOF_PRIMARY) primero
    return [r for _, r in out]


def _hwnd_ventana(win=None):
    try:
        if win is not None and getattr(win, "native", None) is not None:
            return int(win.native.Handle.ToInt64())
    except Exception:
        pass
    return _find_window()


def _estado_ventana(hwnd):
    """{"x","y","w","h","max"} en píxeles físicos. Maximizada o minimizada: el rectángulo normal que Windows recuerda."""
    import ctypes
    from ctypes import wintypes

    class WINDOWPLACEMENT(ctypes.Structure):
        _fields_ = [("length", wintypes.UINT), ("flags", wintypes.UINT), ("showCmd", wintypes.UINT), ("ptMin", wintypes.POINT),
                    ("ptMax", wintypes.POINT), ("rcNormal", wintypes.RECT)]
    u = _win32()
    zoomed = bool(u.IsZoomed(hwnd))
    r = wintypes.RECT()
    if zoomed or u.IsIconic(hwnd):
        wp = WINDOWPLACEMENT()
        wp.length = ctypes.sizeof(WINDOWPLACEMENT)
        u.GetWindowPlacement(hwnd, ctypes.byref(wp))
        r = wp.rcNormal
    else:
        u.GetWindowRect(hwnd, ctypes.byref(r))
    return {"x": r.left, "y": r.top, "w": r.right - r.left, "h": r.bottom - r.top, "max": zoomed}


def _guardar_ventana(hwnd):
    try:
        _ventana_json().write_text(json.dumps(_estado_ventana(hwnd)), "utf-8")
    except Exception as e:  # noqa
        notify.dlog(f"ventana: no pude guardar el tamaño {e!r}")


def _esquinas_redondas(hwnd):
    """Windows 11: esquinas redondeadas del sistema (DWMWA_WINDOW_CORNER_PREFERENCE = DWMWCP_ROUND). Sin efecto en Windows 10."""
    import ctypes
    v = ctypes.c_int(2)
    return ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 33, ctypes.byref(v), 4)


def _limitar_maximizada(win, hwnd):
    """Una ventana sin marco maximizada tapa la barra de tareas: se limita al área de trabajo del monitor donde está."""
    from System import IntPtr
    from System.Drawing import Rectangle
    from System.Windows.Forms import Screen
    scr = Screen.FromHandle(IntPtr(hwnd))
    wa, b = scr.WorkingArea, scr.Bounds
    win.native.MaximizedBounds = Rectangle(wa.X - b.X, wa.Y - b.Y, wa.Width, wa.Height)


class VentanaApi:
    """Lo que la página puede pedirle a la ventana (window.pywebview.api.*). Los atributos con guion bajo no se exponen."""

    def __init__(self):
        self._win = None
        self._forzar = threading.Event()      # «Cerrar igual»: el evento de cierre ya no se cancela
        self._rz = None

    def _h(self):
        return _hwnd_ventana(self._win)

    def minimizar(self):
        self._win.minimize()

    def maximizada(self):
        h = self._h()
        return bool(h and _win32().IsZoomed(h))

    def maximizar_restaurar(self):
        era = self.maximizada()
        if era:
            self._win.restore()
        else:
            try:
                _limitar_maximizada(self._win, self._h())
            except Exception as e:  # noqa
                notify.dlog(f"ventana: límite al maximizar {e!r}")
            self._win.maximize()
        return not era                         # estado nuevo (maximizada o no)

    def arrastrar(self):
        """Arrastre nativo de la barra de título (restaura si está maximizada, Aero Snap): hace como si el clic cayera en la barra de título.
        Se ejecuta en el hilo de la interfaz de la ventana y no se lanza hasta que el mouse se suelta. Nunca lanza."""
        try:
            h = self._h()
            if not h:
                return False
            u = _win32()

            def mover():
                u.ReleaseCapture()
                u.SendMessageW(h, 0x00A1, 2, 0)          # WM_NCLBUTTONDOWN, HTCAPTION
            form = getattr(self._win, "native", None)
            if form is not None and hasattr(form, "Invoke"):
                from System import Action
                form.Invoke(Action(mover))
            else:
                mover()
            return True
        except Exception as e:  # noqa
            notify.dlog(f"ventana: arrastrar {e!r}")
            return False

    def leer_portapapeles(self):
        """Texto del portapapeles de Windows ("" si no hay texto o falla). Nunca lanza."""
        try:
            import ctypes
            from ctypes import wintypes
            u, k = ctypes.windll.user32, ctypes.windll.kernel32
            u.OpenClipboard.argtypes = [wintypes.HWND]
            u.OpenClipboard.restype = wintypes.BOOL
            u.GetClipboardData.argtypes = [wintypes.UINT]
            u.GetClipboardData.restype = wintypes.HANDLE
            k.GlobalLock.argtypes = [wintypes.HGLOBAL]
            k.GlobalLock.restype = ctypes.c_void_p
            k.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
            if not u.OpenClipboard(None):
                return ""
            try:
                h = u.GetClipboardData(13)             # CF_UNICODETEXT
                if not h:
                    return ""
                p = k.GlobalLock(h)
                if not p:
                    return ""
                try:
                    return ctypes.wstring_at(p) or ""
                finally:
                    k.GlobalUnlock(h)
            finally:
                u.CloseClipboard()
        except Exception as e:  # noqa
            notify.dlog(f"ventana: portapapeles {e!r}")
            return ""

    def cerrar(self):
        self._win.destroy()                    # pasa por _al_cerrar: si hay trabajo, pregunta en la interfaz

    def cerrar_igual(self):
        self._forzar.set()
        self._win.destroy()

    # redimensionar por los bordes: se lee el cursor aquí (píxeles físicos) para no mezclar escalas de pantalla
    def resize_start(self, edge):
        import ctypes
        from ctypes import wintypes
        h = self._h()
        u = _win32()
        if not h or edge not in _EDGES or u.IsZoomed(h):
            self._rz = None
            return False
        r, p = wintypes.RECT(), wintypes.POINT()
        u.GetWindowRect(h, ctypes.byref(r))
        u.GetCursorPos(ctypes.byref(p))
        dpi = u.GetDpiForWindow(h) or 96
        self._rz = (edge, p.x, p.y, (r.left, r.top, r.right, r.bottom), dpi / 96)
        return True

    def resize_step(self):
        import ctypes
        from ctypes import wintypes
        if not self._rz:
            return False
        edge, cx, cy, (l, t, r, b), scale = self._rz
        p = wintypes.POINT()
        u = _win32()
        u.GetCursorPos(ctypes.byref(p))
        dx, dy = p.x - cx, p.y - cy
        mw, mh = int(WIN_MIN[0] * scale), int(WIN_MIN[1] * scale)
        if "e" in edge:
            r = max(r + dx, l + mw)
        if "w" in edge:
            l = min(l + dx, r - mw)
        if "s" in edge:
            b = max(b + dy, t + mh)
        if "n" in edge:
            t = min(t + dy, b - mh)
        u.SetWindowPos(self._h(), None, l, t, r - l, b - t, 0x0004 | 0x0010)     # SWP_NOZORDER | SWP_NOACTIVATE
        return True

    def resize_end(self):
        self._rz = None
        return True


def run_window(url: str) -> bool:
    """Abre DJ hub en una ventana propia (pywebview/WebView2, sin marco) y espera a que se cierre.

    Tiene que llamarse desde el hilo principal. Devuelve False si no se pudo abrir (falta pywebview o WebView2):
    entonces quien llama abre el navegador. Al cerrarse la ventana, la app se apaga."""
    try:
        import webview
    except Exception as e:  # noqa
        notify.dlog(f"ventana: pywebview no está disponible {e!r}")
        return False
    api = VentanaApi()
    win_os = sys.platform.startswith("win")
    estado = _leer_ventana() if win_os else None
    win = webview.create_window("DJ hub", url, js_api=api, width=WIN_DEFAULT[0], height=WIN_DEFAULT[1], min_size=WIN_MIN,
                                frameless=True, easy_drag=False, text_select=True, draggable=True, background_color="#0D0D1F")
    api._win = win

    def al_cerrar():
        if api._forzar.is_set() or not A.busy:
            if win_os and (h := api._h()):
                _guardar_ventana(h)
            return True
        def preguntar():                       # evaluate_js bloquea: no desde el hilo de la ventana
            try:
                ok = win.evaluate_js("window.preguntarCerrar ? (window.preguntarCerrar(), true) : false")
            except Exception:
                ok = False
            if ok is not True:                 # la interfaz no respondió: no dejar la ventana imposible de cerrar
                api.cerrar_igual()
        threading.Thread(target=preguntar, daemon=True).start()
        return False

    def al_mostrar():
        if not win_os:
            return
        try:
            h = api._h()
            if not h:
                return
            u = _win32()
            scale = (u.GetDpiForWindow(h) or 96) / 96
            est = ventana_valida(estado, _monitores_trabajo(), (int(WIN_MIN[0] * scale), int(WIN_MIN[1] * scale))) if estado else None
            if est:
                x, y = est["x"], est["y"]
                if x is None:                  # sin posición válida: centrar en el monitor principal
                    mon = (_monitores_trabajo() or [(0, 0, est["w"], est["h"])])[0]
                    x, y = mon[0] + (mon[2] - est["w"]) // 2, mon[1] + (mon[3] - est["h"]) // 2
                u.SetWindowPos(h, None, x, y, est["w"], est["h"], 0x0004 | 0x0010)
                if est["max"]:
                    _limitar_maximizada(win, h)
                    win.maximize()
            try:
                _limitar_maximizada(win, h)          # también para Win+↑ y el ajuste a los bordes
            except Exception as e:  # noqa
                notify.dlog(f"ventana: límite al maximizar {e!r}")
            try:
                notify.dlog(f"ventana: esquinas DWM hr={_esquinas_redondas(h)}")
            except Exception as e:  # noqa
                notify.dlog(f"ventana: esquinas DWM error {e!r}")
        except Exception as e:  # noqa
            notify.dlog(f"ventana: restaurar tamaño {e!r}")

    win.events.closing += al_cerrar
    win.events.shown += al_mostrar
    if win_os:
        threading.Thread(target=_fix_taskbar_icon, daemon=True).start()
    ico = STATIC / "images.ico"
    try:
        webview.start(icon=str(ico) if ico.is_file() else None, private_mode=False, storage_path=str(hubcfg.data_dir() / "webview2"))
    except Exception as e:  # noqa
        notify.dlog(f"ventana: no se pudo abrir {e!r}")
        return False
    return True


_ICONS = {"/favicon.ico": ("images.ico", "image/x-icon"), "/icon-192.png": ("icon-192.png", "image/png"),
          "/icon-512.png": ("icon-512.png", "image/png"), "/manifest.json": ("", "application/manifest+json"),
          "/tokens.css": ("tokens.css", "text/css; charset=utf-8")}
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
    """Pone images.ico como icono de la ventana (grande y pequeño) para que la barra de tareas lo muestre nítido."""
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
    """Hilo: espera la ventana de DJ hub (hasta ~20 s), le pone el AppUserModelID del acceso directo y el icono bueno (un reintento por si WebView2 lo pisa al cargar)."""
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
        for i in range(2):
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
    ap.add_argument("--app", action="store_true", help="abrir en ventana propia (pywebview, sin marco)")
    ap.add_argument("--auto-cerrar", action="store_true", help="solo si se abre en el navegador: cerrar el servidor cuando se cierra la pestaña y no hay nada procesándose (con la ventana propia, cerrarla ya apaga la app)")
    ap.add_argument("--solo-servidor", action="store_true", help="desarrollo: servidor sin ventana ni navegador; imprime la URL y el token")
    args = ap.parse_args(argv)
    if sys.executable.lower().endswith("pythonw.exe"):
        _hide_consoles()
    if _running_instance(args.port):                 # ya está abierto: traer su ventana al frente
        if not args.no_open and not args.solo_servidor and not (args.app and _focus_window()):
            webbrowser.open(f"http://127.0.0.1:{args.port}/")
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
        threading.Thread(target=_vdj_vigilar, daemon=True).start()
        threading.Thread(target=notify.setup, args=(Path(__file__).resolve().parent.parent.parent, Path(__file__).parent / "static" / "images.ico"), daemon=True).start()
    if not os.environ.get("DJHUB_NOUPDATE"):
        threading.Thread(target=app_update.watch, daemon=True).start()
    global HUH_PUERTO
    try:                                         # la guía va en su propio puerto: otro origen, sin token
        HUH_PUERTO = huh.servir()
    except Exception as e:  # noqa: BLE001
        print(f"! La guía no arrancó: {e}")
    if A.config_ok:                              # Sharing: sigue la subida donde quedó y vigila la nube
        try:
            from djhub.sharing import sync
            _s = sync.instancia()
            if _s.configurado:
                _s.retomar()
                _s.iniciar_vigilante()
        except Exception as e:  # noqa: BLE001
            print(f"! Sharing no arrancó: {e}")
    d = doctor()
    if not d["ok"]:
        print(f"! Faltan herramientas: {', '.join(d['missing'])}. {d['help']}")
    if args.solo_servidor:
        print(f"Token de sesión: {TOKEN}   (la página lo trae incrustado; para curl: cabecera X-Token)")
    window = args.app and not args.no_open and not args.solo_servidor
    if window:                                   # ventana propia: el servidor en un hilo y la ventana en el principal
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            if run_window(url):
                notify.dlog("ventana cerrada: apagando")
                os._exit(0)                      # cerrar la ventana apaga la app (con trabajo en curso, la interfaz ya preguntó)
        except KeyboardInterrupt:
            os._exit(0)
        print("! No pude abrir la ventana propia (¿falta WebView2?). Abro el navegador.")
        webbrowser.open(url)
    elif not args.no_open and not args.solo_servidor:
        webbrowser.open(url)
    if args.auto_cerrar and not args.solo_servidor:      # respaldo en el navegador: sin ventana que cerrar, se apaga al dejar de recibir latidos
        def idle_exit():
            A.last_seen = time.time()
            while True:
                time.sleep(15)
                idle = time.time() - (getattr(A, "last_seen", 0) or 0)
                if idle > 90 and not A.busy:
                    os._exit(0)
        threading.Thread(target=idle_exit, daemon=True).start()
    try:
        if window:
            while True:                          # el servidor ya corre en su hilo
                time.sleep(3600)
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
