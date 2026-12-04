"""Equivalentes de YouTube: lo que se baja de YouTube cuando SoundCloud no deja, y cómo se confirma.

- Un equivalente que no es «exacta» se baja con **marca**: en `analisis.json`, la entrada de la canción
  lleva `equivalente: {yt_id, sc_artist, sc_title, sc_dur, nivel, motivo, sc_id, sc_url, playlist}`.
  La marca sobrevive al reanálisis (library.py) y se muestra en la Biblioteca.
- Lo que queda debajo del umbral (`yt_umbral`) no se baja: va a la revisión (`type: "yt"`) con candidatos.
- Acciones para la interfaz (sin endpoints): `pendientes_equivalentes`, `confirmar_pendiente`,
  `rechazar_pendiente`, `confirmar_bajada` y `rechazar_bajada`.
"""
from __future__ import annotations

import os
import json
import threading
from pathlib import Path

from djhub.core import organizer as om


def mark_for(sc: dict, r: dict) -> dict | None:
    """Marca para el equivalente elegido por `youtube.search` (resultado `r`). None si no hace falta
    (exacta, o no hay pick)."""
    if not r.get("pick") or r.get("level") == "exacta":
        return None
    c = next((x for x in r.get("cands", []) if x["yt_id"] == r["pick"]), None) or {}
    why = [f"puntaje {r.get('score')}"]
    if c.get("diff") is not None:
        why.append(f"duración distinta en {c['diff']:.0f} s" if c["diff"] > 3 else "duración casi igual")
    if c and not c.get("artist_ok"):
        why.append("artista no confirmado")
    if c and not c.get("ver_ok"):
        why.append("versión no confirmada")
    return {"yt_id": r["pick"], "sc_artist": sc.get("artist", ""), "sc_title": sc.get("title", ""),
            "sc_dur": sc.get("duration") or 0, "nivel": r.get("level", ""), "motivo": ", ".join(why),
            "sc_id": sc.get("id", ""), "sc_url": sc.get("url", ""), "playlist": sc.get("playlist", "")}


def write_mark(path, eq: dict):
    """Pone la marca en la entrada de la caché de esa ruta (la crea mínima si no hay análisis)."""
    from djhub.analyzer import cache

    def fn(c):
        key = str(path)
        k = next((k for k in c if os.path.normcase(k) == os.path.normcase(key)), key)
        c.setdefault(k, {})["equivalente"] = eq
    cache.update(fn)


def _marked() -> dict[str, dict]:
    from djhub.analyzer import cache
    return {k: v["equivalente"] for k, v in cache.load().items() if v.get("equivalente") and Path(k).exists()}


def pendientes_equivalentes() -> dict:
    """-> {por_confirmar: [...], bajadas: [...]}.
    por_confirmar: revisiones `yt` (key, sc_id, artist, title, duration, level, playlist, yt_id = primer candidato,
    candidatos). bajadas: archivos con marca (path, name, + campos de la marca)."""
    por = []
    for i in om.load_review():
        if i.get("type") != "yt":
            continue
        cands = i.get("candidatos") or []
        por.append({"key": i["key"], "sc_id": i["sc_id"], "artist": i.get("artist", ""), "title": i["title"],
                    "duration": i.get("duration", 0), "level": i.get("level", ""), "playlist": i.get("playlist", ""),
                    "yt_id": cands[0]["yt_id"] if cands else None, "candidatos": cands})
    bajadas = [{"path": k, "name": Path(k).stem, **eq} for k, eq in _marked().items()]
    return {"por_confirmar": por, "bajadas": bajadas}


def confirmar_pendiente(R, key: str, yt_id: str | None = None):
    """Baja el candidato (`yt_id`, o el primero) de una revisión pendiente. `R` es un pipeline.Run."""
    from djhub.core import pipeline
    it = next((i for i in om.load_review() if i.get("type") == "yt" and i["key"] == key), None)
    if not it:
        return None
    yt = yt_id or ((it.get("candidatos") or [{}])[0].get("yt_id"))
    if not yt:
        return None
    return pipeline.apply_youtube(R, [{"key": key, "yt_id": yt}])


def rechazar_pendiente(key: str) -> bool:
    """Descarta el candidato: la canción pasa a Faltantes (pendiente, para buscarla a mano)."""
    from djhub.core import missing
    review = om.load_review()
    it = next((i for i in review if i.get("type") == "yt" and i["key"] == key), None)
    if not it:
        return False
    om.save_review([i for i in review if i is not it])
    missing.add([{"id": it["sc_id"], "artist": it.get("artist", ""), "title": it["title"],
                  "duration": it.get("duration", 0), "url": it.get("url", ""), "playlist": it.get("playlist", "")}],
                reason="equivalente rechazado")
    return True


def confirmar_bajada(path: str) -> bool:
    """Quita la marca: la persona dio por buena la canción bajada de YouTube."""
    from djhub.analyzer import cache

    def fn(c):
        k = next((k for k in c if os.path.normcase(k) == os.path.normcase(str(path))), None)
        return bool(k) and c[k].pop("equivalente", None) is not None
    return cache.update(fn)


def rechazar_bajada(path: str) -> bool:
    """El archivo va a `_papelera/` (con Deshacer, como Eliminar en la Biblioteca) y la canción a Faltantes."""
    from djhub.analyzer import cache
    from djhub.core import catalog, missing
    eq = next((v for k, v in _marked().items() if os.path.normcase(k) == os.path.normcase(str(path))), None)
    if not eq:
        return False
    if catalog.delete([str(path)])["deleted"] != 1:
        return False
    sc_id = eq.get("sc_id") or eq["yt_id"]
    missing.add([{"id": sc_id, "artist": eq.get("sc_artist", ""), "title": eq.get("sc_title", ""),
                  "duration": eq.get("sc_dur") or 0, "url": eq.get("sc_url", ""), "playlist": eq.get("playlist", "")}],
                reason="equivalente rechazado")
    return True


# ---------------------------------------------------------------- listas de espera
# Dos listas en `cfgdir`, con el mismo formato (el dict `sc` que usa `youtube_stage`) y las mismas operaciones:
# - `reintentar_youtube.json`: lo que no se pudo buscar o bajar de YouTube por un fallo pasajero (no respondía, red);
# - `esperan_vpn.json`: lo que SoundCloud bloqueó por país (error geo o solo un preview de 30 s), casi siempre por
#   la VPN apagada. La persona elige: reintentar en SoundCloud, buscar en YouTube o pasar a Faltantes.
# Ninguna pasa sola a Faltantes: eso es lo último.
_RLOCK = threading.Lock()
YOUTUBE, VPN = "reintentar_youtube.json", "esperan_vpn.json"


def _lista(archivo: str) -> list[dict]:
    try:
        return json.loads((om.C["cfgdir"] / archivo).read_text("utf-8"))
    except (OSError, ValueError):
        return []


def _agregar(archivo: str, scs: list[dict]):
    with _RLOCK:
        items = {i["id"]: i for i in _lista(archivo)}
        for sc in scs:
            items[sc["id"]] = sc
        om.jsave(om.C["cfgdir"] / archivo, list(items.values()))


def _tomar(archivo: str) -> list[dict]:
    """Saca toda la lista (el reintento vuelve a dejar aquí lo que siga fallando)."""
    with _RLOCK:
        items = _lista(archivo)
        om.jsave(om.C["cfgdir"] / archivo, [])
        return items


def _a_faltantes(archivo: str) -> int:
    from djhub.core import missing
    items = _tomar(archivo)
    for sc in items:
        missing.add([sc], sc.get("playlist", ""), sc.get("playlist_folder", ""))
    return len(items)


def reintentos() -> list[dict]:
    return _lista(YOUTUBE)


def agregar_reintentos(scs: list[dict]):
    _agregar(YOUTUBE, scs)


def tomar_reintentos() -> list[dict]:
    return _tomar(YOUTUBE)


def reintentos_a_faltantes() -> int:
    return _a_faltantes(YOUTUBE)


def esperan_vpn() -> list[dict]:
    return _lista(VPN)


def agregar_esperan_vpn(scs: list[dict]):
    _agregar(VPN, scs)


def tomar_esperan_vpn() -> list[dict]:
    return _tomar(VPN)


def esperan_vpn_a_faltantes() -> int:
    return _a_faltantes(VPN)
