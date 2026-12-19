"""Listas de canciones con nombre (como playlists).

Una lista = reglas vivas (carpetas de género y subgéneros) + canciones agregadas a mano
- canciones sacadas a mano. Se guarda en `<cfgdir>/listas.json`.
"""
from __future__ import annotations

import datetime
import json
import logging
import os
import threading
import uuid
from pathlib import Path

from djhub import config as hubcfg
from djhub.core import organizer as om

log = logging.getLogger("djhub.listas")
_LOCK = threading.RLock()


def _path() -> Path:
    return Path(om.C["cfgdir"]) / "listas.json"


def _now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def _k(p: str) -> str:
    return os.path.normcase(os.path.normpath(p))


def _leer() -> list[dict]:
    d = om.jload(_path(), {})
    ls = d.get("listas") if isinstance(d, dict) else None
    return [x for x in ls if isinstance(x, dict)] if isinstance(ls, list) else []


def _escribir(listas: list[dict]):
    dest = _path()
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    tmp.write_text(json.dumps({"listas": listas}, ensure_ascii=False, indent=1), "utf-8")
    hubcfg.reemplazar(tmp, dest)


def _norm(x: dict) -> dict:
    for k in ("carpetas", "subgeneros", "agregadas", "sacadas"):
        x[k] = [str(v) for v in (x.get(k) or [])]
    return x


def cargar() -> list[dict]:
    with _LOCK:
        return [_norm(dict(x)) for x in _leer()]


def obtener(id: str) -> dict | None:
    return next((x for x in cargar() if x.get("id") == id), None)


def _unicos(vals) -> list[str]:
    out, vistos = [], set()
    for v in vals or []:
        v = str(v).strip()
        if v and v.casefold() not in vistos:
            vistos.add(v.casefold())
            out.append(v)
    return out


def guardar_lista(datos: dict) -> dict:
    nombre = str(datos.get("nombre") or "").strip()
    if not nombre:
        raise ValueError("Ponle un nombre")
    with _LOCK:
        listas = _leer()
        actual = next((x for x in listas if x.get("id") == datos.get("id")), None) if datos.get("id") else None
        for x in listas:
            if x is not actual and str(x.get("nombre", "")).strip().casefold() == nombre.casefold():
                raise ValueError("Ya hay una lista con ese nombre")
        if actual is None:
            actual = {"id": uuid.uuid4().hex[:8], "agregadas": [], "sacadas": [], "creada": _now()}
            listas.append(actual)
        actual["nombre"] = nombre
        actual["carpetas"] = _unicos(datos.get("carpetas", actual.get("carpetas")))
        actual["subgeneros"] = _unicos(datos.get("subgeneros", actual.get("subgeneros")))
        for k in ("agregadas", "sacadas"):
            if k in datos and datos[k] is not None:
                actual[k] = [str(v) for v in datos[k]]
        actual["actualizada"] = _now()
        _escribir(listas)
        return _norm(dict(actual))


def borrar(id: str) -> bool:
    with _LOCK:
        listas = _leer()
        nuevas = [x for x in listas if x.get("id") != id]
        if len(nuevas) == len(listas):
            return False
        _escribir(nuevas)
        return True


def _modificar(id: str, fn) -> dict:
    with _LOCK:
        listas = _leer()
        x = next((x for x in listas if x.get("id") == id), None)
        if x is None:
            raise ValueError("La lista ya no existe")
        _norm(x)
        fn(x)
        x["actualizada"] = _now()
        _escribir(listas)
        return dict(x)


def agregar(id: str, rutas: list[str]) -> dict:
    def fn(x):
        tiene = {_k(p) for p in x["agregadas"]}
        for r in rutas:
            if _k(r) not in tiene:
                tiene.add(_k(r))
                x["agregadas"].append(r)
        quitar = {_k(r) for r in rutas}
        x["sacadas"] = [p for p in x["sacadas"] if _k(p) not in quitar]
    return _modificar(id, fn)


def sacar(id: str, rutas: list[str], filas=None) -> dict:
    def fn(x):
        por_regla = set()
        if filas is not None:
            por_regla = {_k(f["path"]) for f in filas if _cumple(x, f)}
        sac = {_k(p) for p in x["sacadas"]}
        for r in rutas:
            k = _k(r)
            estaba = any(_k(p) == k for p in x["agregadas"])
            if estaba:
                x["agregadas"] = [p for p in x["agregadas"] if _k(p) != k]
            if (k in por_regla) if filas is not None else not estaba:
                if k not in sac:
                    sac.add(k)
                    x["sacadas"].append(r)
    return _modificar(id, fn)


def renombrar(pares: dict[str, str]) -> int:
    """{ruta vieja: ruta nueva}: actualiza las rutas a mano de todas las listas. Nunca lanza."""
    try:
        mapa = {_k(a): b for a, b in (pares or {}).items() if a and b}
        if not mapa or not _path().exists():
            return 0
        with _LOCK:
            listas = _leer()
            n = 0
            for x in listas:
                for campo in ("agregadas", "sacadas"):
                    nuevo = []
                    for p in x.get(campo) or []:
                        q = mapa.get(_k(p))
                        if q is not None and q != p:
                            n += 1
                            p = q
                        nuevo.append(p)
                    x[campo] = nuevo
            if n:
                _escribir(listas)
            return n
    except Exception:  # noqa: BLE001
        log.warning("No pude actualizar las rutas de las listas", exc_info=True)
        return 0


def renombrar_prefijo(viejo: str, nuevo: str) -> int:
    """Cambia el prefijo de carpeta en las rutas a mano (renombrar una carpeta de género). Nunca lanza."""
    try:
        a = _k(viejo).rstrip(os.sep) + os.sep
        pares = {}
        for x in cargar():
            for p in x["agregadas"] + x["sacadas"]:
                if _k(p).startswith(a):
                    pares[p] = nuevo.rstrip("\\/") + os.sep + p[len(a):]
        return renombrar(pares)
    except Exception:  # noqa: BLE001
        log.warning("No pude actualizar las rutas de las listas", exc_info=True)
        return 0


# ----------------------------------------------------------------- resolución
def filas_desde_tracks(root, tracks) -> list[dict]:
    from djhub.analyzer.track import genre_label
    root = Path(root)
    filas = []
    for p, r in tracks:
        p = Path(p)
        try:
            partes = p.relative_to(root).parts
        except ValueError:
            partes = ()
        filas.append({"path": str(p), "folder": partes[0] if len(partes) > 1 else "",
                      "subgenero": genre_label(r) or "", "name": p.stem})
    return filas


def _cumple(lista: dict, f: dict) -> bool:
    return f.get("folder") in (lista.get("carpetas") or []) or \
        (bool(f.get("subgenero")) and f["subgenero"] in (lista.get("subgeneros") or []))


def _artista(f: dict) -> str:
    n = f.get("name") or ""
    return n.split(" - ", 1)[0] if " - " in n else ""


def canciones(lista: dict, filas: list[dict]) -> list[str]:
    sacadas = {_k(p) for p in lista.get("sacadas") or []}
    regla = [f for f in filas if _cumple(lista, f) and _k(f["path"]) not in sacadas]
    regla.sort(key=lambda f: ((f.get("folder") or "").casefold(), _artista(f).casefold(), (f.get("name") or "").casefold()))
    out, vistos = [], set()
    for f in regla:
        if _k(f["path"]) not in vistos:
            vistos.add(_k(f["path"]))
            out.append(f["path"])
    por_ruta = {_k(f["path"]): f["path"] for f in filas}
    for p in lista.get("agregadas") or []:
        k = _k(p)
        if k in por_ruta and k not in vistos and k not in sacadas:
            vistos.add(k)
            out.append(por_ruta[k])
    return out


def resolver_todas(filas: list[dict]) -> list[tuple[dict, list[str]]]:
    return [(x, canciones(x, filas)) for x in cargar()]


def conteos_subgeneros(filas: list[dict]) -> dict[str, int]:
    c: dict[str, int] = {}
    for f in filas:
        if f.get("subgenero"):
            c[f["subgenero"]] = c.get(f["subgenero"], 0) + 1
    return c
