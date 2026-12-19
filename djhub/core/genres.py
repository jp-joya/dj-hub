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
              "Garage House", "Ghetto House", "Italo House", "Hip-House", "Tropical House", "Nu-Disco", "Disco", "Tribal",
              "Funk / Soul---Disco"],
    "Speed Garage": ["Speed Garage", "UK Garage"],
    "Drum n Bass": ["Drum n Bass", "Jungle", "Halftime"],
    "Breaks": ["Breakbeat", "Breaks", "Big Beat", "Progressive Breaks", "Electro", "Juke", "Ghetto"],
    "Dubstep": ["Dubstep", "Grime"],
    "Ambient": ["Ambient", "Dark Ambient", "Drone"],
    # No electrónicas: «Género---Estilo» (el género padre de Discogs) o «Género---*» (todo el género padre).
    # Las electrónicas de arriba solo suman con estilos del padre Electronic (o sin género, por compatibilidad),
    # así «Rock---Hardcore» (punk) no cae en Hardcore ni «Rock---Industrial» en Hard Techno.
    "Reggaeton": ["Latin---Reggaeton", "Reggae---Dancehall", "Reggae---Reggae-Pop"],
    "Hip Hop": ["Hip Hop---*"],
    "Salsa": ["Latin---Salsa", "Latin---Son", "Latin---Son Montuno", "Latin---Mambo", "Latin---Boogaloo",
              "Latin---Descarga", "Latin---Guaguanc\u00f3", "Latin---Pachanga", "Latin---Charanga", "Latin---Cubano",
              "Latin---Afro-Cuban"],
    "Cumbia": ["Latin---Cumbia", "Latin---Porro", "Latin---Vallenato"],
    "Pop": ["Pop---*"],
    "Rock": ["Rock---*"],
}
ELECTRONIC = "Electronic"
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
    "Reggaeton": ["reggaeton", "reggaet\u00f3n"],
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
    custom = set(g.get("families") or {})
    keys, parents, anystyle, bare = {}, {}, {}, {}
    for f, styles in fam.items():
        for st in styles:
            if "---" in st:
                par, est = st.split("---", 1)
                if est == "*":
                    parents[par.casefold()] = f
                else:
                    keys[st.casefold()] = f
            elif f in custom:                       # tus familias: ese estilo, de cualquier género
                anystyle[st.casefold()] = f
                bare[st.casefold()] = f
            else:                                   # las de fábrica: solo estilos del padre Electronic
                keys[f"{ELECTRONIC}---{st}".casefold()] = f
                bare[st.casefold()] = f
    for k, f in keys.items():                       # nombre suelto de los demás (para playlists y estilos sin género)
        bare.setdefault(k.split("---", 1)[1], f)
    return {**g, "families": fam, "keywords": kw, "folders": folders, "style_to_family": bare,
            "style_keys": keys, "style_parents": parents, "style_any": anystyle}


def family_of_style(S: dict, genero: str | None, estilo: str) -> str:
    """Familia de un estilo de MAEST. `genero` es el padre de Discogs (Electronic, Rock...): así «Rock---Hardcore»
    (punk) no se confunde con «Electronic---Hardcore». Sin género, se busca solo por el nombre del estilo."""
    est = (estilo or "").casefold()
    if not genero:
        return (S.get("style_to_family") or {}).get(est, "")
    g = genero.casefold()
    return ((S.get("style_any") or {}).get(est) or (S.get("style_keys") or {}).get(f"{g}---{est}")
            or (S.get("style_parents") or {}).get(g, ""))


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


# Rangos de BPM de las familias lentas. El detector de grid prefiere ~145 y marca el doble (reggaeton de 90 sale
# 180), 3:2 o 4:3: con la familia conocida, el BPM se busca dentro del rango (structure._bpm_por_compas).
# La electrónica no tiene rango.
RANGOS_BPM = {"Reggaeton": (78, 130), "Hip Hop": (65, 115), "Cumbia": (75, 125)}
BPM_SIEMPRE_DUDOSO = {"Salsa", "Ambient"}      # sin rango, pero su tempo no es fiable: se marca, no se corrige
BPM_DUDOSO_RAPIDO = {"Pop": 140, "Rock": 140}  # sin rango: dudoso solo desde este BPM
ESTILOS_SIN_TEMPO = {"trap"}                   # el trap va a 70 o a 140 según cómo se cuente: se deja como está


def _por_estilos(styles, S: dict, solo=None) -> str:
    """Familia con más probabilidad sumada (el trap no cuenta), si llega al puntaje mínimo."""
    suma = {}
    for r in styles or []:
        if r["estilo"].casefold() in ESTILOS_SIN_TEMPO:
            continue
        f = family_of_style(S, r.get("genero"), r["estilo"])
        if f and (solo is None or f in solo):
            suma[f] = suma.get(f, 0) + r["prob"]
    if not suma:
        return ""
    f, s = max(suma.items(), key=lambda x: x[1])
    return f if s >= S.get("min_score", DEFAULTS["min_score"]) else ""


def tempo_family(carpeta: str, styles, S: dict) -> str:
    """Familia que decide el tempo: la de la carpeta si es un género concreto (no la de respaldo ni vacía); si
    no, la de los estilos. Una canción en una carpeta electrónica nunca se trata como lenta."""
    c = (carpeta or "").strip()
    if c and c.casefold() not in {(S.get("fallback") or "").casefold(), DEFAULTS["fallback"].casefold()}:
        cands = [f for f in S.get("families") or {} if (S.get("folders") or {}).get(f, f).casefold() == c.casefold()]
        if len(cands) == 1:
            return cands[0]
        if cands:                                   # carpeta fusionada de varias familias: desempatan los estilos
            return _por_estilos(styles, S, set(cands)) or c
        return c                                    # carpeta propia sin familia: sin rango
    return _por_estilos(styles, S)


def tempo_dudoso(familia: str, bpm: float | None) -> bool:
    """Familias sin rango cuyo tempo no es fiable: se marca, no se corrige."""
    if not bpm:
        return False
    return familia in BPM_SIEMPRE_DUDOSO or bpm >= BPM_DUDOSO_RAPIDO.get(familia, 1e9)


def tempo_pendiente(v: dict, carpeta: str, S: dict) -> bool:
    """¿Esta canción ya analizada necesita volver a calcular su BPM con el rango de su género? Solo si hay
    familia con rango, no lo editaste a mano y no se revisó ya con esa familia (caiga o no dentro del rango)."""
    bpm = (v or {}).get("bpm")
    if not bpm or "bpm" in ((v or {}).get("manual") or {}):
        return False
    fam = tempo_family(carpeta, v.get("genero"), S)
    return fam in RANGOS_BPM and v.get("tempo_revisado") != fam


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
        f = family_of_style(S, r.get("genero"), r["estilo"])
        if f and bpm and f in TEMPO and not tempo_ok(f, bpm) and bpm < TEMPO[f][0] and not (bpm < 115 and tempo_ok(f, bpm * 2)):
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
