"""Faltantes: canciones que no se pudieron bajar de SoundCloud (DRM, no disponibles en tu país...).

La descarga de una playlist ya no espera a YouTube: lo que falla se guarda aquí
(`<carpeta de trabajo>/_config/faltantes.json`) y desde la sección «Faltantes» decides cuándo buscarlas
en YouTube, eliges el candidato correcto (o pegas un link) y las descargas.
"""
from __future__ import annotations

import threading
from pathlib import Path
import time
from concurrent.futures import ThreadPoolExecutor

from djhub.core import organizer as om

LOCK = threading.RLock()
SEARCH_WORKERS = 4


def _path():
    return om.C["cfgdir"] / "faltantes.json"


def load() -> list[dict]:
    with LOCK:
        return om.jload(_path(), [])


def save(items: list[dict]):
    with LOCK:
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
    from djhub.core import equivalentes, pipeline, youtube
    items = [i for i in load() if (ids is None and i["status"] in ("pendiente", "error")) or (ids and i["id"] in ids)]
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
            sc = {"id": i["id"], "artist": i["artist"], "title": i["title"], "duration": i["duration"], "url": i["url"],
                  "playlist": i.get("playlist", "")}
            r = youtube.search(sc, log=log, cancel=lambda: R.cancel)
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
        _update(i["id"], status="buscada", level=r["level"], cands=cands, pick=pick,
                equiv=equivalentes.mark_for(sc, r))
        msg = {"exacta": "Encontrada", "probable": "Encontrada (parecida)", "otra_version": "Otra versión",
               "aproximada": "Por confirmar", "dudosa": "Por confirmar", "ninguna": "No apareció"}[r["level"]]
        R.set(i["id"], pipeline.DONE if r["pick"] else pipeline.REVIEW, msg)

    if items and not youtube.alcanzable():    # sin YouTube no se espera canción por canción
        for i in items:
            _update(i["id"], status="error")
            R.set(i["id"], pipeline.ERROR, "YouTube no responde")
        R.note("YouTube no responde: apaga la VPN y reintenta.")
    else:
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
            eq = i.get("equiv") if (i.get("equiv") or {}).get("yt_id") == i["pick"] else None   # elegido a mano: sin marca
            meta[i["pick"]] = {**base, **({"equivalente": eq} if eq else {}), "id": i["id"], "artist": i["artist"], "title": i["title"],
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
            R.set(i["id"], pipeline.ERROR, "Falló la descarga")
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


def read_txt(path) -> list[dict]:
    """Lee un TXT de «Artista - Título» (uno por línea) -> [{artist, title}].
    Ignora vacías, comentarios (#), encabezados sin « - » y la numeración al inicio («1. », «02) », «3 - »)."""
    import re
    out = []
    for raw in Path(path).read_text("utf-8-sig", errors="replace").splitlines():
        ln = " ".join(om.asciify(raw).split())
        if not ln or ln.startswith("#"):
            continue
        ln = re.sub(r"^\d+\s*[.)]\s+", "", ln)
        if ln.count(" - ") >= 2:
            ln = re.sub(r"^\d+\s+-\s+", "", ln)
        if " - " not in ln:
            continue
        artist, title = [x.strip() for x in ln.split(" - ", 1)]
        if artist and title:
            out.append({"artist": artist, "title": title})
    return out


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
