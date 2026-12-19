"""Análisis de canciones sueltas para el flujo principal (descarga -> análisis -> organizar).

Usa la misma caché que el análisis de biblioteca (`data/analisis.json`), así la
biblioteca no vuelve a analizar lo que ya pasó por aquí.
"""
from __future__ import annotations

import json
import os
import threading
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from djhub import config as hubcfg
from djhub.analyzer import audio, energy   # `structure` (librosa) se importa dentro de las funciones
from djhub.analyzer.library import ANALYSIS_VERSION, load_config, save_json

MIN_CAL = 20   # canciones mínimas para calibrar la escala de energía


def _structure(path, rango=None, con_key=True):
    """Corre en un proceso aparte (CPU): estructura + tonalidad con el mismo audio. `rango`: BPM del género."""
    from djhub.analyzer import structure
    y = audio.load(path, structure.SR)
    r = structure.analyze(y, rango=rango)
    if con_key:
        from djhub.analyzer import key
        try:
            r["key"] = key.detect(y, structure.SR)
        except Exception:
            pass
    return r


def _key_only(path):
    """Solo la tonalidad (para canciones ya analizadas antes de que existiera)."""
    from djhub.analyzer import key
    return key.detect(audio.load(path, key.SR), key.SR)


class Analyzer:
    def __init__(self, use_genre: bool | None = None, log=print):
        self.cfg = load_config()
        self.data = hubcfg.data_dir()
        self.cache_path = self.data / "analisis.json"
        self.cal_path = self.data / "calibracion_energia.json"
        from djhub.analyzer import cache
        self.cache = cache.load()          # solo para calibrar; las escrituras van por cache.put (sin pisar a nadie)
        self.cal = energy.load_cal(self.cal_path)
        self.use_genre = self.cfg["genero"] if use_genre is None else use_genre
        from djhub.core import componentes
        componentes.exigir("analisis")
        if self.use_genre and not componentes.instalado("genero"):
            self.use_genre = False               # sin «Detectar género» se analiza igual, sin subgénero
        self.log = log
        self.genre_ready = False
        self.genre_error = ""
        self.lock = threading.Lock()
        from djhub.analyzer.library import genre_settings
        self.S = genre_settings()
        n = self.cfg.get("procesos") or max(1, min(4, (os.cpu_count() or 2) - 2))
        self.pool = ProcessPoolExecutor(max_workers=n)

    # ------------------------------------------------------------ modelo
    def load_genre(self):
        if not self.use_genre or self.genre_ready:
            return self.genre_ready
        try:
            from djhub.analyzer import genre
            genre.ONNX_DIR = str(self.data)
            genre.load_model()
            self.genre_ready = True
            self.log(f"Modelo de género listo ({genre._device})")
        except Exception as e:
            self.genre_error = str(e)
            self.use_genre = False
            self.log(f"Sin modelo de género: {e}")
        return self.genre_ready

    # ----------------------------------------------------------- análisis
    def submit(self, path: Path):
        """Lanza el análisis de estructura (en paralelo). Devuelve un Future."""
        return self.pool.submit(_structure, str(path))

    def finish(self, path: Path, r: dict, carpeta: str = "") -> dict:
        """Completa el resultado de estructura con género y energía. `carpeta`: la carpeta de género de la
        canción, si ya se sabe; con la familia conocida, el BPM se ajusta al rango de su género (reggaeton...)."""
        if self.use_genre and self.load_genre():
            from djhub.analyzer import genre
            y16 = audio.load(str(path), genre.SR)
            drops = [c["pos"] for c in r["cues"] if c["nombre"].startswith(("Drop", "Entrada"))]
            with self.lock:   # una sola inferencia a la vez en la GPU
                r["genero"] = genre.classify(y16, drops[:3] or [r["duracion"] * 0.5])
        from djhub.analyzer.library import ajustar_tempo
        r = ajustar_tempo(r, carpeta, self.S, lambda rg: self.pool.submit(_structure, str(path), rg, False).result())
        cal = self.calibration()
        if cal and r.get("features"):
            r["energia"] = energy.level(r["features"], cal)
        return r

    def calibration(self):
        if self.cal:
            return self.cal
        feats = [v["features"] for v in self.cache.values() if v.get("features")]
        if len(feats) >= MIN_CAL:
            self.cal = energy.calibrate(feats)
            energy.save_cal(self.cal_path, self.cal)
        return self.cal

    def store(self, final_path: Path, r: dict):
        """Guarda el resultado con la ruta y el tamaño finales (después de mover y etiquetar)."""
        st = final_path.stat()
        r = {**r, "version": ANALYSIS_VERSION, "size": st.st_size, "mtime": st.st_mtime}
        with self.lock:
            from djhub.analyzer import cache
            self.cache[str(final_path)] = r
            cache.put(str(final_path), r)

    def close(self):
        self.pool.shutdown(wait=False, cancel_futures=True)


def genre_label(r: dict) -> str:
    if r.get("subgenero_manual"):            # escrito a mano en la Biblioteca
        return r["subgenero_manual"]
    if not r.get("genero"):
        return ""
    from djhub.analyzer.genre import label_for_tags
    return label_for_tags(r["genero"])
