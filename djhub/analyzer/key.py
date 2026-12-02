"""Tonalidad (key) y notación Camelot para mezcla armónica.

Cromagrama del track (librosa, CQT) promediado en las partes con energía, comparado con los
perfiles de tonalidad mayor y menor en las 12 transposiciones. Gana el de mayor correlación.
"""
from __future__ import annotations

import numpy as np

NOTES = ["C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
# Krumhansl-Kessler (perfiles de tonalidad clásicos)
KK_MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
KK_MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
# Camelot: número por tónica (mayor = B, menor = A)
CAMELOT_MAJOR = {0: 8, 7: 9, 2: 10, 9: 11, 4: 12, 11: 1, 6: 2, 1: 3, 8: 4, 3: 5, 10: 6, 5: 7}
CAMELOT_MINOR = {9: 8, 4: 9, 11: 10, 6: 11, 1: 12, 8: 1, 3: 2, 10: 3, 5: 4, 0: 5, 7: 6, 2: 7}
SR = 22050


def camelot(tonic: int, minor: bool) -> str:
    return f"{(CAMELOT_MINOR if minor else CAMELOT_MAJOR)[tonic]}{'A' if minor else 'B'}"


def name(tonic: int, minor: bool) -> str:
    return NOTES[tonic] + ("m" if minor else "")


def from_chroma(chroma: np.ndarray, major=KK_MAJOR, minor=KK_MINOR) -> dict:
    """chroma: vector de 12 (o matriz 12 x frames). -> {key, camelot, tonic, minor, confianza}"""
    c = chroma.mean(axis=1) if chroma.ndim == 2 else chroma
    c = (c - c.mean()) / (c.std() + 1e-9)
    scores = []
    for minor_mode, prof in ((False, major), (True, minor)):
        p = (prof - prof.mean()) / prof.std()
        for t in range(12):
            scores.append((float(np.dot(c, np.roll(p, t)) / 12), t, minor_mode))
    scores.sort(reverse=True)
    (s1, t, m), s2 = scores[0], scores[1][0]
    return {"key": name(t, m), "camelot": camelot(t, m), "tonic": t, "minor": m,
            "confianza": round(max(0.0, s1 - s2), 3)}


def detect(y: np.ndarray, sr: int = SR) -> dict:
    import librosa
    hop = 4096
    chroma = librosa.feature.chroma_cqt(y=y, sr=sr, hop_length=hop, bins_per_octave=36, n_octaves=6,
                                        fmin=librosa.note_to_hz("C1"))
    rms = librosa.feature.rms(y=y, frame_length=hop * 2, hop_length=hop)[0]
    n = min(chroma.shape[1], rms.size)
    chroma, rms = chroma[:, :n], rms[:n]
    loud = rms >= np.percentile(rms, 40)                # ignora intros/breaks casi en silencio
    if loud.sum() > 10:
        chroma = chroma[:, loud]
    return from_chroma(chroma)


def compatible(a: str, b: str) -> bool:
    """Misma key o vecina en la rueda Camelot (±1 o relativa mayor/menor): mezclan bien."""
    try:
        na, la, nb, lb = int(a[:-1]), a[-1], int(b[:-1]), b[-1]
    except (ValueError, IndexError):
        return False
    return a == b or na == nb or (la == lb and (na - nb) % 12 in (1, 11))


def camelot_from_name(k: str) -> str:
    """'Fm' / 'F#' / 'Gbm' (como lo guarda VirtualDJ) -> Camelot."""
    if not k:
        return ""
    k = k.strip()
    import re
    m = re.fullmatch(r"(1[0-2]|[1-9])\s*([ABab])", k)       # ya viene en Camelot (rekordbox puede guardarla así)
    if m:
        return m.group(1) + m.group(2).upper()
    minor = k.endswith("m")
    root = k[:-1] if minor else k
    alias = {"C#": "Db", "D#": "Eb", "Gb": "F#", "G#": "Ab", "A#": "Bb", "Cb": "B", "Fb": "E", "E#": "F", "B#": "C"}
    root = alias.get(root, root)
    if root not in NOTES:
        return ""
    return camelot(NOTES.index(root), minor)
