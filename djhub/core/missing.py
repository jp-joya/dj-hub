"""Faltantes: canciones que no se pudieron bajar de SoundCloud (DRM, no disponibles en tu país...).

La descarga de una playlist ya no espera a YouTube: lo que falla se guarda aquí
(`<carpeta de trabajo>/_config/faltantes.json`) y desde la sección «Faltantes» decides cuándo buscarlas
en YouTube, eliges el candidato correcto (o pegas un link) y las descargas.
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

from djhub.core import organizer as om

LOCK = threading.RLock()
SEARCH_WORKERS = 4


def _path():
    return om.C["cfgdir"] / "faltantes.json"


def load() -> list[dict]:
    with LOCK:
        items = om.jload(_path(), [])
        _migrate_review(items)
        return items


def save(items: list[dict]):
    with LOCK:
        om.jsave(_path(), items)


def _migrate_review(items):
    """Las dudas de YouTube que quedaron en la revisión (versión anterior) pasan a Faltantes."""
    review = om.load_review()
    yt = [i for i in review if i.get("type") == "yt"]
    if not yt:
        return
    known = {i["id"] for i in items}
    for r in yt:
        if r["sc_id"] not in known:
            items.append({"id": r["sc_id"], "artist": r.get("artist", ""), "title": r["title"], "duration": r.get("duration", 0),
                          "url": r.get("url", ""), "playlist": r.get("playlist", ""), "folder": "", "added": time.time(),
                          "status": "buscada", "level": r.get("level", ""),
                          "cands": [{"yt_id": c["yt_id"], "titulo": c["titulo"], "canal": c["canal"], "dur": c["dur"],
                                     "otra_version": c.get("otra_version", False)} for c in r.get("candidatos", [])],
                          "pick": None})
    om.save_review([i for i in review if i.get("type") != "yt"])
    om.jsave(_path(), items)


def add(scs: list[dict], playlist: str = "", folder: str = "", reason: str = "") -> int:
    """Agrega canciones de SoundCloud que fallaron (metadatos de meta.json). No repite."""
    with LOCK:
        items = load()
        known = {i["id"] for i in items}
        n = 0
        for sc in scs:
            if sc["id"] in known:
                continue
            items.append({"id": sc["id"], "artist": sc.get("artist", ""), "title": sc.get("title", ""),
                          "duration": sc.get("duration") or 0, "url": sc.get("url", ""),
                          "playlist": playlist or sc.get("playlist", ""), "folder": folder or sc.get("playlist_folder", ""),
                          "added": time.time(), "status": "pendiente", "level": "", "cands": [], "pick": None,
                          "reason": reason or sc.get("reason", "")})
            n += 1
        save(items)
        return n


def remove(ids: list[str]) -> int:
    with LOCK:
        items = load()
        keep = [i for i in items if i["id"] not in set(ids)]
        save(keep)
        return len(items) - len(keep)


def set_pick(item_id: str, yt: str | None):
    with LOCK:
        items = load()
        for i in items:
            if i["id"] == item_id:
                i["pick"] = yt
        save(items)


def _update(item_id: str, **kw):
    with LOCK:
        items = load()
        for i in items:
            if i["id"] == item_id:
                i.update(kw)
        save(items)


def search(R, ids: list[str] | None = None):
    """Busca en YouTube (en paralelo). Lo exacto queda preseleccionado; lo demás, para que elijas."""
    from djhub.core import pipeline, youtube
    items = [i for i in load() if (ids is None and i["status"] in ("pendiente", "error")) or (ids and i["id"] in ids)]
    accept = om.C["cfg"].get("yt_other_version") == "accept"
    log = []
    for i in items:
        R.add(i["id"], i["artist"], i["title"], playlist=i.get("playlist") or "Faltantes", stage="youtube")
    R.phase = "Buscando en YouTube"

    def one(i):
        if R.cancel:
            return
        R.set(i["id"], pipeline.WORKING, "Buscando en YouTube")
        _update(i["id"], status="buscando")
        try:
            sc = {"id": i["id"], "artist": i["artist"], "title": i["title"], "duration": i["duration"], "url": i["url"]}
            r = youtube.search(sc, accept, log=log, cancel=lambda: R.cancel)
            if R.cancel:
                _update(i["id"], status="pendiente")
                R.set(i["id"], pipeline.SKIPPED, "Cancelada")
                return
        except Exception as e:  # noqa: BLE001
            _update(i["id"], status="error")
            R.set(i["id"], pipeline.ERROR, "Error al buscar", detail=str(e)[:160])
            return
        cands = [{"yt_id": c["yt_id"], "titulo": c["titulo"], "canal": c["canal"], "dur": c["dur"],
                  "otra_version": not c["exact"]} for c in r["cands"][:5]]
        pick = r["pick"] or (cands[0]["yt_id"] if r["level"] in ("aproximada", "otra_version") and cands else None)
        _update(i["id"], status="buscada", level=r["level"], cands=cands, pick=pick)
        msg = {"exacta": "Encontrada", "probable": "Encontrada (parecida)", "otra_version": "Otra versión",
               "aproximada": "Posible: confírmala", "dudosa": "Dudosa: elige", "ninguna": "No apareció"}[r["level"]]
        R.set(i["id"], pipeline.DONE if r["level"] in ("exacta", "probable") else pipeline.REVIEW, msg)

    with ThreadPoolExecutor(max_workers=SEARCH_WORKERS) as ex:
        list(ex.map(one, items))
    om.jsave(om.C["cfgdir"] / "youtube_log.json", log)
    R.phase = "Cancelado" if R.cancel else "Terminado"
    R.finished = time.time()


def download(R, ids: list[str], steps: dict | None = None):
    """Descarga de YouTube las elegidas y las pasa por el flujo (análisis, nombre, carpeta)."""
    from djhub.core import pipeline
    items = [i for i in load() if i["id"] in set(ids) and i.get("pick")]
    if not items:
        R.phase, R.finished = "Nada que descargar", time.time()
        return
    with pipeline.META_LOCK:
        meta = om.load_meta()
        for i in items:
            base = meta.get(i["id"], {})
            meta[i["pick"]] = {**base, "id": i["id"], "artist": i["artist"], "title": i["title"],
                               "artist_is_publisher": True, "duration": i["duration"], "url": i["url"],
                               "source": "youtube", "sc_dur": i["duration"], "playlist": i.get("playlist", ""),
                               "playlist_folder": i.get("folder", "")}
        om.save_meta(meta)
    for i in items:
        R.add(i["id"], i["artist"], i["title"], playlist=i.get("playlist") or "Faltantes", stage="youtube")
        R.set(i["id"], pipeline.WORKING, "Descargando de YouTube")
    R.phase = "Descargando de YouTube"
    archive = om.C["cfgdir"] / "descargadas_yt.txt"
    om.verify_archive(archive, [i["pick"] for i in items])
    om.download_urls(["https://www.youtube.com/watch?v=" + i["pick"] for i in items], archive, cancel=lambda: R.cancel)
    got = om.archived_ids(archive)
    ok = [i["id"] for i in items if i["pick"] in got]
    for i in items:
        if i["pick"] not in got:
            R.set(i["id"], pipeline.ERROR, "Falló la descarga de YouTube")
            _update(i["id"], status="error")
    remove(ok)
    if not R.cancel:
        pipeline.run(R, "", steps=steps)        # organiza lo que llegó a la bandeja


def claude_prompt(ids: list[str] | None = None) -> str:
    from djhub.core import youtube
    items = [i for i in load() if ids is None or i["id"] in ids]
    return youtube.claude_prompt(items) if items else ""


# ------------------------------------------------------------- listas en TXT
def line(item: dict) -> str:
    """'Artista - Título' limpio, sin numeración ni nada más (formato que entienden TuneMyMusic y similares)."""
    artist = om.fix_artist(item.get("artist", ""))
    title = om.clean_junk(item.get("title", ""))
    if " - " in title:
        artist, title = om.strip_artist_prefix(artist, title)
        if " - " in title:                       # el título ya trae 'Artista - Tema'
            artist, title = [x.strip() for x in title.split(" - ", 1)]
    text = f"{artist} - {title}" if artist else title
    return " ".join(text.split())


def playlists_text() -> dict[str, str]:
    """{playlist: contenido del txt}, una canción por línea y sin repetidas."""
    groups: dict[str, list[str]] = {}
    for i in load():
        rows = groups.setdefault(i.get("playlist") or "Sin playlist", [])
        text = line(i)
        if text and text not in rows:
            rows.append(text)
    return {k: "\n".join(v) + "\n" for k, v in groups.items()}


def export_txt() -> list:
    """Un .txt por playlist en <carpeta de trabajo>/_export/faltantes/. Devuelve las rutas."""
    folder = om.C["export"] / "faltantes"
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for name, text in playlists_text().items():
        p = folder / ((om.safe_name(name) or "playlist") + ".txt")
        p.write_text(text, "utf-8", newline="\r\n")
        out.append(p)
    return out
