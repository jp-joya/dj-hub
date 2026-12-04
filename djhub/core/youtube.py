"""Busca en YouTube el equivalente de una canción que no se pudo bajar de SoundCloud.

Por qué fallaba antes (diagnóstico, ver docs/TECHNICAL.md):
1. El título de SoundCloud se comparaba sin limpiar ("{RFD004}", "[Free Download]") y
   como subcadena exacta: "GIØ x HUMAN ERROR" no coincide con "GIO & HUMAN ERROR",
   y "Vukomire - DAMN!" no está dentro del título "DAMN!" de un canal "Vukomire - Topic".
2. El "artista" de las canciones protegidas suele ser quien la subió (un sello o un canal
   de reposts). Si no aparecía en YouTube, el match nunca pasaba de "dudoso".
3. Las protegidas casi nunca traen duración en el listado, y sin duración no había forma
   de llegar a "exacta" ni a "otra versión": todo iba a revisión.

Ahora se compara por palabras normalizadas, el artista sale del propio título cuando
viene como "Artista - Título", el canal "- Topic" cuenta como artista y la duración
suma cuando existe pero no es obligatoria si título, versión y artista coinciden.
"""
from __future__ import annotations

import difflib
import json
import re
import threading
import time
import unicodedata

from djhub.core import organizer as om

FOLD = str.maketrans({"ø": "o", "Ø": "O", "æ": "ae", "Æ": "AE", "œ": "oe", "Œ": "OE", "ß": "ss", "đ": "d",
                      "ł": "l", "Ł": "L", "þ": "th", "$": "s", "’": "'", "‘": "'"})
ARTIST_SEP = re.compile(r"\s*(?:,|，|、|;|&|＆|\+|/|\bfeat\.?|\bft\.?|\bfeaturing\b|\bx\b|\bvs\.?|\band\b|\bwith\b|\by\b)\s*", re.I)
BRACKETS = re.compile(r"[\(\[\{]([^)\]\}]*)[\)\]\}]")
# palabras que cambian la versión: si YouTube las tiene y SoundCloud no, es otra canción
HARD_VERSION = {"remix", "rmx", "bootleg", "vip", "flip", "rework", "refix", "mashup", "cover", "live", "acoustic",
                "instrumental", "acapella", "remake", "sped", "slowed", "nightcore", "reverb", "karaoke", "8d"}
# palabras de versión "blandas": su ausencia no descarta (Extended vs Radio = otra duración)
SOFT_VERSION = {"extended", "radio", "original", "club", "mix", "edit", "version", "remaster", "remastered", "dub"}
NOISE = {"official", "audio", "video", "hd", "hq", "lyrics", "lyric", "free", "download", "dl", "premiere",
         "out", "now", "visualizer", "clip", "videoclip", "full", "track", "new", "exclusive", "4k"}
# "music" no es ruido: puede ser parte del título ("Music Is The Answer"); "(Official Music Video)" ya lo
# quita clean_junk entre paréntesis.
BLOCK = ["full album", "dj set", "podcast", "1 hour", "live at", "tutorial", "reaction", "bass boosted", "8d audio"]


class SearchError(Exception):
    """La búsqueda no se pudo hacer (red, yt-dlp o YouTube Music fallaron). No es lo mismo que «no existe»."""


def fold(s: str) -> str:
    s = om.asciify(s or "").translate(FOLD)
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c)).casefold()


def words(s: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", fold(s))


def artist_list(s: str) -> list[list[str]]:
    """'GIØ x HUMAN ERROR' -> [['gio'], ['human', 'error']]"""
    return [w for w in (words(x) for x in ARTIST_SEP.split(s or "")) if w]


def channel_name(c: dict) -> str:
    ch = c.get("channel") or c.get("uploader") or ""
    return re.sub(r"\s*(-\s*topic|vevo|official)\s*$", "", ch, flags=re.I).strip()


def parse_sc(sc: dict) -> dict:
    """Separa artista(s), título base y palabras de versión de la canción de SoundCloud."""
    title = om.clean_junk(sc.get("title") or "")
    strong, weak = [], artist_list(sc.get("artist", ""))
    title = re.sub(r"\s+[–—]\s+", " - ", title)          # guion largo "Astrix – Deep Jungle Walk"
    if " - " in title:
        left, title = [x.strip() for x in title.split(" - ", 1)]
        strong = artist_list(left)
    if sc.get("artist_is_publisher"):
        strong += weak
        weak = []
    ver_text = " ".join(BRACKETS.findall(title))
    core = BRACKETS.sub(" ", title)
    core_w = [w for w in words(core) if w not in NOISE]
    ver_w = {w for w in words(ver_text) if w not in NOISE}
    ver_w |= {w for w in core_w if w in HARD_VERSION}            # "HUNG UP - Trance remix"
    remixers = [w for w in words(ver_text) if w not in HARD_VERSION | SOFT_VERSION | NOISE]
    return {"core": core_w, "ver": ver_w, "strong": strong, "weak": weak, "remixers": remixers,
            "query_title": title, "duration": sc.get("duration") or 0}


def _has(seq: list[str], hay: set[str]) -> bool:
    return bool(seq) and all(w in hay for w in seq)


def _close(a: str, b: str) -> bool:
    """'tribe' ~ 'tribu', 'astrix' ~ 'astrixofficial' (palabras parecidas, para el intento abierto)."""
    if len(a) < 4 or len(b) < 4:
        return a == b
    return a in b or b in a or difflib.SequenceMatcher(None, a, b).ratio() >= 0.8


def _fuzzy_has(seq: list[str], hay: set[str]) -> bool:
    return bool(seq) and all(any(_close(w, h) for h in hay) for w in seq)


def evaluate(P: dict, c: dict, rank: int = 0, tol: float = 3, relax: int = 0, max_len: float = 0):
    """Puntúa un resultado de YouTube. -> (resultado | None, motivo del descarte).
    relax 0 = estricto, 1 = la versión y el artista pesan menos, 2 = abierto (palabras parecidas).
    max_len: sin duración de SoundCloud, lo que dura más que esto (s) es «largo»: resta y no baja solo."""
    raw = c.get("title") or ""
    low = fold(raw)
    if any(b in low for b in BLOCK):
        return None, "es un set/podcast/reacción"
    title_w = set(words(om.clean_junk(raw)))
    ch = channel_name(c)
    all_w = title_w | set(words(ch))
    core = P["core"] or []
    if relax >= 2:
        hit = sum(1 for w in core if any(_close(w, h) for h in title_w))
    else:
        hit = sum(1 for w in core if w in title_w)
    cov = hit / len(core) if core else 0
    need = (1.0 if len(core) <= 3 else 0.8) if relax < 2 else (0.75 if len(core) > 1 else 1.0)
    if cov < need:
        return None, f"título distinto ({hit}/{len(core)} palabras)"
    sc_all = set(core) | P["ver"] | {w for a in P["strong"] + P["weak"] for w in a}
    extra = {w for w in title_w if w in HARD_VERSION} - sc_all
    if extra:
        return None, "otra versión: " + ", ".join(sorted(extra))
    hard_ver = {w for w in P["ver"] if w not in SOFT_VERSION}
    ver_ok = all(w in all_w for w in hard_ver)
    has = _fuzzy_has if relax >= 2 else _has
    strong_ok = any(has(a, all_w) for a in P["strong"])
    weak_ok = any(has(a, all_w) for a in P["weak"])
    artist_ok = strong_ok or (not P["strong"] and weak_ok)
    topic = bool(c.get("topic")) or (c.get("channel") or c.get("uploader") or "").lower().endswith("- topic")
    diff = exact = None
    if P["duration"] and c.get("duration"):
        diff = abs(P["duration"] - c["duration"])
        exact = diff <= tol
    s = 4 * cov + (3 if artist_ok else 0) + (2 if ver_ok else -2) + (1 if topic else 0) + max(0, 1 - rank * 0.2)
    if diff is not None:
        s += 3 if exact else -min(diff / 10, 3)
    long_ = bool(max_len and not P["duration"] and (c.get("duration") or 0) > max_len)
    if long_:
        s -= 3
    return {"yt_id": c.get("id"), "titulo": raw, "canal": c.get("channel") or c.get("uploader") or "",
            "dur": c.get("duration"), "score": round(s, 2), "diff": diff, "exact": bool(exact),
            "artist_ok": artist_ok, "ver_ok": ver_ok, "cov": round(cov, 2), "rank": rank, "relax": relax,
            "topic": topic, "album": c.get("album") or "", "fuente": c.get("fuente") or "",
            "largo": long_}, ""


def score(P: dict, c: dict, rank: int = 0, tol: float = 3, relax: int = 0, max_len: float = 0):
    return evaluate(P, c, rank, tol, relax, max_len)[0]


def level(P: dict, best: dict | None, max_diff: float) -> str:
    """exacta (se baja sola) | probable (se baja sola, se avisa) | otra_version | aproximada (a revisión,
    preseleccionada) | dudosa | ninguna"""
    if not best:
        return "ninguna"
    if best.get("largo"):
        return "dudosa"      # versión larga (p. ej. 10 min) sin duración de SoundCloud: nunca baja sola
    relax = best.get("relax", 0)
    full = best["cov"] >= 1.0 or (best["cov"] >= 0.8 and len(P["core"]) > 3)
    if relax == 0:
        if full and best["ver_ok"] and best["artist_ok"]:
            if best["exact"] or best["diff"] is None:
                return "exacta"
            if best["diff"] <= max_diff:
                return "otra_version"
        if full and best["ver_ok"] and not P["strong"] and not P["weak"] and best["exact"]:
            return "exacta"
        return "dudosa"
    if relax == 1:
        # título completo y duración casi igual: aunque el artista o la versión no se lean igual
        if full and best["diff"] is not None and best["diff"] <= 5 and (best["artist_ok"] or best["ver_ok"]):
            return "probable"
        if full and best["artist_ok"] and best["ver_ok"] and best["diff"] is not None and best["diff"] <= max_diff:
            return "otra_version"
        return "dudosa"
    if best["artist_ok"] and (best["diff"] is None or best["diff"] <= max_diff):
        return "aproximada"      # va a revisión con este candidato preseleccionado
    return "dudosa"


def queries(P: dict, relax: int = 0) -> list[str]:
    art = " ".join(" ".join(a) for a in P["strong"][:2])
    if relax == 0:
        q = [f"{art} {P['query_title']}".strip(), P["query_title"]]
    elif relax == 1:
        q = [f"{art} {' '.join(P['core'])}".strip(), " ".join(P["core"] + sorted(P["remixers"]))]
    else:
        weak = " ".join(" ".join(a) for a in P["weak"][:1])
        q = [" ".join(P["core"]), f"{' '.join(P['core'])} {weak}".strip()]
    return list(dict.fromkeys(x for x in q if x))


def alcanzable(timeout: float = 5) -> bool:
    """¿Responde YouTube desde este PC? Con algunas VPN o redes no responde y cada búsqueda esperaba hasta agotar
    el tiempo: se prueba una vez antes de buscar una tanda."""
    import urllib.request
    for url in ("https://music.youtube.com/", "https://www.youtube.com/"):
        try:
            req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=timeout):
                return True
        except Exception:  # noqa: BLE001  (sin red, reset, tiempo agotado)
            continue
    return False


def ytsearch(q: str, n: int) -> list[dict]:
    r = om.run_tracked(om.ytdlp_cmd() + [f"ytsearch{n}:{q}", "--flat-playlist", "--dump-json", "--no-warnings",
                                         "--socket-timeout", "10", "--retries", "1", "--extractor-retries", "1"],
                       timeout=SEARCH_TIMEOUT_S)
    out = []
    for ln in r.stdout.splitlines():
        try:
            out.append(json.loads(ln))
        except ValueError:
            pass
    if r.returncode != 0 and not out:
        raise SearchError("yt-dlp falló: " + ((r.stderr or "").strip().splitlines() or [f"código {r.returncode}"])[-1][:160])
    return out


def _ytm_candidate(x: dict, song: bool) -> dict | None:
    if not x.get("videoId"):
        return None
    artists = ", ".join(a.get("name", "") for a in (x.get("artists") or []) if a.get("name"))
    return {"id": x["videoId"], "title": x.get("title") or "", "channel": artists or None,
            "duration": x.get("duration_seconds"), "topic": song, "album": (x.get("album") or {}).get("name") or "",
            "fuente": "ytmusic"}


def ytmusic_search(q: str, n: int) -> list[dict]:
    """Busca en YouTube Music (sin clave). Mismo formato que `ytsearch` (id, title, channel, duration)
    más `topic` y `album`. Canciones primero; si no hay, videos."""
    for intento in range(2):          # un corte de conexión suelto se reintenta una vez, con una sesión nueva
        try:
            yt = _ytm(nueva=intento > 0)
            for flt, song in (("songs", True), ("videos", False)):
                out = [c for c in (_ytm_candidate(x, song) for x in yt.search(q, filter=flt, limit=n)) if c]
                if out:
                    return out[:n]
            return []
        except Exception as e:  # noqa: BLE001  (red, cambios de YouTube, librería ausente)
            if intento or "onnection" not in f"{type(e).__name__} {e}":
                raise SearchError(f"YouTube Music falló: {e}"[:200]) from e
            time.sleep(1)
    return []


_YTM = threading.local()
SEARCH_TIMEOUT_S = 30   # tope de una búsqueda: con YouTube bloqueado no se espera más


def _ytm(nueva: bool = False):
    """Un cliente de YouTube Music por hilo: reusa la conexión en vez de abrir una por consulta."""
    if nueva or getattr(_YTM, "c", None) is None:
        import functools
        import requests
        from ytmusicapi import YTMusic
        ses = requests.Session()        # 30 s por consulta (lo de la librería) se sentía colgado con la VPN
        ses.request = functools.partial(ses.request, timeout=(5, SEARCH_TIMEOUT_S / 2))
        _YTM.c = YTMusic(requests_session=ses)
    return _YTM.c


ATTEMPTS = ["estricto", "sin versión ni artista exacto", "abierto (palabras parecidas)"]
AUTO = {"exacta", "probable"}


def search(sc: dict, cfg: dict | None = None, searcher=ytsearch, log: list | None = None,
           cancel=lambda: False, music_searcher="auto") -> dict:
    """Intentos cada vez más abiertos hasta encontrar un equivalente. En cada intento se busca primero en
    YouTube Music (`music_searcher`) y, si no da un candidato que baje solo, también con `searcher` (yt-dlp).
    `music_searcher="auto"`: ytmusic si `searcher` es el real y la config no lo apaga (`yt_music`: false);
    None lo desactiva. Lanza SearchError si falla toda fuente que se intentó.
    Regla de bajada: `pick` es el mejor candidato si el nivel es `exacta` (o `probable`), o si su puntaje
    llega a `yt_umbral` (config; todos los candidatos ya pasaron la cobertura de título). Debajo del umbral
    no hay `pick`: la canción va a revisión con los candidatos. Sin duración de SoundCloud, un candidato de más
    de `yt_dur_max_s` (9 min) resta puntos y nunca baja solo.
    -> {sc, cands, pick, level, attempt, score}. Si `log` es una lista, agrega el detalle de cada búsqueda."""
    cfg = cfg or om.C["cfg"]
    if music_searcher == "auto":
        music_searcher = ytmusic_search if searcher is ytsearch and cfg.get("yt_music", True) else None
    P = parse_sc(sc)
    tol, maxd, n = cfg.get("yt_duration_tolerance_s", 3), cfg.get("yt_max_diff_s", 120), cfg.get("yt_candidates", 8)
    max_len = cfg.get("yt_dur_max_s", om.DEFAULTS["yt_dur_max_s"])
    results, cache, entry = {}, {}, {"sc": {k: sc.get(k) for k in ("id", "artist", "title", "duration")},
                                     "parse": {k: P[k] for k in ("core", "strong", "weak")}, "intentos": []}
    lvl, best, attempt = "ninguna", None, 0
    errors, ok_calls, caidas = [], 0, set()

    def fetch(src, fn, q):
        nonlocal ok_calls
        if src in caidas:                # una fuente que ya falló no se vuelve a esperar en cada consulta
            return []
        if (src, q) not in cache:
            try:
                cache[(src, q)] = [{**c, "fuente": src} for c in fn(q, n)]
                ok_calls += 1
            except SearchError as e:
                if cancel():             # Cancelar mata a yt-dlp: no es un fallo de búsqueda
                    return []
                errors.append(f"{src}: {e}")
                caidas.add(src)
                cache[(src, q)] = []
        return cache[(src, q)]

    def run_sources(sources, relax, cands, seen, tried):
        for src, fn in sources:
            for q in queries(P, relax):
                if cancel():
                    return
                for rank, c in enumerate(fetch(src, fn, q)):
                    if c.get("id") in seen:
                        continue
                    seen.add(c.get("id"))
                    x, why = evaluate(P, c, rank, tol, relax, max_len)
                    tried.append({"q": q, "fuente": src, "titulo": c.get("title"),
                                  "canal": c.get("channel") or c.get("uploader"), "dur": c.get("duration"),
                                  "ok": bool(x), "motivo": why or f"puntaje {x['score']}"})
                    if x:
                        cands.append(x)

    def good(cands):
        lv = level(P, max(cands, key=lambda x: x["score"]) if cands else None, maxd)
        return lv in AUTO

    for relax in range(3):
        cands, seen, tried = [], set(), []
        if music_searcher:
            run_sources([("ytmusic", music_searcher)], relax, cands, seen, tried)
        if not music_searcher or not good(cands):
            run_sources([("ytdlp", searcher)], relax, cands, seen, tried)
        cands.sort(key=lambda x: x["score"], reverse=True)
        lv = level(P, cands[0] if cands else None, maxd)
        entry["intentos"].append({"intento": ATTEMPTS[relax], "nivel": lv, "resultados": tried[:12]})
        for x in cands:
            results.setdefault(x["yt_id"], x)
        if lv in AUTO:
            lvl, best, attempt = lv, cands[0], relax
            break
        if lv in ("otra_version", "aproximada") and lvl in ("ninguna", "dudosa"):
            lvl, best, attempt = lv, cands[0], relax
        elif best is None and cands:
            lvl, best, attempt = lv, cands[0], relax
    if errors and not ok_calls and not cancel():
        raise SearchError("; ".join(dict.fromkeys(errors))[:300])
    umbral = cfg.get("yt_umbral", om.DEFAULTS["yt_umbral"])
    if lvl not in AUTO and results:      # sin coincidencia segura: el mejor puntaje de todos los intentos
        top = max(results.values(), key=lambda x: x["score"])
        if best is None or top["score"] > best["score"]:
            best, attempt = top, top["relax"]
            lvl = level(P, best, maxd)
    allc = sorted(results.values(), key=lambda x: (x["yt_id"] != (best or {}).get("yt_id"), -x["score"]))
    pick = best["yt_id"] if best and not best.get("largo") and (lvl in AUTO or best["score"] >= umbral) else None
    entry.update(nivel=lvl, elegido=pick, fuente=(best or {}).get("fuente", ""), errores=errors[:4])
    if log is not None:
        log.append(entry)
    return {"sc": sc, "cands": allc[:5], "pick": pick, "level": lvl, "attempt": attempt,
            "score": best["score"] if best else None}


def claude_prompt(items: list[dict]) -> str:
    """Mensaje para pedirle a Claude que encuentre lo que DJ hub no pudo (último recurso)."""
    lines = [f"- {i.get('artist', '')} - {i['title']} ({int(i.get('duration') or 0) // 60}:{int(i.get('duration') or 0) % 60:02d})"
             + (f"  {i['url']}" if i.get("url") else "") for i in items]
    return ("Busca en YouTube el equivalente de estas canciones de SoundCloud (misma versión y duración parecida). "
            "Para cada una dame el link de YouTube o 'no existe':\n" + "\n".join(lines))
