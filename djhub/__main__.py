"""Punto de entrada de DJ hub.

    python -m djhub                     abre la app en el navegador
    python -m djhub --app --auto-cerrar abre la app en su propia ventana y se cierra al cerrarla
    python -m djhub run [link]          flujo completo por consola (sin link: procesa la bandeja)
    python -m djhub organize <cmd>      organizador por consola (run, process, apply, doctor...)
    python -m djhub analyze [opciones]  analizador de la biblioteca (energía, género, hot cues)
    python -m djhub hardware [--install] detecta CPU/RAM/GPU e instala el backend adecuado
    python -m djhub export rekordbox|paquete   XML de rekordbox o paquete para compartir
    python -m djhub import <paquete.zip>       importar un paquete de otra persona
    python -m djhub recuperar <analisis.json>  recuperar análisis de un backup tras mover/renombrar
    python -m djhub mover-rutas <vieja> <destino...>  cambiar rutas en análisis y VirtualDJ tras mover la biblioteca
"""
import sys


def cli_run(argv):
    import argparse
    import threading
    import time
    from djhub.core import pipeline
    ap = argparse.ArgumentParser(prog="djhub run")
    ap.add_argument("source", nargs="?", default="", help="link de SoundCloud o YouTube (vacío: procesa la bandeja)")
    ap.add_argument("--sin-analisis", action="store_true", help="no analizar BPM/energía/género/cues")
    ap.add_argument("--dry-run", action="store_true", help="simular: no mueve nada")
    a = ap.parse_args(argv)
    R = pipeline.Run(a.source)
    th = threading.Thread(target=pipeline.run, args=(R, a.source, not a.sin_analisis, a.dry_run))
    th.start()
    seen = {}
    while th.is_alive() or seen is not None:
        for t in R.snapshot()["tracks"]:
            sig = (t["status"], t["step"])
            if seen.get(t["key"]) != sig:
                seen[t["key"]] = sig
                name = (t["artist"] + " - " if t["artist"] else "") + (t["title"] or t["key"])
                extra = " | ".join(str(x) for x in (t.get("bpm"), t.get("energy") and f"E{t['energy']}", t.get("genre"),
                                                    t.get("folder")) if x)
                print(f"[{t['status']:>10}] {name[:70]}  {t['step']}" + (f"  ({extra})" if extra else ""), flush=True)
        if not th.is_alive():
            break
        time.sleep(0.5)
    s = R.snapshot()
    print()
    print(f"{s['phase']}: " + ", ".join(f"{k} {v}" for k, v in s["counts"].items()))
    if s["error"]:
        print("ERROR:", s["error"])
        return 1
    return 0


def _local_tools():
    """El instalador deja ffmpeg/ffprobe/uv en <carpeta>/bin y yt-dlp en el entorno: que se encuentren aunque no estén en el PATH."""
    import os
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    extra = [str(p) for p in (root / "bin", Path(sys.executable).parent) if p.is_dir()]
    os.environ["PATH"] = os.pathsep.join(extra + [os.environ.get("PATH", "")])
    os.environ.setdefault("PYTHONUTF8", "1")
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    _local_tools()
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    if argv and argv[0] == "organize":
        from djhub.core import organizer
        return organizer.main(argv[1:])
    if argv and argv[0] == "run":
        return cli_run(argv[1:])
    if argv and argv[0] == "export":
        from djhub import exporters
        return exporters.main_export(argv[1:])
    if argv and argv[0] == "import":
        from djhub import exporters
        return exporters.main_import(argv[1:])
    if argv and argv[0] == "recuperar":
        from djhub.analyzer import recover
        return recover.main(argv[1:])
    if argv and argv[0] == "mover-rutas":
        from djhub.analyzer import relocate
        return relocate.main(argv[1:])
    if argv and argv[0] == "hardware":
        from djhub import hardware
        return hardware.main(argv[1:])
    if argv and argv[0] == "analyze":
        from djhub.analyzer import library
        return library.main(argv[1:])
    if argv and argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    from djhub.ui import server
    return server.main(argv[1:] if argv and argv[0] == "ui" else argv)


if __name__ == "__main__":
    sys.exit(main())
