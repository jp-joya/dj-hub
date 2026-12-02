"""Energía 1-10 estilo Mixed In Key, calibrada contra TU biblioteca.

Combina rasgos del cuerpo del track (las partes con kick): BPM, volumen,
densidad de percusión, brillo, distorsión/ruido y cuánto del track es "full".
La calibración (media/desvío de cada rasgo) se guarda la primera vez para que
una canción nueva reciba siempre la misma escala.
"""
import json
import math
from pathlib import Path

WEIGHTS = {
    "bpm": 0.25,
    "loud_db": 0.15,
    "perc": 0.15,
    "centroid_hz": 0.10,
    "flatness": 0.20,
    "full_ratio": 0.15,
}


def calibrate(feature_list):
    cal = {}
    for k in WEIGHTS:
        v = [f[k] for f in feature_list if f and k in f]
        m = sum(v) / len(v)
        sd = math.sqrt(sum((x - m) ** 2 for x in v) / max(1, len(v) - 1)) or 1.0
        cal[k] = [m, sd]
    raws = [raw(f, cal) for f in feature_list if f]
    m = sum(raws) / len(raws)
    sd = math.sqrt(sum((x - m) ** 2 for x in raws) / max(1, len(raws) - 1)) or 1.0
    cal["_score"] = [m, sd]
    cal["_n"] = len(raws)
    return cal


def raw(f, cal):
    return sum(w * (f[k] - cal[k][0]) / cal[k][1] for k, w in WEIGHTS.items())


def level(f, cal):
    z = (raw(f, cal) - cal["_score"][0]) / cal["_score"][1]
    return int(min(10, max(1, round(5.5 + 1.8 * z))))


def load_cal(path):
    p = Path(path)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def save_cal(path, cal):
    Path(path).write_text(json.dumps(cal, indent=1), encoding="utf-8")
