"""Vista de biblioteca: qué tiene cada canción (nombre limpio, género, BPM/energía/cues, exportada)
y procesar en lote las que falten, eligiendo los pasos."""
from __future__ import annotations

import contextlib
import os
import shutil
from pathlib import Path

from djhub.core import genres as G
from djhub.core import organizer as om
from djhub.core import pipeline

STEPS = ("nombre", "analisis", "cues", "genero", "exportar")


def _cache():
    from djhub import exporters
    return exporters.load_cache()


def name_ok(p: Path) -> bool:
    stem = p.stem
    return " - " in stem and om.clean_junk(stem) == stem and om.file_id(p.name) is None


def _is_fallback(folder: str) -> bool:
    return folder.casefold() in (om.C["genre"].get("fallback", "Sin clasificar").casefold(),
                                 om.C["default_genre"]["folder"].casefold())


def _top_folder(p: Path) -> str:
    """Carpeta de género de una canción: la de primer nivel dentro de la biblioteca (aunque esté en una subcarpeta)."""
    try:
        return p.resolve().relative_to(om.C["root"].resolve()).parts[0]
    except (ValueError, IndexError):
        return p.parent.name


def _suggest_folder(p: Path, v: dict, folder: str) -> str:
    """Carpeta sugerida para la canción ('' = dejarla donde está). Misma regla para la tabla y para catalogar."""
    if not v or not v.get("genero"):
        return ""
    if (v.get("carpeta_ok") or "").casefold() == folder.casefold() or (v.get("manual") or {}).get("carpeta"):
        return ""
    a, t = (p.stem.split(" - ", 1) + [""])[:2] if " - " in p.stem else ("", p.stem)
    sug, unsure, _ = om.route(a, t, {}, p.name, v["genero"], v.get("features"), str(p))
    # en 'Sin clasificar' siempre se sugiere la mejor carpeta (para poder catalogarla);
    # en las demás, solo si está seguro
    if (_is_fallback(folder) or not unsure) and sug.casefold() != folder.casefold():
        return sug
    return ""


def scan() -> dict:
    """-> {tracks: [...], counts: {...}, folders: [...]}"""
    from djhub.analyzer.library import ANALYSIS_VERSION
    root = om.C["root"]
    from djhub.analyzer import cache as acache
    all_files = [p for f in om.music_folders() for p in om.audio_files(root / f, recursive=True)]
    acache.relink(all_files, lambda f: om.read_info(f)["duration"])     # movidas a mano por fuera de la app
    cache = {os.path.normcase(k): v for k, v in _cache().items()}
    vdj_paths = _vdj_paths()
    vdj_keys = _vdj_keys()
    S = om.C["genre"]
    rows = []
    folders = om.music_folders()
    from djhub.analyzer import rekordbox_keys as rbk
    use_rb = rbk.enabled(om.C["raw"])
    rb_ok = rbk.available() and not rbk.load()["error"]
    from djhub import exporters as _exp
    rb_xml = _exp.xml_paths(om.C["raw"]) if _exp.target(om.C["raw"]) == "rekordbox" or rb_ok else set()
    for folder in folders:
        for p in om.audio_files(root / folder, recursive=True):
            v = cache.get(os.path.normcase(str(p)))
            if use_rb:
                v = rbk.apply(p, v or {}, om.C["raw"]) or None
            st = p.stat()
            fresh = bool(v) and v.get("version") == ANALYSIS_VERSION and v.get("size") == st.st_size
            analyzed = fresh and bool(v.get("cues") or v.get("bpm")) and not G.tempo_pendiente(v, folder, S)
            suggested = ""
            if analyzed and v.get("genero"):
                a, t = (p.stem.split(" - ", 1) + [""])[:2] if " - " in p.stem else ("", p.stem)
                suggested = _suggest_folder(p, v, folder)
            row = {"path": str(p), "folder": folder, "name": p.stem, "ext": p.suffix.lower(),
                   "name_ok": name_ok(p), "analyzed": analyzed,
                   "bpm": v.get("bpm") if analyzed else None, "energy": v.get("energia") if analyzed else None,
                   "cues": len(v.get("cues") or []) if analyzed else 0,
                   "preview_at": _preview_at(v) if analyzed else None,
                   "camelot": ((v or {}).get("key") or {}).get("camelot", "") if (fresh or ((v or {}).get("key") or {}).get("fuente")) else "",
                   "key_source": ((v or {}).get("key") or {}).get("fuente", "djhub"),
                   "keyname": ((v or {}).get("key") or {}).get("key", "") if fresh else "",
                   "key_vdj": vdj_keys.get(os.path.normcase(str(p))) or vdj_keys.get("__byname__", {}).get(p.name.casefold(), ""),
                   "genre": _label(v) if analyzed else "", "suggested": suggested,
                   "genre_ok": analyzed and bool(v.get("genero")) and (not suggested or suggested == folder),
                   "in_vdj": os.path.normcase(str(p)) in vdj_paths if vdj_paths is not None else None,
                   "in_rb": rbk.in_collection(p) if rb_ok else None,
                   "in_rb_xml": os.path.normcase(os.path.normpath(str(p))) in rb_xml,
                   "tags": list((v or {}).get("tags") or []),
                   "equivalente": (v or {}).get("equivalente"),
                   "dur": round(float((v or {}).get("duracion") or 0), 1), "size": st.st_size}
            from djhub.analyzer.key import compatible
            kconf = ((v or {}).get("key") or {}).get("confianza", 1) if fresh else 1
            manual_key = "key" in ((v or {}).get("manual") or {})
            row["key_doubt"] = bool(row["camelot"]) and not manual_key and (
                (row["key_vdj"] and not compatible(row["camelot"], row["key_vdj"])) or kconf < 0.02)
            row["key_agree"] = bool(row["camelot"] and row["key_vdj"] == row["camelot"])
            rows.append(row)
    counts = {"total": len(rows), "sin_analizar": sum(not r["analyzed"] for r in rows),
              "sin_tonalidad": sum(not r["camelot"] for r in rows),
              "sin_bpm": sum(not r["analyzed"] or not r["camelot"] for r in rows),
              "sin_cues": sum(not r["cues"] for r in rows),
              "key_dudosa": sum(r["key_doubt"] for r in rows),
              "nombre_sucio": sum(not r["name_ok"] for r in rows),
              "genero_distinto": sum(bool(r["analyzed"] and r["suggested"] and not r["genre_ok"]) for r in rows),
              "fuera_de_vdj": sum(r["in_vdj"] is False for r in rows),
              "fuera_de_rb": sum(r["in_rb"] is False for r in rows),
              "sin_exportar": sum(not r["in_vdj"] and not r["in_rb"] and not r["in_rb_xml"] for r in rows),
              "rb_por_importar": sum(bool(r["in_rb_xml"] and r["in_rb"] is False) for r in rows)}
    groups = find_dups(rows)
    counts["repetidas"] = sum(len(g) - 1 for g in groups)
    return {"tracks": rows, "counts": counts, "folders": folders, "vdj": vdj_paths is not None, "rb": rb_ok}


def _preview_at(v: dict) -> float:
    """Dónde empezar la escucha: el primer drop, o un tercio de la canción."""
    for c in v.get("cues") or []:
        if c["nombre"].startswith("Drop"):
            return round(c["pos"], 2)
    return round((v.get("duracion") or 0) / 3, 2)


def _label(v):
    from djhub.analyzer.track import genre_label
    return genre_label(v)


def _vdj_db() -> str:
    from djhub.analyzer import vdj
    return vdj.database_for(om.C["root"], (om.C["raw"].get("analyzer") or {}).get("virtualdj_db", ""))


def _vdj_keys() -> dict:
    """{ruta: Camelot} según el análisis de VirtualDJ (para comparar), si está configurado."""
    from djhub.analyzer.key import camelot_from_name
    db = _vdj_db()
    if not db:
        return {}
    import xml.etree.ElementTree as ET
    try:
        root = ET.parse(db).getroot()
    except ET.ParseError:
        return {}
    out, byname = {}, {}
    for s in root.findall("Song"):
        sc = s.find("Scan")
        if sc is not None and sc.get("Key"):
            cam = camelot_from_name(sc.get("Key"))
            out[os.path.normcase(s.get("FilePath", ""))] = cam
            byname.setdefault(os.path.basename(s.get("FilePath", "")).casefold(), set()).add(cam)
    # canciones que moviste y VirtualDJ todavía tiene con la ruta vieja: por nombre de archivo (si es único)
    out["__byname__"] = {k: next(iter(v)) for k, v in byname.items() if len(v) == 1}
    return out


def _vdj_paths():
    """Rutas que VirtualDJ ya tiene con energía escrita (User2), o None si no hay VirtualDJ configurado."""
    an = om.C["raw"].get("analyzer") or {}
    db = _vdj_db()
    if not db:
        return None
    import xml.etree.ElementTree as ET
    field = an.get("campo_energia", "User2")
    try:
        root = ET.parse(db).getroot()
    except ET.ParseError:
        return None
    out = set()
    for s in root.findall("Song"):
        t = s.find("Tags")
        if t is not None and t.get(field):
            out.add(os.path.normcase(s.get("FilePath", "")))
    return out


def process(R: pipeline.Run, paths: list[str], steps: list[str], target: str | None = None):
    """Procesa canciones que ya están en la biblioteca, solo con los pasos elegidos."""
    steps = [s for s in steps if s in STEPS] or list(STEPS)
    R.phase = "Preparando"
    review = om.load_review()
    files = [Path(p) for p in paths if Path(p).exists()]
    for p in files:
        a, t = p.stem.split(" - ", 1) if " - " in p.stem else ("", p.stem)
        R.add(str(p), a, t, playlist="", file=p.name, folder=p.parent.name)
    analyzer = None
    cache = {os.path.normcase(k): v for k, v in _cache().items()}
    try:
        from djhub.core import componentes
        sin_analisis = not componentes.instalado("analisis")    # solo se lee lo ya analizado
        need_analysis = ("analisis" in steps or "cues" in steps or "genero" in steps) and not sin_analisis
        futures = {}
        if need_analysis:
            from djhub.analyzer.track import Analyzer
            analyzer = Analyzer(log=om.say)
            for p in files:
                v = cache.get(os.path.normcase(str(p)))
                if (("analisis" in steps and (not v or not v.get("bpm") or "genero" not in v
                                              or G.tempo_pendiente(v, _top_folder(p), om.C["genre"])))
                        or ("cues" in steps and not (v or {}).get("cues") and not (v or {}).get("cues_auto"))
                        or (not v and "genero" in steps)):
                    futures[str(p)] = analyzer.submit(p)
                    R.set(str(p), step="En cola para analizar")
        key_futs, kpool = {}, None
        if "analisis" in steps and not sin_analisis:      # la key va con BPM y energía
            from concurrent.futures import ProcessPoolExecutor
            from djhub.analyzer.track import _key_only
            kpool = ProcessPoolExecutor(max_workers=max(1, min(6, (os.cpu_count() or 2) - 2)))
            for p in files:
                v = cache.get(os.path.normcase(str(p)))
                if str(p) not in futures and not (v or {}).get("key"):
                    key_futs[str(p)] = kpool.submit(_key_only, str(p))
        R.phase = "Procesando biblioteca"
        for p in files:
            key = str(p)
            R.set(key, pipeline.WORKING, "Revisando")
            v = cache.get(os.path.normcase(key))
            try:
                if key in futures:
                    R.set(key, step="Analizando (BPM, energía, key" + (" y hot cues)" if "cues" in steps else ")"))
                    old = cache.get(os.path.normcase(key)) or {}
                    v = analyzer.finish(p, futures[key].result(), _top_folder(p))
                    from djhub.analyzer.library import carry_over
                    carry_over(old, v)               # lo editado a mano, la carpeta elegida y las etiquetas sobreviven
                    if "cues" not in steps:          # no tocar los cues (los que había se conservan)
                        v = {**v, "cues": old.get("cues") or [], "cues_auto": v.get("cues") or []}
                    analyzer.store(p, v)
                elif "cues" in steps and v and not v.get("cues") and v.get("cues_auto"):
                    # el análisis ya los había calculado: solo se aplican (sin volver a analizar)
                    R.set(key, step="Poniendo hot cues")
                    from djhub.analyzer import cache as acache
                    nk, auto = os.path.normcase(key), v["cues_auto"]
                    def _set_cues(c, nk=nk, auto=auto):
                        for x in c:
                            if os.path.normcase(x) == nk:
                                c[x]["cues"] = auto
                    acache.update(_set_cues)
                    v = {**v, "cues": auto}
                if key in key_futs:
                    R.set(key, step="Detectando tonalidad")
                    k = key_futs[key].result()
                    from djhub.analyzer import cache as acache
                    nk = os.path.normcase(key)
                    def _set_key(c, k=k, nk=nk, path=key):
                        hit = [x for x in c if os.path.normcase(x) == nk]
                        if hit:
                            c[hit[0]]["key"] = k
                        else:                       # canción sin analizar: entrada mínima solo con la tonalidad
                            from djhub.analyzer.library import ANALYSIS_VERSION
                            st = Path(path).stat()
                            c[path] = {"version": ANALYSIS_VERSION, "size": st.st_size, "mtime": st.st_mtime, "key": k}
                    acache.update(_set_key)
                    v = {**(v or {}), "key": k}
                if v:
                    R.set(key, bpm=v.get("bpm"), energy=v.get("energia"), genre=_label(v), cues=len(v.get("cues") or []),
                          camelot=(v.get("key") or {}).get("camelot", ""))
                info = om.read_info(p)
                a, t = (p.stem.split(" - ", 1) if " - " in p.stem else ("", p.stem))
                if "nombre" in steps:
                    R.set(key, step="Limpiando nombre y tags")
                    base = {**info, "title": p.stem if " - " in p.stem else (info["title"] or p.stem)}
                    a, t, _ = om.resolve_names(p, base, {})
                    new = p.with_name(om.safe_name((a + " - " if a else "") + t) + p.suffix.lower())
                    g = om.genre_by_folder(p.parent.name)
                    om.write_tags(p, a, t, g.get("tag", ""))
                    if new != p and not new.exists():
                        p.rename(new)
                        om.moved_cache(Path(key), new)
                        p = new
                    else:
                        om.moved_cache(p, p)
                    R.set(key, artist=a, title=t, file=p.name)
                if "genero" in steps and v and v.get("genero"):
                    cur = _top_folder(p)
                    # misma sugerencia que ve el usuario en la tabla (respeta carpeta_ok y movidas a mano)
                    folder = _suggest_folder(p, v, cur)
                    if not folder:
                        if _is_fallback(cur) and not v.get("carpeta_ok") and not (v.get("manual") or {}).get("carpeta"):
                            f2, ambiguous, why = om.route(a, t, info, p.name, v["genero"], v.get("features"), str(p))
                            if ambiguous:
                                om.add_review(review, {"type": "genre", "path": str(p), "name": p.stem, "why": why,
                                                       "suggested": f2, "options": om.folder_options(), "playlist": "Biblioteca"})
                                R.set(key, pipeline.REVIEW, "Género dudoso: revísalo")
                                continue
                        R.set(key, pipeline.DONE, "Género: se queda", folder=cur, file=p.name)
                        R.done_paths.append(str(p))
                        continue
                    if folder != cur:
                        dest = om.C["root"] / folder / p.name
                        if dest.exists():
                            R.set(key, pipeline.ERROR, f"Ya existe en {folder}")
                            continue
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        om.write_tags(p, a, t, om.genre_by_folder(folder).get("tag", ""))
                        shutil.move(str(p), str(dest))
                        om.moved_cache(p, dest)
                        p = dest
                    R.set(key, folder=folder)
                R.set(key, pipeline.DONE, "Lista", file=p.name)
                R.done_paths.append(str(p))
            except Exception as ex:  # noqa: BLE001
                R.set(key, pipeline.ERROR, "Error", detail=str(ex)[:160])
        om.save_review(review)
        om.collection_index()
        if "analisis" in steps:
            pipeline.compartir_auto(R.done_paths)
        if "exportar" in steps:
            pipeline.vdj_stage(R, target=target)
        R.phase = "Terminado"
    except Exception as e:  # noqa: BLE001
        R.error, R.phase = f"{type(e).__name__}: {e}", "Error"
    finally:
        if analyzer:
            analyzer.close()
        if key_futs:
            kpool.shutdown(wait=False, cancel_futures=True)
        import time
        R.finished = time.time()
        pipeline.notify_done(R)


# ------------------------------------------------------------- edición a mano
EDITABLE = ("artist", "title", "folder", "bpm", "energy", "subgenre", "cues")


def known_styles() -> list[str]:
    """Sugerencias para las etiquetas de subgénero: estilos electrónicos de MAEST + los ya usados."""
    import json
    from djhub import config as hubcfg
    out = set()
    try:
        labels = json.loads((hubcfg.data_dir() / "maest_labels.json").read_text("utf-8")).values()
        out |= {x.split("---", 1)[1] for x in labels if x.startswith("Electronic---")}
    except Exception:
        pass
    for v in _cache().values():
        out |= {x.strip() for x in _label(v).split(" / ") if x.strip()}
    return sorted(out, key=str.casefold)


def track_detail(path: str) -> dict:
    """Todo lo editable de una canción (para el editor de la Biblioteca)."""
    p = Path(path)
    v = {os.path.normcase(k): x for k, x in _cache().items()}.get(os.path.normcase(str(p))) or {}
    a, t = p.stem.split(" - ", 1) if " - " in p.stem else ("", p.stem)
    cues = {c["slot"]: c for c in v.get("cues") or []}
    names = ["Intro", "Entrada", "Break 1", "Drop 1", "Break 2", "Drop 2", "Drop 3", "Outro"]
    return {"path": str(p), "artist": a, "title": t, "folder": p.parent.name, "bpm": v.get("bpm"),
            "energy": v.get("energia"), "subgenre": _label(v) if v else "", "duration": v.get("duracion"),
            "camelot": (v.get("key") or {}).get("camelot", ""), "tags": list(v.get("tags") or []),
            "genre": _label(v) if v else "", "keyname": (v.get("key") or {}).get("key", ""),
            "manual": sorted((v.get("manual") or {}).keys()), "folders": om.folder_options(), "styles": known_styles(),
            "cues": [{"slot": i, "nombre": cues[i]["nombre"] if i in cues else names[i - 1],
                      "pos": round(cues[i]["pos"], 3) if i in cues else None} for i in range(1, 9)]}


def edit(path: str, ch: dict) -> dict:
    """Aplica cambios hechos a mano: renombra/mueve el archivo, reescribe tags y actualiza el análisis.
    Lo editado queda marcado como manual y no lo pisa un reanálisis."""
    from djhub.analyzer.library import ANALYSIS_VERSION, save_json
    from djhub import config as hubcfg
    p = Path(path)
    root = om.C["root"]
    try:
        p.resolve().relative_to(root.resolve())
    except ValueError:
        return {"ok": False, "error": "La canción no está en tu biblioteca"}
    if not p.exists():
        return {"ok": False, "error": "El archivo ya no existe"}
    a0, t0 = p.stem.split(" - ", 1) if " - " in p.stem else ("", p.stem)
    artist = om.fix_artist(ch["artist"].strip()) if "artist" in ch else a0
    title = (ch.get("title") or "").strip() or t0 if "title" in ch else t0
    folder = om.safe_name(ch["folder"].strip()) if ch.get("folder") else p.parent.name
    dest = root / folder / (om.safe_name((artist + " - " if artist else "") + title) + p.suffix.lower())
    if dest != p and dest.exists():
        return {"ok": False, "error": f"Ya existe {dest.parent.name}/{dest.name}"}
    if (artist, title) != (a0, t0) or folder != p.parent.name or ch.get("retag"):
        om.write_tags(p, artist, title, om.genre_by_folder(folder).get("tag", ""))
    if dest != p:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(p), str(dest))
    from djhub.analyzer import cache as acache
    current = acache.load()
    key = next((k for k in current if os.path.normcase(k) == os.path.normcase(str(p))), None)
    v = dict(current[key]) if key else {"version": ANALYSIS_VERSION, "cues": []}
    manual = dict(v.get("manual") or {})
    if ch.get("bpm") not in (None, "") and round(float(ch["bpm"]), 2) != v.get("bpm"):
        v["bpm"] = round(float(ch["bpm"]), 2)
        manual["bpm"] = True
    if ch.get("energy") not in (None, "") and int(ch["energy"]) != v.get("energia"):
        v["energia"] = max(1, min(10, int(ch["energy"])))
        manual["energia"] = True
    if "subgenre" in ch and (ch["subgenre"] or "").strip() != _label({k: x for k, x in v.items() if k != "subgenero_manual"}):
        if (ch["subgenre"] or "").strip():
            v["subgenero_manual"] = ch["subgenre"].strip()
            manual["subgenero_manual"] = True
        else:
            v.pop("subgenero_manual", None)
            manual.pop("subgenero_manual", None)
    if (ch.get("camelot") or "").strip():
        from djhub.analyzer.key import camelot_from_name, NOTES
        txt = ch["camelot"].strip().upper().replace(" ", "")
        import re as _re
        m = _re.fullmatch(r"(1[0-2]|[1-9])([AB])", txt)
        cam = f"{m.group(1)}{m.group(2)}" if m else camelot_from_name(ch["camelot"].strip())
        if not cam:
            raise ValueError("tonalidad: usa Camelot (8A) o nota (Am, F#)")
        if cam != (v.get("key") or {}).get("camelot"):
            v["key"] = {**(v.get("key") or {}), "camelot": cam, "key": _camelot_to_name(cam)}
            manual["key"] = True
    if isinstance(ch.get("cues"), list):
        cues = [{"slot": int(c["slot"]), "nombre": (c.get("nombre") or f"Cue {c['slot']}").strip()[:32],
                 "pos": round(float(c["pos"]), 6)} for c in ch["cues"] if c.get("pos") not in (None, "")]
        cues = sorted(cues, key=lambda c: c["slot"])
        old = [(c["slot"], c["nombre"], round(c["pos"], 2)) for c in v.get("cues") or []]
        if [(c["slot"], c["nombre"], round(c["pos"], 2)) for c in cues] != old:
            v["cues"] = cues
            manual["cues"] = True
    if isinstance(ch.get("tags"), list):
        tags = clean_tags(ch["tags"])
        if tags != list(v.get("tags") or []):
            if tags:
                v["tags"] = tags
                manual["tags"] = True
            else:
                v.pop("tags", None)
                manual.pop("tags", None)
    if folder != p.parent.name:
        manual["carpeta"] = True          # carpeta elegida a mano: "Catalogar género" no la deshace
        v["carpeta_ok"] = folder
    st = dest.stat()
    v.update(size=st.st_size, mtime=st.st_mtime, manual=manual)
    if ch.get("folder"):
        v["carpeta_ok"] = folder          # la elegiste tú: no volver a sugerir otra
    v.setdefault("version", ANALYSIS_VERSION)


    def fn(c):
        if key is not None:
            c.pop(key, None)
        c[str(dest)] = v
    acache.update(fn)
    if dest != p:
        from djhub.core import listas
        listas.renombrar({str(p): str(dest)})        # las listas siguen a la canción
        pipeline.compartir_al_mover([(p, dest)])     # Sharing: de carpeta no subida a subida -> a la cola
    return {"ok": True, "path": str(dest)}


def clean_tags(tags) -> list[str]:
    """Tags libres (warmup, vocal, peak…): sin repetidas, sin '#', máx. 24 caracteres."""
    out, seen = [], set()
    for t in tags or []:
        t = str(t).strip().lstrip("#").strip()[:24]
        if t and t.casefold() not in seen:
            seen.add(t.casefold())
            out.append(t)
    return out[:20]


def known_tags() -> list[str]:
    out = {}
    for v in _cache().values():
        for t in v.get("tags") or []:
            out.setdefault(t.casefold(), t)
    return sorted(out.values(), key=str.casefold)


_COVERS: dict = {}


def cover(path: str, size: int = 0):
    """Carátula embebida en el archivo -> (bytes, mime) o None. size>0: miniatura JPEG (si hay Pillow)."""
    p = Path(path)
    try:
        p.resolve().relative_to(om.C["root"].resolve())
    except (ValueError, OSError):
        return None
    if not p.is_file():
        return None
    key = (os.path.normcase(str(p)), p.stat().st_mtime, size)
    if key in _COVERS:
        return _COVERS[key]
    data = None
    try:
        import mutagen
        f = mutagen.File(str(p))
        tags = getattr(f, "tags", None)
        if f is not None and getattr(f, "pictures", None):
            data = (f.pictures[0].data, f.pictures[0].mime or "image/jpeg")
        elif tags is not None and "covr" in tags and tags["covr"]:
            c = tags["covr"][0]
            data = (bytes(c), "image/png" if getattr(c, "imageformat", 13) == 14 else "image/jpeg")
        elif tags is not None and hasattr(tags, "getall") and tags.getall("APIC"):
            a = tags.getall("APIC")[0]
            data = (a.data, a.mime or "image/jpeg")
    except Exception:
        data = None
    if data is None and p.suffix.lower() in (".mp3", ".wav", ".aiff", ".aif"):
        try:                                            # archivos que mutagen.File no reconoce pero tienen ID3
            from mutagen.id3 import ID3
            a = ID3(str(p)).getall("APIC")
            data = (a[0].data, a[0].mime or "image/jpeg") if a else None
        except Exception:
            data = None
    if data and size:
        try:
            import io
            from PIL import Image
            im = Image.open(io.BytesIO(data[0])).convert("RGB")
            im.thumbnail((size, size))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=84)
            data = (buf.getvalue(), "image/jpeg")
        except Exception:
            pass
    if len(_COVERS) > 1500:
        _COVERS.clear()
    _COVERS[key] = data
    return data


def _camelot_to_name(cam: str) -> str:
    from djhub.analyzer.key import CAMELOT_MAJOR, CAMELOT_MINOR, NOTES
    n, mode = int(cam[:-1]), cam[-1]
    table = CAMELOT_MINOR if mode == "A" else CAMELOT_MAJOR
    tonic = next(t for t, num in table.items() if num == n)
    return NOTES[tonic] + ("m" if mode == "A" else "")


# ------------------------------------------------------------------ repetidas
def _dup_ok_path() -> Path:
    return om.C["cfgdir"] / "repetidas_ok.json"


def _dup_ok() -> list[set]:
    import json
    try:
        return [set(g) for g in json.loads(_dup_ok_path().read_text("utf-8"))]
    except (OSError, ValueError):
        return []


def find_dups(rows: list[dict]) -> list[list[dict]]:
    """Agrupa copias de la misma canción (misma regla que al descargar: título y versión iguales,
    artista compatible y duración parecida). Marca cada fila con row["dup"] = id del grupo."""
    from collections import defaultdict
    tol = om.C["cfg"].get("dup_tolerance_s", 2)
    buckets = defaultdict(list)
    for r in rows:
        r["dup"] = ""
        stem = Path(r["path"]).stem
        a, t = stem.split(" - ", 1) if " - " in stem else ("", stem)
        try:
            a, t = om.strip_artist_prefix(om.fix_artist(om.asciify(a)), om.clean_junk(t))
        except Exception:
            pass
        e = om.make_entry(a, t, r.get("dur") or 0)
        if e["core"]:
            buckets[(e["core"], e["ver"])].append((r, e))

    def same(x, y):
        if x["artists"] and y["artists"] and not (x["artists"] & y["artists"]):
            return False
        if x["dur"] and y["dur"]:
            return abs(x["dur"] - y["dur"]) <= tol
        return bool(x["artists"] and y["artists"])          # sin duración: solo si el artista coincide

    ok = _dup_ok()
    groups = []
    for lst in buckets.values():
        if len(lst) < 2:
            continue
        parent = list(range(len(lst)))

        def root(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i
        for i in range(len(lst)):
            for j in range(i + 1, len(lst)):
                if same(lst[i][1], lst[j][1]):
                    parent[root(j)] = root(i)
        by = defaultdict(list)
        for i, (r, _) in enumerate(lst):
            by[root(i)].append(r)
        for g in by.values():
            keys = {os.path.normcase(r["path"]) for r in g}
            if len(g) > 1 and not any(keys <= k for k in ok):
                groups.append(g)
    for n, g in enumerate(groups, 1):
        for r in g:
            r["dup"] = f"d{n}"
    return groups


def dup_keep(paths: list[str]) -> dict:
    """"Conservar todas": este grupo no vuelve a aparecer como repetidas."""
    import json
    keys = sorted({os.path.normcase(p) for p in paths})
    if len(keys) < 2:
        return {"ok": False, "error": "Elige al menos dos canciones"}
    ok = [sorted(g) for g in _dup_ok()]
    ok.append(keys)
    _dup_ok_path().write_text(json.dumps(ok, ensure_ascii=False, indent=1), "utf-8")
    return {"ok": True}


def delete(paths: list[str]) -> dict:
    """Mueve canciones a la papelera (_papelera/<fecha>); nunca borra de verdad."""
    from djhub.analyzer import cache as acache
    root = om.C["root"].resolve()
    done, errors, moved = [], [], {}
    for raw in paths:
        p = Path(raw)
        try:
            p.resolve().relative_to(root)
        except ValueError:
            errors.append(f"{p.name}: no está en tu biblioteca")
            continue
        if not p.exists():
            errors.append(f"{p.name}: el archivo ya no existe")
            continue
        try:
            moved[str(p)] = str(om.trash_file(p))
            done.append(os.path.normcase(str(p)))
        except OSError as e:
            errors.append(f"{p.name}: {e}")
    if done:
        gone = set(done)
        to_trash = {os.path.normcase(o): t for o, t in moved.items()}
        kept = {}

        def fn(c):
            for k in [k for k in c if os.path.normcase(k) in gone]:
                kept[to_trash[os.path.normcase(k)]] = c.pop(k, None)      # el análisis se guarda aparte: "Deshacer" lo devuelve
        acache.update(fn)
        _trash_cache_save(kept)
        from djhub.core import listas
        listas.renombrar({o: t for o, t in moved.items()})
        try:
            om.collection_index()
        except Exception:
            pass
    return {"ok": True, "deleted": len(done), "errors": errors, "moved": moved}


def _fresh(v: dict, path: str):
    with contextlib.suppress(OSError):
        st = Path(path).stat()
        v.update(size=st.st_size, mtime=st.st_mtime)


def _trash_cache_path() -> Path:
    return om.C["cfgdir"] / "papelera_analisis.json"


def _trash_cache_save(kept: dict):
    """Análisis (BPM, energía, key, cues) de lo que se movió a la papelera, por ruta en la papelera."""
    kept = {k: v for k, v in kept.items() if v}
    if not kept:
        return
    try:
        d = om.jload(_trash_cache_path(), {})
        d.update(kept)
        om.jsave(_trash_cache_path(), d)
    except OSError:
        pass


def undo(moved: dict) -> dict:
    """Deshace borrar/mover: devuelve cada archivo de su ruta actual (`moved` = {original: actual}) a la original.
    Nunca pisa ni borra: si el destino ya existe o el archivo no está, lo salta y lo informa."""
    from djhub.analyzer import cache as acache
    root = om.C["root"].resolve()
    srcs = [root] + ([om.C["trash"].resolve()] if om.C.get("trash") else [])     # la papelera puede estar fuera de la biblioteca
    back, skipped, vuelta = {}, [], {}
    for orig, cur in (moved or {}).items():
        o, c = Path(orig), Path(cur)
        try:
            o.resolve().relative_to(root)
            if not any(c.resolve().is_relative_to(b) for b in srcs):
                raise ValueError
        except (ValueError, OSError):
            skipped.append(f"{o.name}: fuera de tu biblioteca")
            continue
        if not c.is_file():
            skipped.append(f"{o.name}: el archivo ya no está en {c.parent.name}")
        elif o.exists():
            skipped.append(f"{o.name}: ya existe en {o.parent.name}")
        else:
            try:
                o.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(c), str(o))
                back[os.path.normcase(str(c))] = str(o)
                vuelta[str(c)] = str(o)
            except OSError as e:
                skipped.append(f"{o.name}: {e}")
    if back:
        try:
            side = om.jload(_trash_cache_path(), {})
        except OSError:
            side = {}
        saved = {os.path.normcase(k): (k, v) for k, v in side.items()}

        def fn(cc):
            for k in [k for k in cc if os.path.normcase(k) in back]:      # movido dentro de la biblioteca: cambia la clave
                v = cc.pop(k)
                _fresh(v, back[os.path.normcase(k)])
                cc[back[os.path.normcase(k)]] = v
            for nk, dest in back.items():                                 # sacado de la papelera: vuelve su análisis
                if nk in saved and dest not in cc:
                    v = dict(saved[nk][1])
                    _fresh(v, dest)
                    cc[dest] = v
        acache.update(fn)
        from djhub.core import listas
        listas.renombrar(vuelta)
        if any(nk in saved for nk in back):
            for nk in back:
                if nk in saved:
                    side.pop(saved[nk][0], None)
            with contextlib.suppress(OSError):
                om.jsave(_trash_cache_path(), side)
        try:
            om.collection_index()
        except Exception:
            pass
    return {"ok": True, "restored": len(back), "skipped": skipped, "moved": back}


def dismiss(paths: list[str]) -> int:
    """Descarta la recomendación de carpeta: la carpeta actual de cada canción queda como correcta."""
    from djhub.analyzer import cache as acache
    want = {os.path.normcase(p): _top_folder(Path(p)) for p in paths}

    def fn(c):
        n = 0
        for k, v in c.items():
            f = want.get(os.path.normcase(k))
            if f is not None:
                v["carpeta_ok"] = f
                n += 1
        return n
    return acache.update(fn)


def bulk_edit(paths: list[str], ch: dict) -> dict:
    """Mismo cambio para varias canciones (carpeta, subgénero, energía). Lo vacío no se toca."""
    add = [t.strip() for t in ch.get("tags_add") or [] if t.strip()]
    rem = {t.strip().casefold() for t in ch.get("tags_remove") or [] if t.strip()}
    madd = clean_tags(ch.get("mytags_add"))
    mrem = {t.casefold() for t in clean_tags(ch.get("mytags_remove"))}
    ch = {k: v for k, v in ch.items() if k in ("folder", "subgenre", "energy", "artist") and v not in (None, "")}
    ok, errors, moved = 0, [], {}
    for p in paths:
        one = dict(ch)
        if add or rem:                                  # etiquetas de subgénero: añadir / quitar en cada canción
            cur = [t for t in track_detail(p)["subgenre"].split(" / ") if t.strip()]
            cur = [t for t in cur if t.casefold() not in rem]
            cur += [t for t in add if t.casefold() not in {c.casefold() for c in cur}]
            one["subgenre"] = " / ".join(cur)
        if madd or mrem:                                # tags libres
            cur = [t for t in track_detail(p)["tags"] if t.casefold() not in mrem]
            one["tags"] = cur + [t for t in madd if t.casefold() not in {c.casefold() for c in cur}]
        r = edit(p, one)
        if r["ok"]:
            ok += 1
            if os.path.normcase(r["path"]) != os.path.normcase(p):
                moved[p] = r["path"]
        else:
            errors.append(f"{Path(p).name}: {r['error']}")
    return {"ok": True, "edited": ok, "errors": errors[:10], "moved": moved}
