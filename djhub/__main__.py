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


def _startup_error(msg: str):
    """Error al arrancar: con pythonw no hay consola, así que se avisa con una ventana de Windows y se deja un log."""
    import os
    import time
    from pathlib import Path
    try:
        d = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "DJ hub"
        d.mkdir(parents=True, exist_ok=True)
        with open(d / "startup-error.log", "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except OSError:
        pass
    print(msg, file=sys.stderr)
    if sys.platform.startswith("win"):
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, msg, "DJ hub", 0x10)  # MB_ICONERROR
        except Exception:
            pass


def _check_writable() -> bool:
    """La app guarda data/ y config/ en su propia carpeta: si no se puede escribir ahí, decirlo en vez de cerrarse en silencio."""
    from djhub import config
    try:
        config.data_dir()
        p = config.config_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        probe = p.parent / ".escritura-ok"
        probe.write_text("ok", "utf-8")
        probe.unlink()
        return True
    except OSError as e:
        _startup_error(f"DJ hub no puede escribir en su carpeta:\n{config.ROOT}\n\n{e}\n\n"
                       "Vuelve a ejecutar el instalador (repara los permisos) o instala DJ hub en una carpeta tuya, "
                       "por ejemplo dentro de AppData o en otro disco.")
        return False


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
    if not _check_writable():
        return 1
    from djhub.ui import server
    return server.main(argv[1:] if argv and argv[0] == "ui" else argv)


if __name__ == "__main__":
    sys.exit(main())
