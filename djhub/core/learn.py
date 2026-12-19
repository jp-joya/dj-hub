"""Género aprendido de TU biblioteca: compara cada canción con las que ya tienes organizadas.

Las familias fijas (core/genres.py) no saben cómo organizas tú: en tu biblioteca, por ejemplo,
mucho de lo que MAEST llama «Happy Hardcore» o «Hardstyle» vive en «Trance» o «Industrial».
Este clasificador usa como ejemplos las canciones que ya están en tus carpetas (vecinos más
cercanos sobre los estilos de MAEST + rasgos de audio: BPM, volumen, brillo, percusión...).

Probado contra tu biblioteca (dejando cada canción fuera y adivinando su carpeta):
reglas fijas 58 % de acierto; aprendido 84 %, y 90 % cuando está seguro.

Aprende solo: cada vez que mueves una canción (a mano, en la revisión o en el editor), la
próxima predicción ya la tiene en cuenta.
"""
from __future__ import annotations

import json
import os
import threading
from collections import Counter
from pathlib import Path

import numpy as np

FEATS = ["bpm", "loud_db", "low_ratio_db", "centroid_hz", "flatness", "perc", "full_ratio"]
K = 9
FEAT_WEIGHT = 0.1
MIN_SONGS = 30           # menos ejemplos que esto: no hay modelo, se usan las reglas
MIN_PER_FOLDER = 3
ARTIST_MIN = 2           # canciones de un artista en tu biblioteca para que su carpeta cuente
ARTIST_WEIGHT = {2: 0.4, 3: 0.6}   # cuánto pesa el artista frente al sonido (3 o más canciones: 0.6)
ARTIST_STRONG = 0.8      # con 3+ canciones y este % en una carpeta, el artista basta para decidir
SIM_MIN = 0.5            # parecido (coseno de estilos) del 3.er vecino: menos que esto = no se parece a nada de tu biblioteca
_lock = threading.Lock()
_model = {"key": None, "m": None}


def _labels():
    from djhub import config as hubcfg
    try:
        lab = json.loads((hubcfg.data_dir() / "maest_labels.json").read_text("utf-8"))
        idx = {}
        for k, v in lab.items():                  # «Electronic---Hardcore» y «Rock---Hardcore» son estilos distintos
            idx[v] = int(k)
        for k, v in lab.items():                  # respaldo: el estilo solo (gana el electrónico, como antes de los géneros)
            est = v.split("---")[-1]
            if est not in idx or v.startswith("Electronic---"):
                idx[est] = int(k)
        return idx, len(lab)
    except Exception:
        return {}, 0


def _vec(styles, idx, n):
    v = np.zeros(n, np.float32)
    for s in styles or []:
        i = idx.get(f"{s['genero']}---{s['estilo']}") if s.get("genero") else None
        if i is None:
            i = idx.get(s["estilo"])
        if i is not None:
            v[i] = s["prob"]
    nv = np.linalg.norm(v)
    return v / nv if nv else v


def artists_of(name: str) -> list[str]:
    """Artistas del nombre «Artista1 & Artista2 - Título» normalizados (sin tildes, sin «DJ»)."""
    import re
    import unicodedata
    stem = Path(name).stem
    if " - " not in stem:
        return []
    head = unicodedata.normalize("NFKD", stem.split(" - ", 1)[0]).encode("ascii", "ignore").decode().casefold()
    out = []
    for a in re.split(r"\s*(?:&|,|\+|\bx\b|\bvs\b\.?|\bfeat\b\.?|\bft\b\.?|\bwith\b|\band\b)\s*", head):
        a = " ".join(re.sub(r"[^a-z0-9]+", " ", re.sub(r"^dj\s+", "", a.strip())).split())
        if len(a) >= 2 and a not in out:
            out.append(a)
    return out


def build(root: Path, folders: list[str], cache: dict):
    """Modelo con las canciones analizadas que están en `folders`. None si no hay suficientes."""
    idx, n = _labels()
    if not n:
        return None
    rows, ys, fs, paths = [], [], [], []
    roots = {os.path.normcase(str(root / f)) + os.sep: f for f in folders}
    for k, v in cache.items():
        if not v.get("genero") or not v.get("features"):
            continue
        nk = os.path.normcase(k)
        folder = next((f for pre, f in roots.items() if nk.startswith(pre)), None)
        if folder is None:
            continue
        rows.append(_vec(v["genero"], idx, n))
        fs.append([float(v["features"].get(f, 0)) for f in FEATS])
        ys.append(folder)
        paths.append(nk)
    counts = Counter(ys)
    keep = [i for i, y in enumerate(ys) if counts[y] >= MIN_PER_FOLDER]
    if len(keep) < MIN_SONGS or len({ys[i] for i in keep}) < 2:
        return None
    X = np.stack([rows[i] for i in keep])
    F = np.array([fs[i] for i in keep], np.float32)
    mu, sd = F.mean(0), F.std(0) + 1e-9
    by_artist = {}
    for i in keep:
        for a in artists_of(paths[i]):
            by_artist.setdefault(a, Counter())[ys[i]] += 1
    return {"X": X, "Fz": (F - mu) / sd, "mu": mu, "sd": sd, "y": [ys[i] for i in keep],
            "paths": [paths[i] for i in keep], "idx": idx, "n": n, "counts": Counter(ys[i] for i in keep),
            "artists": by_artist}


def model():
    """Modelo de la biblioteca actual (se reconstruye cuando cambia la caché o las carpetas)."""
    from djhub.analyzer import cache as acache
    from djhub.core import organizer as om
    p = acache.path()
    # "Sin clasificar" (y la carpeta por defecto) no es un género: no sirve como ejemplo
    skip = {om.C["genre"].get("fallback", "Sin clasificar").casefold(), om.C["default_genre"]["folder"].casefold()}
    folders = [f for f in om.music_folders() if f.casefold() not in skip]
    key = (p.stat().st_mtime if p.exists() else 0, str(om.C["root"]), tuple(folders))
    with _lock:
        if _model["key"] != key:
            try:
                _model["m"] = build(om.C["root"], folders, acache.load())
            except Exception:
                _model["m"] = None
            _model["key"] = key
        return _model["m"]


def artist_vote(artists: list[str], m, exclude_path: str | None = None):
    """-> (Counter carpeta->fracción, nº de canciones) del artista más representado en tu biblioteca."""
    best, best_n = None, 0
    ex = os.path.normcase(exclude_path) if exclude_path else None
    own = m["y"][m["paths"].index(ex)] if ex and ex in m["paths"] else None
    for a in artists:
        c = Counter(m.get("artists", {}).get(a, {}))
        if own and c.get(own):
            c[own] -= 1           # la propia canción no cuenta (al reclasificar lo que ya tienes)
        n = sum(c.values())
        if n > best_n:
            best, best_n = c, n
    if not best or best_n < ARTIST_MIN:
        return None, 0
    return Counter({k: v / best_n for k, v in best.items() if v}), best_n


def predict(styles, features, exclude_path: str | None = None, m=None, artist: str = ""):
    """-> {folder, share, top: [(carpeta, %)], n, artista} o None. share = cuánto pesa la carpeta ganadora
    entre los vecinos (1.0 = todos de acuerdo). Con `artist` (el nombre «Artista - Título»), las carpetas
    donde ya tienes a ese artista suman: funk tribu, southstar... casi siempre van al mismo lado."""
    m = m or model()
    if not m or not styles or not features:
        return None
    x = _vec(styles, m["idx"], m["n"])
    f = (np.array([float(features.get(k, 0)) for k in FEATS], np.float32) - m["mu"]) / m["sd"]
    cos = m["X"] @ x
    sim = cos - FEAT_WEIGHT * ((m["Fz"] - f) ** 2).sum(1) / len(FEATS)
    if exclude_path:
        ex = os.path.normcase(exclude_path)
        own = np.array([p == ex for p in m["paths"]])
        sim = np.where(own, -1e9, sim)
        cos = np.where(own, -1.0, cos)
    nn = np.argsort(-sim)[:K]
    votes = Counter()
    for j in nn:
        votes[m["y"][j]] += max(float(sim[j]), 0) + 1e-3
    total = sum(votes.values()) or 1
    dist = Counter({k: v / total for k, v in votes.items()})
    av, an = artist_vote(artists_of(artist) if artist else [], m, exclude_path)
    a_strong = bool(av) and an >= 3 and av.most_common(1)[0][1] >= ARTIST_STRONG
    strong = False
    if float(np.sort(cos)[-3:][0]) < SIM_MIN:
        # no se parece a nada de tu biblioteca (reggaeton, hip hop...): solo un artista que ya tienes decide
        if not a_strong:
            return None
        dist, strong = Counter(av), True
    elif av:
        w = ARTIST_WEIGHT.get(an, ARTIST_WEIGHT[3])
        dist = Counter({k: (1 - w) * dist.get(k, 0) + w * av.get(k, 0) for k in set(dist) | set(av)})
        a_folder, a_share = av.most_common(1)[0]
        strong = an >= 3 and a_share >= ARTIST_STRONG and dist.most_common(1)[0][0] == a_folder
    top = [(k, round(v, 2)) for k, v in dist.most_common(3)]
    share = max(top[0][1], av.most_common(1)[0][1]) if strong else top[0][1]
    return {"folder": top[0][0], "share": round(share, 2), "top": top, "n": len(m["y"]),
            "artista": (av.most_common(1)[0][0], an) if av else None,
            "artista_fuerte": a_strong, "carpetas": list(m["counts"])}
