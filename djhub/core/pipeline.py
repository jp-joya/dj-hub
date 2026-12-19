"""Flujo único: links -> descargar -> (YouTube en paralelo para las que faltan) -> analizar -> limpiar -> mover.

Cada canción tiene un registro con su estado, que la interfaz muestra en vivo.
Lo dudoso no se decide a ciegas: va a la cola de revisión (`_config/review.json`).
"""
from __future__ import annotations

import re
import shutil
import threading
import time
from pathlib import Path

from djhub.core import organizer as om

# estados de una canción (la UI los muestra con color)
PENDING, WORKING, DONE, SKIPPED, REVIEW, ERROR = "pendiente", "trabajando", "listo", "omitida", "revisar", "error"


def compartir_auto(rutas):
    """Sharing: encola para subir lo que terminó de analizarse (si hay biblioteca y «compartir automáticamente»).
    Nunca interrumpe el flujo: cualquier fallo se ignora."""
    try:
        from djhub.sharing import sync
        s = sync.instancia()
        if s.configurado:
            s.encolar_subida_auto(list(rutas))
    except Exception:  # noqa: BLE001
        pass


def compartir_al_mover(pares):
    """Sharing: lo que DJ hub mueve de una carpeta que no se sube a una que sí, se encola para subir.
    Nunca interrumpe el movimiento: cualquier fallo se ignora."""
    try:
        from djhub.sharing import sync
        s = sync.instancia()
        if s.configurado:
            s.al_mover(list(pares))
    except Exception:  # noqa: BLE001
        pass


class Run:
    """Estado observable de una ejecución."""

    def __init__(self, source: str = ""):
        self.source = source
        self.tracks: dict[str, dict] = {}
        self.order: list[str] = []
        self.phase = "Preparando"
        self.started = time.time()
        self.finished = None
        self.error = ""
        self.notes: list[str] = []
        self.lock = threading.Lock()
        self.handled: set[str] = set()      # archivos de la bandeja ya procesados en esta ejecución
        self.done_paths: list[str] = []     # rutas finales de lo que quedó listo
        self.cancel = False                 # el usuario pidió cancelar
        self.logs: dict[str, str] = {}      # salida de yt-dlp por canción (para ver el error exacto)

    def add(self, key, artist="", title="", **kw):
        with self.lock:
            if key not in self.tracks:
                self.order.append(key)
                self.tracks[key] = {"key": key, "artist": artist, "title": title, "status": PENDING,
                                    "step": "En cola", "detail": "", **kw}
            return self.tracks[key]

    def set(self, key, status=None, step=None, **kw):
        with self.lock:
            t = self.tracks.get(key)
            if t is None:
                return
            if status:
                t["status"] = status
            if step is not None:
                t["step"] = step
            t.update(kw)

    def note(self, msg):
        self.notes.append(msg)
        om.say(msg)

    def snapshot(self):
        with self.lock:
            tr = [dict(self.tracks[k]) for k in self.order]
        counts = {}
        for t in tr:
            counts[t["status"]] = counts.get(t["status"], 0) + 1
        phase = "Cancelando…" if self.cancel and not self.finished else self.phase
        return {"source": self.source, "phase": phase, "tracks": tr, "counts": counts, "notes": self.notes[-20:],
                "started": self.started, "finished": self.finished, "error": self.error}


# ------------------------------------------------------------------ descarga
META_LOCK = threading.Lock()     # meta.json lo tocan a la vez la descarga de YouTube y el organizador


def _inbox_file(track_id: str):
    for p in om.audio_files(om.C["inbox"]):
        if om.file_id(p.name) == track_id:
            return p
    return None


def playlist_folder(name: str, url: str) -> str:
    """Carpeta de género que indica el nombre de la playlist ('psytrance' -> Psytrance), o ''."""
    from djhub.core import genres, links
    S = om.C["genre"]
    for text in (name, links.playlist_slug(url)):
        g = links.genre_from_name(text, om.music_folders(), list(S["families"]), S["keywords"], S["style_to_family"])
        if g:
            return g if g in om.music_folders() else genres.folder_for(g, S)
    return ""


def download_stage(R: Run, source: str, dest: str = "", pname: str = ""):
    R.phase = "Leyendo la playlist"
    try:
        session = om.stage_list([source])
    except SystemExit as e:
        if R.cancel:                      # se cortó yt-dlp a propósito
            raise _Cancel()
        R.note(f"No se pudo leer {source}: {str(e).removeprefix('ERROR: ')}")   # un link malo no frena los demás de la cola
        return None
    if R.cancel:
        raise _Cancel()
    pname = pname or session["name"]
    pfolder = dest or playlist_folder(pname, source)
    if pfolder:
        R.note(f"«{pname}» va a {pfolder}.")
    with META_LOCK:
        meta = om.load_meta()
        for i in session["track_ids"]:
            if i in meta:
                meta[i].update(playlist=pname, playlist_folder=pfolder)
        om.save_meta(meta)
    for i in session["track_ids"]:
        m = meta.get(i, {})
        R.add(i, m.get("artist", ""), m.get("title", ""), duration=m.get("duration") or 0, playlist=pname,
              source="SoundCloud" if "soundcloud" in (m.get("url") or source) else "YouTube")
    chk = om.verify_archive(om.C["cfgdir"] / "descargadas.txt", session["track_ids"])
    if chk["restored"] or chk["forgotten"]:
        R.note(f"{len(chk['restored']) + len(chk['forgotten'])} canciones no estaban en la biblioteca: "
               f"se recuperan o se bajan de nuevo.")
    done_before = om.archived_ids(om.C["cfgdir"] / "descargadas.txt")
    url_ids = session.get("url_ids") or {}
    for u, i in url_ids.items():
        R.set(i, url=u)
    urls = []
    for u in session["urls"]:
        i = url_ids.get(u)
        if i and i in done_before and not _inbox_file(i):
            R.set(i, SKIPPED, "Ya la tienes")
        else:
            urls.append(u)

    R.phase = "Descargando"
    reasons, vpn_ids = {}, set()

    def started(u):
        if url_ids.get(u):
            R.set(url_ids[u], WORKING, "Descargando", progress=0, speed=None, eta=None)

    def progress(u, frac, speed, eta):
        if url_ids.get(u):
            R.set(url_ids[u], progress=round(frac, 3) if frac is not None else None, speed=speed, eta=eta)

    def finished(u, errs, log=""):
        i = url_ids.get(u)
        if not i:
            return
        R.logs[i] = log
        t = R.tracks.get(i, {})
        from djhub.core import history
        ok = bool(_inbox_file(i))
        history.add({"playlist": pname, "artist": t.get("artist", ""), "title": t.get("title", ""), "url": u,
                     "ok": ok, "error": "" if ok else (errs[0] if errs else ""), "log": "" if ok else log[-3000:]})
        R.set(i, progress=1.0 if ok else None, speed=None, eta=None)
        if ok:
            R.set(i, WORKING, "Descargada")
        else:
            drm = any("drm" in e.lower() or "format" in e.lower() for e in errs)
            # bloqueo por país: «not available in your country», «geo restriction», «region». Un «not available» a secas
            # (borrada, privada) no lo es: esa sigue el flujo normal (YouTube)
            geo = any(re.search(r"countr|geo[- ]?(restrict|block)|\bgeo\b|region", e, re.I) for e in errs)
            if errs and errs[0] == "CANCELADA":
                reasons[i] = "CANCELADA"
                R.set(i, SKIPPED, "Cancelada")
            elif geo and not drm:      # bloqueada por país (casi siempre la VPN apagada): espera, no va a YouTube
                vpn_ids.add(i)
                R.set(i, SKIPPED, "No disponible en tu país: prende la VPN", stage="vpn",
                      detail=(errs or [""])[0].replace("ERROR:", "").strip()[:220])
            else:
                reasons[i] = ("protegida (DRM)" if drm else "no disponible en tu país" if geo else
                              (errs[0].replace("ERROR:", "").strip()[:140] if errs else "no se descargó"))
                why = "Protegida" if drm else "No disponible en tu país" if geo else "No bajó"
                R.set(i, WORKING, why + ": buscando en YouTube", stage="youtube",
                      detail=(errs or [""])[0].replace("ERROR:", "").strip()[:220])

    om.download_urls(urls, om.C["cfgdir"] / "descargadas.txt", None, started, finished, cancel=lambda: R.cancel,
                     on_progress=progress)
    if not R.cancel:
        from djhub.core import missing
        got = [i for i in session["track_ids"] if _inbox_file(i)]
        if got:
            missing.remove(got)               # si antes había fallado (p. ej. sin VPN) y ahora bajó, sale de Faltantes
        # lo que no bajó (protegido, bloqueado, error) se busca en YouTube en `youtube_stage`; lo cancelado a mano no
        fallidas = om.stage_failed(session)
        pendientes = {sc["id"] for sc in fallidas}
        for i in session["track_ids"]:        # no bajó, pero ya tiene su equivalente de YouTube de una vez anterior
            if i not in got and i not in pendientes and i not in vpn_ids and reasons.get(i) not in (None, "CANCELADA"):
                R.set(i, SKIPPED, "Ya la tienes", stage="")
        esperan = [{**sc, "reason": "bloqueada en tu país", "playlist": pname, "playlist_folder": pfolder}
                   for sc in fallidas if sc["id"] in vpn_ids]
        if esperan:
            from djhub.core import equivalentes
            equivalentes.agregar_esperan_vpn(esperan)
        session["failed"] = [{**sc, "reason": reasons.get(sc["id"], "no se descargó"), "playlist": pname,
                              "playlist_folder": pfolder}
                             for sc in fallidas if reasons.get(sc["id"]) != "CANCELADA" and sc["id"] not in vpn_ids]
    return session


NO_RESPONDE = "YouTube no responde"


def youtube_stage(R: Run, sessions: list, review: list):
    """Lo que no bajó de SoundCloud (protegido con DRM o con error; lo bloqueado en tu país espera la VPN y solo llega
    aquí con «Buscar en YouTube») se busca en YouTube:
    1. equivalente seguro (exacta, probable o puntaje ≥ `yt_umbral`) → se baja y sigue el flujo (con marca si no es exacta);
    2. candidatos dudosos → «Por confirmar» en Procesamiento → Equivalentes (no se baja);
    3. YouTube no respondió, la búsqueda o la descarga fallaron → esperan un Reintentar en Descarga
       (`equivalentes.reintentos`), no van a Faltantes;
    4. no está en YouTube → Faltantes, lo último.
    -> [(sc, yt_id)] bajados."""
    failed = [sc for s in sessions for sc in s.get("failed", [])]
    if not failed:
        return []
    from concurrent.futures import ThreadPoolExecutor
    from djhub.core import equivalentes, missing, youtube
    picks, faltan, revisar, otra_vez, log, lock = [], [], [], [], [], threading.Lock()
    R.phase = "Buscando en YouTube"

    def a_faltantes(sc, msg, reason, detail=""):
        with lock:
            faltan.append({**sc, "reason": reason})
        R.set(sc["id"], ERROR, "En Faltantes", stage="faltante", detail=detail or msg)

    def a_reintentar(sc, msg="", detail=""):
        with lock:
            otra_vez.append(sc)
        R.set(sc["id"], ERROR, (msg + ": espera Reintentar") if msg == NO_RESPONDE else "Espera Reintentar",
              stage="reintentar", detail=detail or msg)

    def one(sc):
        if R.cancel:
            return
        if caida.is_set():                    # YouTube ya falló con otra: no se espera canción por canción
            return a_reintentar(sc, NO_RESPONDE)
        R.set(sc["id"], WORKING, "Buscando en YouTube", stage="youtube")
        try:
            r = youtube.search(sc, log=log, cancel=lambda: R.cancel or caida.is_set())
        except youtube.SearchError as e:      # no se pudo buscar: no es «no existe». Espera Reintentar
            caida.set()
            return a_reintentar(sc, "Falló la búsqueda", str(e)[:160])
        if caida.is_set() and not R.cancel:   # otra búsqueda vio caer YouTube a mitad de esta
            return a_reintentar(sc, NO_RESPONDE)
        if R.cancel:
            return
        if r["pick"]:
            with lock:
                picks.append((sc, r["pick"], equivalentes.mark_for(sc, r)))
            R.set(sc["id"], WORKING, "Encontrada" + ("" if r["level"] == "exacta" else " (parecida)"),
                  yt_id=r["pick"])
        elif r["cands"]:
            with lock:
                om.queue_yt_review(review, r)
                revisar.append(sc)
            R.set(sc["id"], REVIEW, "Por confirmar en Equivalentes", detail=f"{len(r['cands'])} candidatos en YouTube")
        else:
            a_faltantes(sc, "No está en YouTube", sc.get("reason") or "no está en YouTube")

    caida = threading.Event()
    R.phase = "Comprobando YouTube"
    for sc in failed:
        R.set(sc["id"], WORKING, "Comprobando YouTube…", stage="youtube")
    vivo = youtube.alcanzable()
    R.phase = "Buscando en YouTube"
    if vivo:
        with ThreadPoolExecutor(max_workers=4) as ex:
            list(ex.map(one, failed))
    else:                                     # sin YouTube no se espera canción por canción
        for sc in failed:
            a_reintentar(sc, NO_RESPONDE)
    om.jsave(om.C["cfgdir"] / "youtube_log.json", log)       # detalle de cada búsqueda (para diagnosticar)
    if picks and not R.cancel:
        R.phase = "Descargando de YouTube"
        for sc, _, _ in picks:
            R.set(sc["id"], WORKING, "Descargando de YouTube")
        with META_LOCK:                       # solo el mapeo; la descarga va fuera del candado
            meta = om.load_meta()
            for sc, y, mk in picks:
                meta[y] = {**sc, "source": "youtube", "sc_dur": sc.get("duration"), **({"equivalente": mk} if mk else {})}
            om.save_meta(meta)
        archive = om.C["cfgdir"] / "descargadas_yt.txt"
        om.verify_archive(archive, [y for _, y, _ in picks])
        por_url = {"https://www.youtube.com/watch?v=" + y: sc["id"] for sc, y, _ in picks}
        errores = {}

        def empieza(u):
            if por_url.get(u):
                R.set(por_url[u], WORKING, "Descargando de YouTube", progress=0, speed=None, eta=None)

        def avanza(u, frac, speed, eta):
            if por_url.get(u):
                R.set(por_url[u], progress=round(frac, 3) if frac is not None else None, speed=speed, eta=eta)

        def termina(u, errs, log=""):      # guarda la salida de yt-dlp: el detalle de la fila la muestra si falla
            i = por_url.get(u)
            if i:
                R.logs[i] = log
                errores[i] = (errs or [""])[0].replace("ERROR:", "").strip()[:220]
                R.set(i, speed=None, eta=None)

        om.download_urls(list(por_url), archive, None, empieza, termina, cancel=lambda: R.cancel, on_progress=avanza)
        got = om.archived_ids(archive)
        for sc, y, _ in picks:
            if y not in got:
                a_reintentar(sc, "Falló la descarga", errores.get(sc["id"], ""))
            else:
                R.set(sc["id"], progress=1.0)
        picks = [p for p in picks if p[1] in got]
    tratadas = {sc["id"] for sc, _, _ in picks} | {sc["id"] for sc in revisar} | {sc["id"] for sc in faltan}
    tratadas |= {sc["id"] for sc in otra_vez}
    otra_vez += [{**sc} for sc in failed if sc["id"] not in tratadas]        # cancelado a mitad: que no se pierdan
    if otra_vez:
        equivalentes.agregar_reintentos(otra_vez)
    ya = [sc["id"] for sc, _, _ in picks] + [sc["id"] for sc in revisar] + [sc["id"] for sc in otra_vez]
    if ya:
        missing.remove(ya)                    # si ya estaban en Faltantes de una vez anterior, salen
    for sc in faltan:
        missing.add([sc], sc.get("playlist", ""), sc.get("playlist_folder", ""))
    partes = []                               # solo lo que pide acción, sin ceros
    if revisar:
        partes.append(f"{len(revisar)} por confirmar en Equivalentes")
    if otra_vez:
        partes.append(f"{len(otra_vez)} {'espera' if len(otra_vez) == 1 else 'esperan'} Reintentar")
    if faltan:
        partes.append(f"{len(faltan)} en Faltantes")
    if partes:
        R.note(" · ".join(partes))
    if otra_vez:
        R.note("YouTube no responde: apaga la VPN y reintenta." if not vivo else "Falló la conexión con YouTube: reintenta.")
    return [(sc, y) for sc, y, _ in picks]


def reintentar_youtube(R: Run, steps: dict | None = None):
    """Botón Reintentar de Descarga: vuelve a buscar en YouTube lo que quedó esperando y organiza lo que baje."""
    from djhub.core import equivalentes
    if not om.C:
        om.setup()
    items = equivalentes.tomar_reintentos()
    if not items:
        R.phase, R.finished = "Nada que reintentar", time.time()
        return R
    for sc in items:
        R.add(sc["id"], sc.get("artist", ""), sc.get("title", ""), playlist=sc.get("playlist") or "Reintentar",
              stage="youtube")
    review = om.load_review()
    try:
        youtube_stage(R, [{"failed": items}], review)
    finally:
        om.save_review(review)
    if R.cancel:
        R.phase, R.finished = "Cancelado", time.time()
        return R
    return run(R, "", steps=steps)            # organiza lo que llegó a la bandeja


def _olvidar_descargadas(ids):
    """Saca ids del archivo de ya-bajadas de SoundCloud: así yt-dlp los baja de nuevo (y `verify_archive` no
    rescata de la papelera el preview que quedó de la vez anterior)."""
    archive = om.C["cfgdir"] / "descargadas.txt"
    ids = set(ids) & om.archived_ids(archive)
    if ids:
        lines = archive.read_text("utf-8", errors="replace").splitlines()
        archive.write_text("".join(ln + chr(10) for ln in lines if ln.strip() and ln.split()[-1] not in ids), "utf-8")


def reintentar_soundcloud(R: Run, steps: dict | None = None):
    """Botón Reintentar de las que esperan la VPN: vuelve a bajarlas de SoundCloud y organiza lo que baje.
    Si vuelve a salir un preview o un bloqueo por país, quedan otra vez en espera (nunca pasan solas a Faltantes);
    lo demás que falle sigue el flujo normal (YouTube)."""
    from djhub.core import equivalentes
    if not om.C:
        om.setup()
    items = equivalentes.tomar_esperan_vpn()
    if not items:
        R.phase, R.finished = "Nada que reintentar", time.time()
        return R
    con_url = [sc for sc in items if sc.get("url")]
    sin_url = [sc for sc in items if not sc.get("url")]
    if sin_url:                               # sin link no hay cómo reintentar en SoundCloud: que sigan en espera
        equivalentes.agregar_esperan_vpn(sin_url)
    if not con_url:
        R.phase, R.finished = "Nada que reintentar", time.time()
        return R
    _olvidar_descargadas(sc["id"] for sc in con_url)
    with META_LOCK:                           # que `stage_failed` y los nombres encuentren la canción
        meta = om.load_meta()
        for sc in con_url:
            meta[sc["id"]] = {**meta.get(sc["id"], {}), **{k: v for k, v in sc.items() if k != "reason"}}
        om.save_meta(meta)
    from djhub.core import links
    urls = [links.clean_url(sc["url"]) for sc in con_url]
    pn = {links.clean_url(sc["url"]): sc.get("playlist", "") for sc in con_url}
    dest = {links.clean_url(sc["url"]): sc.get("playlist_folder", "") for sc in con_url}
    return run(R, urls, steps=steps, dest=dest, pname=pn)


def buscar_en_youtube_vpn(R: Run, steps: dict | None = None):
    """Opción «Buscar en YouTube» de las que esperan la VPN: entran al flujo normal de YouTube y se organiza."""
    from djhub.core import equivalentes
    if not om.C:
        om.setup()
    items = equivalentes.tomar_esperan_vpn()
    if not items:
        R.phase, R.finished = "Nada que reintentar", time.time()
        return R
    for sc in items:
        R.add(sc["id"], sc.get("artist", ""), sc.get("title", ""), playlist=sc.get("playlist") or "Reintentar",
              stage="youtube")
    review = om.load_review()
    try:
        youtube_stage(R, [{"failed": items}], review)
    finally:
        om.save_review(review)
    if R.cancel:
        R.phase, R.finished = "Cancelado", time.time()
        return R
    return run(R, "", steps=steps)


# ---------------------------------------------------------------- organizar
def organize_stage(R: Run, review: list, analyzer=None, dry=False, steps=None, dest_folder: str = ""):
    """Analiza, limpia y mueve todo lo que esté en la bandeja de entrada.
    steps: {analisis, genero, nombre} (True por defecto) para procesar más o menos."""
    steps = steps or {}
    cfg = om.C["cfg"]
    R.phase = "Analizando y organizando"
    with META_LOCK:
        meta = om.load_meta()
    yt_to_track = {k: v.get("id") for k, v in meta.items() if v.get("source") == "youtube" and v.get("id")}
    files = sorted(om.audio_files(om.C["inbox"]), key=lambda p: p.stat().st_size, reverse=True)
    files = [p for p in files if p.name not in R.handled]
    if not files:
        return
    coll = om.collection_index()
    batch, todo, changed = [], [], {}

    for p in files:
        R.handled.add(p.name)
        fid = om.file_id(p.name) or ""
        key = yt_to_track.get(fid) if yt_to_track.get(fid) in R.tracks else (fid if fid in R.tracks else p.name)
        m = meta.get(fid)
        if key not in R.tracks:
            R.add(key, "", p.stem, source="Bandeja", playlist=(m or {}).get("playlist") or "Bandeja de entrada")
        R.set(key, WORKING, "Revisando", file=p.name, stage="organizar")
        info = om.read_info(p)
        if info["duration"] < cfg["min_duration_s"] or (m and m.get("source") != "youtube" and m.get("duration")
                                                        and m["duration"] - info["duration"] > 25):
            # preview de SoundCloud (canción completa bloqueada por país): el preview va a la papelera y la
            # canción espera la VPN (reintentar en SoundCloud, buscar en YouTube o pasar a Faltantes)
            from djhub.core import equivalentes
            sc = dict(m) if m else {"id": fid or p.stem, "artist": "", "title": om.clean_junk(p.stem), "duration": 0, "url": ""}
            sc.setdefault("id", fid or p.stem)
            sc.update(reason="preview", playlist=sc.get("playlist", "") or R.tracks.get(key, {}).get("playlist", ""),
                      playlist_folder=dest_folder or sc.get("playlist_folder", ""))
            if not dry:
                equivalentes.agregar_esperan_vpn([sc])
                om.trash_file(p)
            R.set(key, SKIPPED, "Solo bajó un preview: prende la VPN", stage="vpn")
            continue
        if m and m.get("source") == "youtube" and m.get("sc_dur") and abs(info["duration"] - m["sc_dur"]) > cfg["yt_duration_tolerance_s"]:
            m = {**m, "dur_mismatch": True}
            meta[fid] = changed[fid] = m
            R.set(key, detail=f"Versión de YouTube de {info['duration']:.0f}s (SoundCloud {m['sc_dur']:.0f}s)")
        artist, title, src = om.resolve_names(p, info, meta)
        R.set(key, artist=artist, title=title)
        ents = om.entries_for(p, artist, title, info["duration"])
        e = ents[0]
        dup = om.find_dup(ents, coll + batch)
        if dup:
            if not dry:
                om.trash_file(p)
            R.set(key, SKIPPED, "Ya la tienes", detail=f"{dup['path'].parent.name}/{dup['path'].name}")
            continue
        e["path"] = p
        batch.append(e)
        todo.append((key, p, info, artist, title, m))

    futures = {}
    if analyzer:
        for key, p, *_ in todo:
            futures[key] = analyzer.submit(p)
            R.set(key, step="En cola para analizar")

    for key, p, info, artist, title, m in todo:
        if R.cancel:
            R.set(key, SKIPPED, "Cancelada")
            continue
        r = None
        if analyzer:
            R.set(key, step="Analizando")
            try:
                r = futures[key].result()
                R.set(key, step="Detectando género")
                r = analyzer.finish(p, r, dest_folder or (m or {}).get("playlist_folder") or "")
                from djhub.analyzer.track import genre_label
                R.set(key, bpm=r.get("bpm"), energy=r.get("energia"), genre=genre_label(r), cues=len(r.get("cues", [])))
            except Exception as ex:
                R.set(key, detail=f"Sin análisis: {ex}"[:160])
                r = None
        if steps.get("genero", True):
            folder, ambiguous, why = om.route(artist, title, info, p.name, (r or {}).get("genero"), (r or {}).get("features"))
            if analyzer and r is None:
                ambiguous, why = True, "sin análisis de género"
        else:                                    # sin catalogar: a "Sin clasificar" (o a la carpeta de la playlist)
            folder, ambiguous, why = om.C["genre"]["fallback"], False, ""
        pf = dest_folder or (m or {}).get("playlist_folder")
        if pf:                                   # el nombre de la playlist manda
            if folder != pf and not ambiguous and r:
                R.set(key, detail=f"El análisis sugería {folder}; va a {pf} por la playlist")
            folder, ambiguous = pf, False
        if dry:
            R.set(key, DONE, f"Iría a {folder}")
            continue
        R.set(key, step="Limpiando y moviendo")
        try:
            dest = _finalize(p, artist, title, folder, m, clean=steps.get("nombre", True))
        except Exception as ex:
            R.set(key, ERROR, "No se pudo mover", detail=str(ex)[:160])
            continue
        if dest is None:
            R.set(key, ERROR, "Ya existe con ese nombre", detail=f"{folder}")
            continue
        if r and analyzer and (steps.get("analisis", True) or steps.get("cues", True)):
            if not steps.get("cues", True):
                # sin hot cues: no se aplican, pero se guardan aparte para ponerlos luego sin reanalizar
                r = {**r, "cues": [], "cues_auto": r.get("cues", [])}
            analyzer.store(dest, r)
            compartir_auto([str(dest)])
        if m and m.get("equivalente"):           # bajada de YouTube con aviso: queda marcada en la biblioteca
            from djhub.core import equivalentes
            equivalentes.write_mark(dest, m["equivalente"])
        R.set(key, DONE, "Lista", folder=folder, file=dest.name)
        R.done_paths.append(str(dest))
        if not artist and steps.get("nombre", True):
            om.add_review(review, {"type": "artist", "path": str(dest), "title": title,
                                   "duration": round(info["duration"]), "hint": (m or {}).get("url", ""),
                                   "playlist": (m or {}).get("playlist", "")})
            R.set(key, REVIEW, "Falta el artista")
        if ambiguous:
            om.add_review(review, {"type": "genre", "path": str(dest), "name": dest.stem, "why": why,
                                   "suggested": folder, "options": om.folder_options(),
                                   "playlist": (m or {}).get("playlist", "")})
            R.set(key, REVIEW, "Género dudoso")
    if changed:
        with META_LOCK:
            fresh = om.load_meta()
            fresh.update(changed)
            om.save_meta(fresh)


def _finalize(p: Path, artist: str, title: str, folder: str, m: dict | None, clean=True):
    src = om.convert(p) if p.suffix.lower() in om.CONVERT_EXT else p
    if clean:
        g = om.genre_by_folder(folder) or om.C["default_genre"]
        om.write_tags(src, artist, title, g.get("tag", ""))
        if m and m.get("artwork") and not om.has_cover(src):
            try:
                om.embed_cover(src, om.fetch(m["artwork"]))
            except Exception:
                pass
        name = om.safe_name((artist + " - " if artist else "") + title)
    else:                                        # nombre tal cual llegó (solo sin el [id] de yt-dlp)
        name = om.safe_name(re.sub(r"\s*\[[A-Za-z0-9_-]{6,20}\]$", "", src.stem)) or src.stem
    dest_dir = om.C["root"] / folder
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / (name + src.suffix.lower())
    if dest.exists():
        return None
    shutil.move(str(src), str(dest))
    return dest


def apply_youtube(R: Run, answers: list, analyze=True):
    """Respuestas de la revisión para canciones sin equivalente: [{key, yt_id|None}]."""
    if not om.C:
        om.setup()
    review = om.load_review()
    items = {i["key"]: i for i in review}
    meta = om.load_meta()
    picks = []
    for a in answers:
        it = items.get(a.get("key"))
        if not it:
            continue
        review.remove(it)
        if a.get("yt_id"):
            sc = {"id": it["sc_id"], "artist": it["artist"], "artist_is_publisher": True, "title": it["title"],
                  "duration": it["duration"], "artwork": meta.get(it["sc_id"], {}).get("artwork", ""), "url": it["url"]}
            picks.append((sc, a["yt_id"]))
            R.add(it["sc_id"], it["artist"], it["title"], source="YouTube", playlist=it.get("playlist") or "Revisión")
    om.save_review(review)
    if not picks:
        R.phase, R.finished = "Terminado", time.time()
        return R
    R.phase = "Descargando de YouTube"
    for sc, _ in picks:
        R.set(sc["id"], WORKING, "Descargando de YouTube")
    got = set(om.download_equivalents(picks))
    for sc, y in picks:
        if y not in got:
            R.set(sc["id"], ERROR, "Falló la descarga")
    return run(R, "", analyze)  # organiza lo descargado


def vdj_stage(R: Run, cues: bool = True, target: str | None = None):
    """Lleva lo nuevo al programa DJ elegido: VirtualDJ (database.xml) o rekordbox (XML)."""
    from djhub import exporters
    target = target or exporters.target(om.C["raw"])
    if target == "virtualdj":
        exporters.exportar_listas(om.C["raw"], log=om.say)    # no toca database.xml: va aunque VirtualDJ esté abierto y sin canciones nuevas
    if not any(t["status"] in (DONE, REVIEW) for t in R.tracks.values()):
        return
    if target == "rekordbox":
        R.phase = "Exportando a rekordbox"
        exporters.export_rekordbox(om.C["raw"], log=om.say, nota=R.note)
        R.note("Lista para rekordbox: recarga «rekordbox xml» e impórtala.")
        return
    an = om.C["raw"].get("analyzer") or {}
    from djhub.analyzer import vdj as _vdj
    if target != "virtualdj" or not _vdj.database_for(om.C["root"], an.get("virtualdj_db", "")):
        return
    from djhub.analyzer import library, vdj
    if vdj.virtualdj_running():
        R.note("VirtualDJ está abierto: ciérralo y vuelve a procesar.")
        return
    R.phase = "Escribiendo en VirtualDJ"
    library.main(["--solo-escribir"] + ([] if cues else ["--sin-cues"]))


# --------------------------------------------------------------------- todo
STEPS = ("analisis", "cues", "genero", "nombre", "exportar")


def run(R: Run, source="", analyze=True, dry=False, steps: dict | None = None, dest: str = "", pname: str = ""):
    """Ejecuta el flujo completo. `source`: un link, varios (lista o texto) o vacío = solo la bandeja.
    Lo que no baja de SoundCloud se busca en YouTube (`youtube_stage`): se baja, queda por confirmar en
    Equivalentes, espera Reintentar o, si no aparece, va a Faltantes. Lo bloqueado en tu país (o que solo bajó un
    preview) no se busca: espera la VPN (`equivalentes.esperan_vpn`).
    `dest`: carpeta elegida para todo lo de este proceso (vacío = automática por género).
    `dest` y `pname` también pueden ser un dict {link: valor} cuando los links vienen de playlists distintas."""
    from djhub.core import links
    if not om.C:
        om.setup()
    sources = links.split_links(source) if isinstance(source, str) else [links.clean_url(s) for s in source]
    R.source = ", ".join(sources) if sources else (R.source or "")
    review = om.load_review()
    analyzer, sessions, yt_thread = None, [], None
    try:
        steps = {k: True for k in STEPS} | (steps or {})
        if not analyze:
            steps["analisis"] = steps["genero"] = False
        from djhub.core import componentes
        if (steps["analisis"] or steps["cues"] or steps["genero"]) and not dry and not componentes.instalado("analisis"):
            steps["analisis"] = steps["cues"] = steps["genero"] = False   # sin el componente se descarga y organiza igual
            R.note("Se descargó sin analizar: falta «Analizar canciones nuevas».")
        if (steps["analisis"] or steps["cues"] or steps["genero"]) and not dry:   # todo sale del mismo análisis
            from djhub.analyzer.track import Analyzer
            analyzer = Analyzer(log=om.say)
            threading.Thread(target=analyzer.load_genre, daemon=True).start()   # carga el modelo mientras descarga
        for src in sources:
            if R.cancel:
                break
            s = download_stage(R, src, dest.get(src, "") if isinstance(dest, dict) else dest,
                               pname.get(src, "") if isinstance(pname, dict) else pname)
            if s:
                sessions.append(s)
        om.save_review(review)
        if R.cancel:
            raise _Cancel()
        # restos de una descarga cortada (.part, archivos de 0 bytes): antes frenaban esta playlist y todas
        # las siguientes de la cola con el mismo error; aquí ya no hay descargas corriendo, así que se apartan
        stale = om.in_progress(om.C["inbox"], wait=False)
        for name in stale:
            f = om.C["inbox"] / name
            if f.exists() and not dry:
                om.trash_file(f)
        if stale:
            R.note(f"{len(stale)} {'descarga incompleta movida' if len(stale) == 1 else 'descargas incompletas movidas'} a _papelera.")
        if dry:
            from djhub.core import missing
            for s in sessions:
                for sc in s.get("failed", []):
                    missing.add([sc], sc.get("playlist", ""), sc.get("playlist_folder", ""))
        else:
            youtube_stage(R, sessions, review)
            om.save_review(review)
            if R.cancel:
                raise _Cancel()
        organize_stage(R, review, analyzer, dry, steps, dest)
        if R.cancel:
            raise _Cancel()
        if not dry:
            om.save_review(review)
            om.collection_index()
            for s in sessions:
                shutil.rmtree(om.C["work"] / om.safe_name(s["name"]), ignore_errors=True)
            if steps["exportar"]:
                vdj_stage(R)
        R.phase = "Terminado"
    except _Cancel:
        R.phase = "Cancelado"
        om.save_review(review)
    except SystemExit as e:
        R.error = str(e.code) if isinstance(e.code, str) else "El proceso se detuvo"
        R.phase = "Error"
    except Exception as e:
        R.error = f"{type(e).__name__}: {e}"
        R.phase = "Error"
    finally:
        if analyzer:
            analyzer.close()
        R.finished = time.time()
        notify_done(R)
    return R


class _Cancel(Exception):
    pass


def cancel(R: Run | None):
    """Cancela lo que esté corriendo: corta las descargas en curso; lo ya organizado se queda."""
    if R and not R.finished:
        R.cancel = True
        R.phase = "Cancelando…"
        om.kill_downloads()


def _safe(R: Run, fn, *args):
    try:
        fn(*args)
    except Exception as e:  # noqa: BLE001
        R.note(f"YouTube: {type(e).__name__}: {e}")


def clear_queue(R: Run | None, keys: list[str] | None = None, trash_files=True) -> int:
    """Quita de la cola las canciones con error o pendientes (y su duda de YouTube). Los archivos
    que quedaron en la bandeja (previews, conflictos) van a _papelera."""
    n = 0
    review = om.load_review()
    if R:
        with R.lock:
            sel = [k for k in R.order if (keys is None and R.tracks[k]["status"] in (ERROR, PENDING, REVIEW, SKIPPED))
                   or (keys is not None and k in keys)]
            for k in sel:
                t = R.tracks.pop(k)
                R.order.remove(k)
                n += 1
                f = om.C["inbox"] / t["file"] if t.get("file") else None
                if trash_files and f and f.exists() and t["status"] != DONE:
                    om.trash_file(f)
                review = [i for i in review if i.get("sc_id") != k]
    if keys:
        review = [i for i in review if i.get("key") not in keys]
    elif keys is None:
        review = [i for i in review if i.get("type") != "yt"]
        if trash_files:            # previews de 30 s que se quedaron en la bandeja y salen como error cada vez
            for f in om.audio_files(om.C["inbox"]):
                if om.read_info(f)["duration"] < om.C["cfg"]["min_duration_s"]:
                    om.trash_file(f)
                    n += 1
    om.save_review(review)
    return n


def notify_done(R: Run):
    """Notificación del sistema al terminar (Windows: globo de la bandeja; macOS: osascript)."""
    if not om.C.get("raw", {}).get("notifications", True) or not R.tracks:
        return
    c = R.snapshot()["counts"]
    msg = f"{c.get(DONE, 0)} listas" + (f", {c[REVIEW]} por revisar" if c.get(REVIEW) else "") + \
          (f", {c[ERROR]} con error" if c.get(ERROR) else "")
    title = "DJ hub: " + ("se detuvo" if R.error else "terminó")
    try:
        import subprocess
        import sys
        if sys.platform.startswith("win"):
            ps = ("Add-Type -AssemblyName System.Windows.Forms; $n = New-Object System.Windows.Forms.NotifyIcon; "
                  "$n.Icon = [System.Drawing.SystemIcons]::Information; $n.Visible = $true; "
                  f"$n.ShowBalloonTip(8000, '{title}', '{msg}', 'Info'); Start-Sleep 9; $n.Dispose()")
            subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        elif sys.platform == "darwin":
            subprocess.Popen(["osascript", "-e", f'display notification "{msg}" with title "{title}"'])
        else:
            subprocess.Popen(["notify-send", title, msg])
    except Exception:
        pass
