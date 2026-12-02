"""Géneros automáticos a partir del analizador (MAEST, estilos de Discogs).

MAEST devuelve hasta 400 estilos. Para no crear decenas de carpetas, cada estilo cae
en una "familia" (Trance, Hard Techno, Psytrance...). Cada familia va a una carpeta
con su mismo nombre, salvo que en ajustes la hayas renombrado o fusionado con otra
(`genre.folders`). Si el resultado no es claro, la canción va a la revisión.

Configuración (sección "genre", todo opcional):
    min_score    puntaje mínimo de la familia ganadora (suma de probabilidades)
    min_margin   cuántas veces debe superar a la segunda familia
    families     {familia: [estilos]}   reemplaza o agrega familias
    folders      {familia: carpeta}      renombrar / fusionar
    keywords     {familia: [palabras]}   palabras en título/artista/sello que suman
    fallback     carpeta para lo que no se puede clasificar
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

FAMILIES = {
    "Hard Techno": ["Hard Techno", "Industrial", "Rhythmic Noise", "Power Electronics"],
    "Schranz": ["Schranz"],
    "Techno": ["Techno", "Minimal Techno", "Minimal", "Deep Techno", "Dub Techno", "Acid", "EBM", "Bleep", "New Beat"],
    "Trance": ["Trance", "Hard Trance", "Progressive Trance", "Tech Trance"],
    "Psytrance": ["Psy-Trance", "Goa Trance"],
    "Hands Up": ["Hands Up", "Makina"],
    "Eurodance": ["Eurodance", "Euro House", "Italodance", "Eurobeat", "Hi NRG", "Euro-Disco", "Italo-Disco",
                  "Dance-pop", "Disco Polo"],
    "Hard House": ["Hard House", "Donk", "Bassline"],
    "Hardcore": ["Hardcore", "Happy Hardcore", "Gabber", "Speedcore", "Breakcore"],
    "Hardstyle": ["Hardstyle", "Jumpstyle"],
    "House": ["House", "Tech House", "Deep House", "Electro House", "Progressive House", "Acid House", "Tribal House",
              "Garage House", "Ghetto House", "Italo House", "Hip-House", "Tropical House", "Nu-Disco", "Disco", "Tribal"],
    "Speed Garage": ["Speed Garage", "UK Garage"],
    "Drum n Bass": ["Drum n Bass", "Jungle", "Halftime"],
    "Breaks": ["Breakbeat", "Breaks", "Big Beat", "Progressive Breaks", "Electro", "Juke", "Ghetto"],
    "Dubstep": ["Dubstep", "Grime"],
}
KEYWORDS = {
    "Hard Techno": ["hard techno", "hardtechno", "industrial techno"],
    "Schranz": ["schranz"],
    "Eurodance": ["eurodance", "euro dance"],
    "Hands Up": ["hands up", "handsup"],
    "Speed Garage": ["speed garage", "speedgarage", "uk garage"],
    "Psytrance": ["psytrance", "psy trance", "psy-trance", "goa", "full on", "full-on", "dark psy", "hi-tech", "forest psy"],
    "Hardstyle": ["hardstyle", "rawstyle"],
    "Hardcore": ["hardcore", "gabber", "frenchcore", "uptempo"],
    "Trance": ["trance"],
    "Hard House": ["hard house", "hardhouse", "donk"],
    "Drum n Bass": ["drum and bass", "drum n bass", "dnb", "jungle"],
}
DEFAULTS = {"min_score": 0.25, "min_margin": 1.25, "keyword_bonus": 0.3, "fallback": "Sin clasificar"}


def settings(cfg: dict) -> dict:
    g = {**DEFAULTS, **(cfg.get("genre") or {})}
    fam = {k: list(v) for k, v in FAMILIES.items()}
    fam.update(g.get("families") or {})
    kw = {k: list(v) for k, v in KEYWORDS.items()}
    for k, v in (g.get("keywords") or {}).items():
        kw[k] = list(dict.fromkeys(kw.get(k, []) + list(v)))
    # compatibilidad: géneros antiguos con palabras clave -> familia con su carpeta
    folders = dict(g.get("folders") or {})
    for old in cfg.get("genres") or []:
        if old.get("default") or not old.get("folder"):
            continue
        name = old.get("tag") or old["folder"]
        words = old.get("keywords", []) + old.get("artists", []) + old.get("labels", [])
        if words:
            kw[name] = list(dict.fromkeys(kw.get(name, []) + words))
            folders.setdefault(name, old["folder"])
    style_to_family = {s.casefold(): f for f, styles in fam.items() for s in styles}
    return {**g, "families": fam, "keywords": kw, "folders": folders, "style_to_family": style_to_family}


def folder_for(family: str, S: dict) -> str:
    return S["folders"].get(family) or family


def _kw_hits(text: str, words: list[str]) -> list[str]:
    return [w for w in words if re.search(r"(?<!\w)" + re.escape(w.casefold()) + r"(?!\w)", text)]


# Rangos de tempo (BPM) de cada familia. MAEST confunde mucho: llama «Hardcore» o «Happy Hardcore» a hard
# techno industrial de 130-150 y a hard trance / hands up de 150-160. Fuera de rango, ese estilo pasa a la
# familia que sí corresponde a ese tempo.
TEMPO = {"Hardcore": (158, 260), "Hardstyle": (138, 165)}
REMAP_LOW = {"Hardcore": [(150, "Hardstyle"), (0, "Hard Techno")],       # bpm >= 150 -> Hardstyle; menos -> Hard Techno
             "Hardstyle": [(0, "Hard Techno")]}
HAPPY_LOW = "Hands Up"                                                     # Happy Hardcore lento -> Hands Up


def tempo_ok(family: str, bpm: float | None) -> bool:
    lo_hi = TEMPO.get(family)
    if not (lo_hi and bpm):
        return True
    # el detector a veces da la mitad del tempo en gabber/speedcore (100 en vez de 200)
    return any(lo_hi[0] <= b <= lo_hi[1] for b in (bpm, bpm * 2 if bpm < 115 else bpm))


def _remap(family: str, style: str, bpm: float) -> str:
    if style.casefold() == "happy hardcore" and bpm < TEMPO["Hardcore"][0]:
        return HAPPY_LOW
    for floor, fam in REMAP_LOW.get(family, []):
        if bpm >= floor:
            return fam
    return family


def decide(styles: list[dict] | None, text: str, S: dict, bpm: float | None = None) -> dict:
    """styles: salida de MAEST [{estilo, prob}]. text: artista + título + sello + tags. bpm: tempo percibido.
    -> {family, folder, confident, why, scores}"""
    scores, why = {}, {}
    for r in styles or []:
        f = S["style_to_family"].get(r["estilo"].casefold())
        if f and bpm and not tempo_ok(f, bpm) and bpm < TEMPO[f][0] and not (bpm < 115 and tempo_ok(f, bpm * 2)):
            nf = _remap(f, r["estilo"], bpm)
            why.setdefault(nf, []).append(f"{r['estilo']} a {bpm:.0f} BPM -> {nf}")
            f = nf
        if f:
            scores[f] = scores.get(f, 0) + r["prob"]
            why.setdefault(f, []).append(f"{r['estilo']} {r['prob']:.2f}")
    low = text.casefold()
    for f, words in S["keywords"].items():
        hits = _kw_hits(low, words)
        if hits:
            scores[f] = scores.get(f, 0) + S["keyword_bonus"]
            why.setdefault(f, []).append("palabra: " + ", ".join(hits[:2]))
    ranked = sorted(scores.items(), key=lambda x: -x[1])
    if not ranked:
        return {"family": "", "folder": S["fallback"], "confident": False, "why": "sin datos de género", "scores": []}
    (f1, s1), s2 = ranked[0], (ranked[1][1] if len(ranked) > 1 else 0)
    confident = s1 >= S["min_score"] and s1 >= S["min_margin"] * s2
    return {"family": f1, "folder": folder_for(f1, S), "confident": confident, "why": "; ".join(why[f1]),
            "scores": [(f, round(s, 2)) for f, s in ranked[:3]]}


# ------------------------------------------------------------- ajustes
def music_folders(root: Path, inbox: Path, exclude=()) -> list[str]:
    ex = {e.casefold() for e in exclude}
    return sorted(p.name for p in root.iterdir() if p.is_dir() and not p.name.startswith((".", "_"))
                  and p.resolve() != inbox.resolve() and p.name.casefold() not in ex)


def rename_folder(raw: dict, root: Path, old: str, new: str, safe_name) -> dict:
    """Renombra o fusiona una carpeta de género (si `new` ya existe, mueve las canciones ahí).
    Actualiza la configuración para que las familias de `old` vayan a `new`."""
    new = safe_name(new)
    if not new or new == old:
        return {"ok": False, "error": "Nombre inválido"}
    src, dst = root / old, root / new
    moved = conflicts = 0
    if src.is_dir():
        if not dst.exists():
            src.rename(dst)
        else:
            for f in [p for p in src.rglob("*") if p.is_file()]:
                t = dst / f.relative_to(src)
                if t.exists():
                    conflicts += 1
                    continue
                t.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(f), str(t))
                moved += 1
            if not any(src.rglob("*")):
                shutil.rmtree(src, ignore_errors=True)
    g = raw.setdefault("genre", {})
    folders = g.setdefault("folders", {})
    S = settings(raw)
    for fam in list(S["families"]) + list(S["keywords"]):
        if folder_for(fam, S) == old:
            folders[fam] = new
    for old_g in raw.get("genres") or []:
        if old_g.get("folder") == old:
            old_g["folder"] = new
    if g.get("fallback") == old:
        g["fallback"] = new
    return {"ok": True, "moved": moved, "conflicts": conflicts}
