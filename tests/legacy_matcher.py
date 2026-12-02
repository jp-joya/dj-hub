"""Copia del matching de YouTube anterior (organizar_musica.py), solo para demostrar en
las pruebas que estos casos fallaban antes del arreglo. No lo usa la app."""
from djhub.core import organizer as om

BLOCK_WORDS = ["sped up", "speed up", "slowed", "reverb", "nightcore", "pitched", "8d audio", "bass boosted",
               "karaoke", "cover", "mashup", "tutorial", "reaction", "full album", "dj set", "podcast",
               "1 hour", "live at", "remake"]


def score_candidate(sc, c, tol=3):
    title_l = (c.get("title") or "").casefold()
    sc_l = sc["title"].casefold()
    for bw in BLOCK_WORDS:
        if bw in title_l and bw not in sc_l:
            return None
    if "remix" in title_l and "remix" not in sc_l:
        return None
    core, _ = om.split_title(sc["title"])
    if core not in om.norm(c.get("title") or ""):
        return None
    ch = c.get("channel") or c.get("uploader") or ""
    s, a = 3.0, om.norm(sc.get("artist", ""))
    artist_ok = bool(a) and (a in om.norm(c.get("title") or "") or a in om.norm(ch))
    s += 2 if artist_ok else 0
    s += 2 if ch.lower().endswith("- topic") else 0
    diff, exact = None, False
    if sc.get("duration") and c.get("duration"):
        diff = abs(sc["duration"] - c["duration"])
        exact = diff <= tol
        s += 3 if exact else -min(diff / 10, 3)
    return {"yt_id": c["id"], "score": s, "diff": diff, "exact": exact, "artist_ok": artist_ok}


def search(sc, results, maxd=120):
    cands = [x for x in (score_candidate(sc, c) for c in results) if x]
    cands.sort(key=lambda x: x["score"], reverse=True)
    best = cands[0] if cands else None
    if best and best["exact"] and best["artist_ok"]:
        level = "exacta"
    elif best and best["artist_ok"] and best["diff"] is not None and best["diff"] <= maxd:
        level = "otra_version"
    elif best:
        level = "dudosa"
    else:
        level = "ninguna"
    return {"pick": best["yt_id"] if level == "exacta" else None, "level": level}
