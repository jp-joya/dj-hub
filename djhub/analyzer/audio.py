"""Decodificación de audio con ffmpeg (el del PATH o de <app>/bin; imageio-ffmpeg solo si está instalado)."""
import subprocess
import numpy as np

_FFMPEG = None


def ffmpeg_exe():
    global _FFMPEG
    if _FFMPEG is None:
        try:
            import imageio_ffmpeg
            _FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            _FFMPEG = "ffmpeg"
    return _FFMPEG


def load(path, sr=22050):
    """Devuelve audio mono float32 a `sr` Hz."""
    cmd = [ffmpeg_exe(), "-v", "error", "-nostdin", "-i", str(path),
           "-vn", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"]
    kw = {}
    if hasattr(subprocess, "CREATE_NO_WINDOW"):
        kw["creationflags"] = subprocess.CREATE_NO_WINDOW
    out = subprocess.run(cmd, capture_output=True, check=True, **kw).stdout
    y = np.frombuffer(out, dtype=np.float32).copy()
    if y.size < sr:
        raise ValueError("audio demasiado corto o ilegible")
    return y
