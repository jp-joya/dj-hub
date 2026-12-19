"""Analizador de biblioteca: energía, subgénero y hot cues (antes djtag).

Uso:
    python -m djhub analyze                 analiza lo nuevo/cambiado y escribe en VirtualDJ
    python -m djhub analyze --no-escribir   solo analiza (actualiza data/analisis.json y reporte.csv)
    python -m djhub analyze --forzar-cues   reemplaza también cues que pusiste a mano
    python -m djhub analyze --recalibrar    recalcula la escala de energía con toda la biblioteca
    python -m djhub analyze --sin-genero    no usa el modelo de género (más rápido, sin GPU)

La carpeta de música es `music_root` de la configuración; las opciones propias
del analizador van en la sección "analyzer".
"""
import argparse
import csv
import json
import os
import sys
import time
import traceback
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

from djhub import config as hubcfg
from djhub.analyzer import audio, energy, vdj   # `structure` (librosa) se importa dentro de las funciones

ANALYSIS_VERSION = 2
AUDIO_EXT = {".mp3", ".m4a", ".aac", ".opus", ".ogg", ".flac", ".wav", ".aiff", ".aif"}
DEFAULT_CONFIG = {
    "excluir_carpetas": [],
    "virtualdj_db": "",
    "campo_genero": "User1",
    "campo_energia": "User2",
    "formato_energia": "{:02d}",
    "genero": True,
    "escribir_cues": True,
    "sobrescribir_bpm_key": False,   # poner en VirtualDJ el BPM/grid y la tonalidad de DJ hub
    "procesos": 0,
}



def carry_over(prev: dict, r: dict):
    """Lo que un reanálisis no debe perder de la entrada anterior: escrito en VirtualDJ, género, lo editado a
    mano y la marca de equivalente de YouTube."""
    if "escrito_vdj" in prev:
        r["escrito_vdj"] = prev["escrito_vdj"]
    if "genero" not in r and "genero" in prev:
        r["genero"] = prev["genero"]
    for mk in prev.get("manual") or {}:          # lo editado a mano sobrevive al reanálisis
        r[mk] = prev.get(mk)
    if prev.get("manual"):
        r["manual"] = prev["manual"]
    if prev.get("equivalente"):                   # la marca de «bajada de YouTube» también sobrevive
        r["equivalente"] = prev["equivalente"]
    for k in ("carpeta_ok", "compartida", "tags"):   # la carpeta que elegiste, lo bajado de Sharing y tus etiquetas
        if k in prev and k not in r:
            r[k] = prev[k]

def log(*a):
    print(*a, flush=True)


def load_json(p, default):
    p = Path(p)
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return default


def save_json(p, data):
    p = Path(p)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    hubcfg.reemplazar(tmp, p)


def list_audio(root, exclude):
    root = Path(root)
    ex = {e.lower() for e in exclude}
    out = []
    for d, dirs, names in os.walk(root):
        if Path(d) == root:
            dirs[:] = [x for x in dirs if x.lower() not in ex]
        dirs[:] = [x for x in dirs if not x.startswith((".", "_"))]  # _descargas, _papelera...
        out += [Path(d) / n for n in names if Path(n).suffix.lower() in AUDIO_EXT]
    return sorted(out)


def structure_job(path, grid, rango=None, con_key=True):
    """Corre en un proceso aparte (CPU). `rango`: BPM del género, si ya se conoce (core/genres.py)."""
    from djhub.analyzer import structure
    y = audio.load(path, structure.SR)
    r = structure.analyze(y, grid=grid, rango=rango)
    if con_key:
        from djhub.analyzer import key
        try:
            r["key"] = key.detect(y, structure.SR)
        except Exception:
            pass
    return r


def genre_settings():
    """Ajustes de género de la configuración (familias, carpetas...)."""
    from djhub.core import genres
    return genres.settings(hubcfg.load_raw({}) or {})


def ajustar_tempo(r, carpeta, S, rehacer):
    """El género se sabe después de la estructura. Con la familia ya conocida (carpeta o estilos) y con rango,
    siempre se vuelve a calcular la estructura con el rango (`rehacer(rango)` -> estructura nueva, que conserva el género y la tonalidad de `r`). Marca `tempo_revisado` (para no repetirlo) y `bpm_dudoso`."""
    from djhub.core import genres
    fam = genres.tempo_family(carpeta, r.get("genero"), S)
    rango = genres.RANGOS_BPM.get(fam)
    if rango:
        if "bpm" in (r.get("manual") or {}):
            return r
        try:
            nuevo = rehacer(rango)
        except Exception:               # sin el ajuste se queda el BPM de siempre, pero no es fiable
            r["bpm_dudoso"] = True
            return r
        for k in ("genero", "key"):
            if k in r:
                nuevo[k] = r[k]
        r = nuevo
        r["tempo_revisado"] = fam
    elif genres.tempo_dudoso(fam, r.get("bpm")):
        r["bpm_dudoso"] = True
    return r


def top_folder(p, music):
    """Carpeta de primer nivel de `p` dentro de la música ('' si está suelta)."""
    try:
        parts = Path(p).relative_to(music).parts
    except ValueError:
        return ""
    return parts[0] if len(parts) > 1 else ""


def add_genre(path, r):
    from djhub.analyzer import genre
    y16 = audio.load(path, genre.SR)
    drops = [c["pos"] for c in r["cues"] if c["nombre"].startswith(("Drop", "Entrada"))]
    centers = drops[:3] or [r["duracion"] * 0.5]
    r["genero"] = genre.classify(y16, centers)


def load_config():
    raw = hubcfg.load_raw({}) or {}
    cfg = {**DEFAULT_CONFIG, **(raw.get("analyzer") or {})}
    cfg["carpeta_musica"] = raw.get("music_root", "")
    return cfg


def main(argv=None):
    ap = argparse.ArgumentParser(prog="djhub analyze", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--musica", help="carpeta de música (por defecto la de config.json)")
    ap.add_argument("--vdj", help="ruta a database.xml de VirtualDJ")
    ap.add_argument("--no-escribir", action="store_true", help="no tocar VirtualDJ")
    ap.add_argument("--forzar-cues", action="store_true", help="reemplazar también cues manuales")
    ap.add_argument("--reanalizar", action="store_true", help="ignorar caché y analizar todo")
    ap.add_argument("--recalibrar", action="store_true", help="recalcular escala de energía")
    ap.add_argument("--sin-genero", action="store_true")
    ap.add_argument("--limite", type=int, default=0, help="analizar máximo N canciones (pruebas)")
    ap.add_argument("--solo-escribir", action="store_true", help="no analizar nada nuevo: solo escribir en VirtualDJ")
    ap.add_argument("--sin-cues", action="store_true", help="no escribir hot cues en VirtualDJ")
    ap.add_argument("--sobrescribir-bpm-key", action="store_true",
                    help="reemplazar en VirtualDJ el BPM/grid y la tonalidad por los de DJ hub")
    ap.add_argument("--mapear", help=argparse.SUPPRESS)  # "D:\\Musica=/ruta/local" para pruebas
    args = ap.parse_args(argv)

    cfg = load_config()
    data_dir = hubcfg.data_dir()
    cache_path, cal_path = data_dir / "analisis.json", data_dir / "calibracion_energia.json"
    from djhub.analyzer import cache as acache
    cache = acache.load()
    touched = set()

    def flush(keys=None):
        """Guarda solo las entradas que este proceso cambió, sobre la caché fresca."""
        ks = touched if keys is None else keys
        acache.merge({k: cache[k] for k in ks if k in cache})

    if not (args.musica or cfg["carpeta_musica"]):
        log("Falta music_root en la configuración. Abre la app para configurarla.")
        return 1
    music = Path(args.musica or cfg["carpeta_musica"])
    db_path = Path(args.vdj or vdj.database_for(music, cfg["virtualdj_db"]) or "__sin_virtualdj__")
    if not args.vdj and cfg["virtualdj_db"] and str(db_path) != cfg["virtualdj_db"] and db_path.exists():
        log(f"VirtualDJ guarda las canciones de {music.drive} en {db_path}: uso esa (la configurada es de otro disco).")
    from djhub.core import componentes
    use_genre = cfg["genero"] and not args.sin_genero and componentes.instalado("genero")

    def to_db(p):  # ruta tal como la guarda VirtualDJ
        if args.mapear:
            win, loc = args.mapear.split("=", 1)
            return win + str(p)[len(loc):].replace("/", "\\")
        return str(p)

    db = None
    if db_path.exists():
        db = vdj.VdjDatabase(db_path)
        log(f"VirtualDJ: {len(db.songs)} canciones en {db_path}")
    else:
        log(f"(No encontré {db_path}; solo analizo)")

    files = list_audio(music, cfg["excluir_carpetas"])
    n_rel = acache.relink([to_db(p) for p in files] if not args.mapear else [])
    if n_rel:
        cache = acache.load()
        log(f"  {n_rel} canciones movidas a mano reconectadas con su análisis")

    def exists_db(dbp):  # ¿existe en disco una ruta guardada por VirtualDJ?
        if args.mapear:
            win, loc = args.mapear.split("=", 1)
            if not dbp.lower().startswith(win.lower()):
                return True  # fuera de la carpeta mapeada: no arriesgar
            return Path(loc + dbp[len(win):].replace("\\", "/")).exists()
        return os.path.exists(dbp)

    if db:
        for p in files:
            db.relink(to_db(p), p.stat().st_size, exists_db)
        if getattr(db, "relinked", 0):
            log(f"  {db.relinked} canciones movidas reconectadas con su historial de VirtualDJ")
    from djhub.core import genres
    gS = genre_settings()
    todo = []
    for p in files:
        st = p.stat()
        c = cache.get(to_db(p))
        if args.reanalizar or not c or c.get("version") != ANALYSIS_VERSION or \
                c.get("size") != st.st_size or abs(c.get("mtime", 0) - st.st_mtime) > 1 or \
                (use_genre and "genero" not in c) or genres.tempo_pendiente(c, top_folder(p, music), gS):
            todo.append(p)
    if args.limite:
        todo = todo[:args.limite]
    if args.solo_escribir:
        todo = []
    log(f"{len(files)} canciones en {music} — {len(todo)} por analizar")
    if todo:
        try:
            componentes.exigir("analisis")
        except componentes.ComponenteFaltante as e:
            log(f"{e}: instálalo desde la app (Descargar canciones) o con setup.bat.")
            return 1

    if use_genre and todo:
        try:
            from djhub.analyzer import genre
            genre.ONNX_DIR = str(data_dir)
            log("Cargando modelo de género (la primera vez se descarga ~350 MB)...")
            genre.load_model()
            log(f"  listo ({genre._device})")
        except Exception as e:
            log(f"  No pude cargar el modelo de género: {e}\n  Sigo sin género.")
            use_genre = False

    t0, errors = time.time(), []
    n_proc = cfg.get("procesos") or max(1, min(6, (os.cpu_count() or 2) - 2))
    with ProcessPoolExecutor(max_workers=n_proc) as ex:
        futs = {ex.submit(structure_job, str(p), db.grid(to_db(p)) if db else None): p for p in todo}
        for i, fut in enumerate(as_completed(futs), 1):
            p = futs[fut]
            key = to_db(p)
            try:
                r = fut.result()
                if use_genre:
                    add_genre(p, r)
                r = ajustar_tempo(r, top_folder(p, music), gS, lambda rg, p=p: structure_job(
                    str(p), db.grid(to_db(p)) if db else None, rg, con_key=False))
                st = p.stat()
                prev = cache.get(key, {})
                r.update({"version": ANALYSIS_VERSION, "size": st.st_size, "mtime": st.st_mtime})
                carry_over(prev, r)
                cache[key] = r
                touched.add(key)
                eta = (time.time() - t0) / i * (len(todo) - i)
                g = ""
                if r.get("genero"):
                    from djhub.analyzer.genre import label_for_tags
                    g = label_for_tags(r["genero"])
                log(f"[{i}/{len(todo)}] {p.name[:60]}  {r['bpm']} BPM  {len(r['cues'])} cues  {g}"
                    f"{'  ! ' + r['aviso'] if r.get('aviso') else ''}  (faltan ~{eta / 60:.0f} min)")
            except Exception as e:
                errors.append((p.name, str(e)))
                log(f"[{i}/{len(todo)}] ERROR {p.name}: {e}")
                if os.environ.get("DJTAG_DEBUG"):
                    traceback.print_exc()
            if i % 10 == 0:
                flush()
    flush()

    # --- energía ---
    present = {to_db(p) for p in files}
    feats = [v["features"] for k, v in cache.items() if k in present and "features" in v]
    cal = energy.load_cal(cal_path)
    if feats and (cal is None or args.recalibrar or (cal.get("_n", 0) < 50 and len(feats) > cal.get("_n", 0))):
        cal = energy.calibrate(feats)
        energy.save_cal(cal_path, cal)
        log(f"Escala de energía calibrada con {cal['_n']} canciones")

    # --- reporte ---
    rows = []
    for k in sorted(present):
        v = cache.get(k)
        if not v or ("features" not in v and not v.get("manual")):
            continue
        if "features" in v and "energia" not in (v.get("manual") or {}):   # lo editado a mano se respeta
            v["energia"] = energy.level(v["features"], cal)
        from djhub.analyzer.track import genre_label
        g = genre_label(v)
        rows.append({"archivo": k, "bpm": v.get("bpm"), "energia": v.get("energia"), "genero": g,
                     "cues": " | ".join(f"{c['slot']}:{c['nombre']}@{c['pos']:.1f}s" for c in v.get("cues") or []),
                     "aviso": v.get("aviso") or ""})
    with open(data_dir / "reporte.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["archivo", "bpm", "energia", "genero", "cues", "aviso"], delimiter=";")
        w.writeheader()
        w.writerows(rows)
    flush(present)

    # --- escribir en VirtualDJ ---
    if db and not args.no_escribir:
        if vdj.virtualdj_running():
            log("\n! VirtualDJ está abierto. Ciérralo y vuelve a correr esto para escribir los resultados.")
            log("  (El análisis ya quedó guardado; la próxima vez solo escribe.)")
            return 2
        movidas = vdj.pendientes()          # lo que DJ hub movió con VirtualDJ abierto: ahora, con su historial
        db.mover(movidas)
        n_tags = n_cues = n_manual = n_missing = n_added = n_tempo = n_dudosos = 0
        overwrite = cfg.get("sobrescribir_bpm_key") or args.sobrescribir_bpm_key
        from djhub.analyzer import rekordbox_keys as rbk
        raw_cfg = hubcfg.load_raw({}) or {}
        for k in sorted(present):
            v = cache.get(k)
            if not v or ("features" not in v and not v.get("manual")):
                continue
            if db.song(k) is None:
                if not cfg.get("agregar_nuevas", True):
                    n_missing += 1
                    continue
                pk = Path(k)
                art, tit = pk.stem.split(" - ", 1) if " - " in pk.stem else ("", pk.stem)
                db.add_song(k, v.get("size") or pk.stat().st_size, art, tit, v.get("duracion") or 0)
                n_added += 1
            from djhub.analyzer.track import genre_label
            tags = {cfg["campo_energia"]: cfg["formato_energia"].format(v["energia"]) if v.get("energia") else ""}
            if genre_label(v):
                tags[cfg["campo_genero"]] = genre_label(v)
            cues = None
            if cfg["escribir_cues"] and not args.sin_cues and v.get("cues"):
                current = db.cue_list(k)
                ours_before = [tuple(x) for x in v.get("escrito_vdj", {}).get("cues", [])]
                manual = current and current != ours_before
                if manual and not args.forzar_cues:
                    n_manual += 1
                else:
                    cues = [(c["slot"], c["nombre"], c["pos"]) for c in v["cues"]]
            db.apply(k, tags=tags, cues=cues)
            n_tags += 1
            if (overwrite or v.get("compartida")) and v.get("bpm"):   # lo importado de un paquete siempre
                vk = rbk.apply(k, v, raw_cfg) or v
                g = v.get("grid") or {}
                anchor = g.get("anchor") if g.get("periodo") and abs(g["periodo"] - 60.0 / v["bpm"]) < 0.002 else None
                dudoso = bool(v.get("bpm_dudoso")) and "bpm" not in (v.get("manual") or {})
                if dudoso:       # BPM poco fiable (género lento): VirtualDJ conserva el suyo; solo se escribe la tonalidad
                    n_dudosos += 1
                n_tempo += db.set_tempo_key(k, v["bpm"], anchor, (vk.get("key") or {}).get("key", ""), solo_key=dudoso)
            if cues is not None:
                n_cues += 1
                v["escrito_vdj"] = {"cues": sorted((c[0], round(c[2], 3)) for c in cues)}
        backup = db.save()
        if movidas:
            vdj._guardar_pendientes([x for x in vdj.pendientes() if tuple(x) not in set(movidas)])
        flush(present)
        log(f"\nVirtualDJ actualizado: energía/género en {n_tags} canciones, hot cues en {n_cues}.")
        if n_tempo:
            log(f"  BPM/tonalidad de DJ hub escritos en {n_tempo} canciones.")
        if n_dudosos:
            log(f"  {n_dudosos} canciones con BPM poco fiable (género lento): solo se escribió la tonalidad, el BPM se queda como lo tiene VirtualDJ.")
        if n_manual:
            log(f"  {n_manual} canciones ya tenían cues tuyos: no los toqué (usa --forzar-cues para reemplazar).")
        if n_added:
            log(f"  {n_added} canciones nuevas agregadas a VirtualDJ (calcula su BPM y key al cargarlas).")
        if n_missing:
            log(f"  {n_missing} canciones aún no están en VirtualDJ: ábrelo, déjalas cargar y vuelve a correr.")
        log(f"  Backup: {backup}")

    avisos = [r for r in rows if r["aviso"]]
    if avisos:
        log(f"\n{len(avisos)} canciones con el BPM de VirtualDJ dudoso (ver data/reporte.csv, columna 'aviso').")
    if errors:
        log(f"\n{len(errors)} errores:")
        for n, e in errors[:20]:
            log(f"  {n}: {e}")
    log(f"\nListo en {(time.time() - t0) / 60:.1f} min. Reporte: {data_dir / 'reporte.csv'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
