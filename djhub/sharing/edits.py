"""Ediciones manuales en la nube.

Lo que editas a mano (campos marcados en `manual` del análisis) viaja con la canción como valor base, porque la
edición pisa al automático y no queda otro. Además se guarda a tu nombre en `usuarios/<nombre>/ediciones.json` = {hash: {campo: valor}}, y también en `data/sharing_estado.json` (así un
*listener*, que no puede escribir en la nube, igual las conserva).
- En tus otros PCs se aplican solas, y solo donde el campo local no es manual (`aplicar_mias`).
- A los demás nunca se les aplican: las ven como sugerencia (`sugerencias`) y deciden (`usar_la_suya`).

El `hash` de la nube identifica la canción: si el archivo local cambió (por ejemplo, al escribirle tags), se
reconoce por título, versión y duración, igual que en la comparación.
"""
from __future__ import annotations

import os

from djhub.analyzer import cache
from djhub.sharing import sync
from djhub.sharing.storage import AccesoDenegado

# la carpeta no va aquí: se comparte aparte, en `organizacion.json` (ver `Sharing.publicar_organizacion`)
EDITABLES = ("bpm", "energia", "subgenero_manual", "key", "cues", "tags")


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def valido(campo: str, v) -> bool:
    """Lo que viene de la nube no es de fiar: solo entra lo que tiene la forma esperada."""
    if campo == "bpm":
        return _num(v) and 30 <= v <= 400
    if campo == "energia":
        return isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 10
    if campo == "subgenero_manual":
        return isinstance(v, str) and 0 < len(v) <= 80
    if campo == "key":
        return isinstance(v, dict)
    if campo == "cues":
        return isinstance(v, list) and all(isinstance(c, dict) and _num(c.get("pos")) and isinstance(c.get("slot"), int)
                                           and isinstance(c.get("nombre", ""), str) for c in v)
    if campo == "tags":
        return isinstance(v, list) and all(isinstance(t, str) and len(t) <= 24 for t in v)
    return False


def _ruta(nombre: str) -> str:
    return f"usuarios/{sync.limpiar_nombre(nombre)}/ediciones.json"


def _mapa(s) -> dict:
    """{hash de la nube (o el local, si no está en la nube): item local}"""
    nube = s.catalogo_nube(refrescar=False) if s.configurado else {}
    pool = sync._Pool(s._tol())
    for m in nube.values():
        pool.add(sync._entrada(m.get("artista"), m.get("titulo"), m.get("duracion")), m)
    out = {}
    for i in s._locales():
        h = i["hash"]
        if h not in nube:
            m = pool.buscar(sync._entrada(i["artista"], i["titulo"], i["duracion"]))
            h = m["hash"] if m else h
        out.setdefault(h, i)
    return out


def _entrada_cache(c: dict, ruta: str):
    n = os.path.normcase(ruta)
    return next((k for k in c if os.path.normcase(k) == n), None)


def _mias_en_nube(s) -> dict:
    try:
        return s.storage.get_json(_ruta(s.mi_nombre)) or {}
    except AccesoDenegado:
        return {}


def subir(s) -> int:
    """Pasa tus ediciones manuales a `ediciones.json` (juntándolas con las que subieron tus otros PCs).
    -> cuántas canciones cambiaron en la nube."""
    s._exigir()
    c = cache.load()
    mias = {}
    for h, item in _mapa(s).items():
        k = _entrada_cache(c, item["ruta"])
        v = c.get(k) or {}
        manual = v.get("manual") or {}
        campos = {f: v[f] for f in EDITABLES if manual.get(f) and f in v and valido(f, v[f])}
        if campos:
            mias[h] = campos
    nube = _mias_en_nube(s)
    junto = {h: dict(x) for h, x in nube.items()}
    for h, campos in mias.items():
        junto.setdefault(h, {}).update(campos)
    for h, campos in (s.est.get("ediciones") or {}).items():       # lo que guardé antes y la nube aún no tiene
        for f, val in campos.items():
            junto.setdefault(h, {}).setdefault(f, val)
    with s.lock:
        s.est["ediciones"] = junto
        s._guardar()
    cambiadas = sum(1 for h in junto if junto[h] != nube.get(h))
    if not cambiadas:
        return 0
    try:
        s.storage.put_json(_ruta(s.mi_nombre), junto)
    except AccesoDenegado:
        return 0                                                  # un listener las conserva solo en este PC
    return cambiadas


def aplicar_mias(s) -> int:
    """En tus otros PCs: aplica tus ediciones donde el campo local no es manual. Va por la caché de análisis.
    -> cuántas canciones se tocaron."""
    s._exigir()
    todas = {h: dict(x) for h, x in (s.est.get("ediciones") or {}).items()}
    for h, campos in _mias_en_nube(s).items():
        todas.setdefault(h, {}).update(campos)
    mapa = _mapa(s)
    n = []

    def fn(c):
        for h, campos in todas.items():
            item = mapa.get(h)
            k = _entrada_cache(c, item["ruta"]) if item else None
            if k is None:
                continue
            v = c[k]
            manual = v.setdefault("manual", {})
            tocada = False
            for f, val in campos.items():
                if f in EDITABLES and not manual.get(f) and valido(f, val) and v.get(f) != val:
                    v[f] = val
                    manual[f] = True
                    tocada = True
            if tocada:
                n.append(h)
            elif not manual:
                v.pop("manual", None)
    cache.update(fn)
    return len(n)


def _de_otros(s) -> dict:
    """{autor: {hash: {campo: valor}}} de todos menos tú."""
    yo = sync.limpiar_nombre(s.mi_nombre)
    out = {}
    for o in s.storage.list("usuarios/"):
        partes = o["key"].split("/")
        if len(partes) == 3 and partes[2] == "ediciones.json" and partes[1] != yo:
            d = s.storage.get_json(o["key"])
            if isinstance(d, dict):
                out[partes[1]] = d
    return out


def sugerencias(s, ruta=None, hash=None) -> list[dict]:
    """Ediciones de otros sobre canciones que tienes y que difieren de las tuyas.
    -> [{hash, autor, ruta, artista, titulo, campos: {campo: valor}}]. Con `ruta` o `hash`, solo esa canción."""
    s._exigir()
    mapa = _mapa(s)
    if ruta is not None:
        n = os.path.normcase(str(ruta))
        hash = next((h for h, i in mapa.items() if os.path.normcase(i["ruta"]) == n), None)
        if hash is None:
            return []
    c = cache.load()
    out = []
    for autor, ed in sorted(_de_otros(s).items()):
        for h, campos in ed.items():
            item = mapa.get(h)
            if item is None or (hash is not None and h != hash) or not isinstance(campos, dict):
                continue
            v = c.get(_entrada_cache(c, item["ruta"])) or {}
            dif = {f: val for f, val in campos.items() if f in EDITABLES and valido(f, val) and v.get(f) != val}
            if dif:
                out.append({"hash": h, "autor": autor, "ruta": item["ruta"], "artista": item["artista"],
                            "titulo": item["titulo"], "campos": dif})
    return out


def usar_la_suya(s, hash: str, autor: str, campos=None) -> list[str]:
    """Adopta (todos o algunos) los campos que otra persona editó. Pasan a ser ediciones tuyas (manual) y se suben.
    -> campos aplicados."""
    s._exigir()
    item = _mapa(s).get(hash)
    if item is None:
        raise KeyError("No tienes esa canción")
    ed = (s.storage.get_json(_ruta(autor)) or {}).get(hash) or {}
    elegidos = {f: v for f, v in ed.items() if f in EDITABLES and valido(f, v) and (campos is None or f in campos)}
    if not elegidos:
        return []

    def fn(c):
        k = _entrada_cache(c, item["ruta"])
        if k is None:
            return
        v = c[k]
        v.update(elegidos)
        v.setdefault("manual", {}).update({f: True for f in elegidos})
    cache.update(fn)
    subir(s)
    return sorted(elegidos)
