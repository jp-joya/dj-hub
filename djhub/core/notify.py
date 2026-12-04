"""Avisos de Windows (toast) cuando termina un trabajo largo y la ventana de DJ hub no está al frente.

Se muestran desde el servidor (PowerShell, sin dependencias): las notificaciones web no son fiables en la ventana
modo app y el navegador frena los temporizadores de una ventana en segundo plano."""
from __future__ import annotations

import base64
import hashlib
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

AUMID = "DJhub.App"
PS_AUMID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"   # funciona sin registrar
ICON = Path(__file__).resolve().parent.parent / "ui" / "static" / "icon-192.png"
FOCUS_TTL = 5          # la ventana cuenta como "al frente" solo si llegó un latido de foco en los últimos 5 s
LOG_MAX = 200 * 1024
STATE = {"hb": time.time(), "pending": [], "registered": None}
_lock = threading.Lock()

_PS = r"""
$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType=WindowsRuntime] | Out-Null
$img = $env:DJHUB_IMG
$tpl = if ($img) { 'ToastImageAndText02' } else { 'ToastText02' }
$x = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::$tpl)
$t = $x.GetElementsByTagName('text')
$t.Item(0).AppendChild($x.CreateTextNode($env:DJHUB_T)) | Out-Null
$t.Item(1).AppendChild($x.CreateTextNode($env:DJHUB_B)) | Out-Null
if ($img) { $x.GetElementsByTagName('image').Item(0).SetAttribute('src', $img) }
$n = [Windows.UI.Notifications.ToastNotification]::new($x)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($env:DJHUB_AUMID).Show($n)
"""


def dlog(msg: str):
    """Línea de depuración en <datos>/debug.log (se recorta a ~200 KB)."""
    try:
        from djhub import config as hubcfg
        f = hubcfg.data_dir() / "debug.log"
        if f.exists() and f.stat().st_size > LOG_MAX:
            f.write_bytes(f.read_bytes()[-LOG_MAX // 2:])
        with open(f, "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except Exception:
        pass


def set_focus(focused: bool):
    """Latido de la ventana: enfocada = hora del último latido; al perder el foco se anula al instante."""
    STATE["hb"] = time.time() if focused else 0


def is_focused() -> bool:
    return time.time() - STATE["hb"] < FOCUS_TTL


def register_aumid() -> bool:
    """Registra "DJhub.App" (nombre e icono del aviso) en HKCU: no pide permisos de administrador."""
    if STATE["registered"] is None:
        ok = False
        if sys.platform.startswith("win"):
            try:
                import winreg
                with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\AppUserModelId\{AUMID}") as k:
                    winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, "DJ hub")
                    winreg.SetValueEx(k, "IconUri", 0, winreg.REG_SZ, str(ICON))
                ok = True
            except Exception as e:
                ok = False
                dlog(f"AUMID: registro falló: {e!r}")
        STATE["registered"] = ok
        dlog(f"AUMID {AUMID}: registro={'ok' if ok else 'no'} icono={ICON}")
    return STATE["registered"]


def run_toast(title: str, body: str):
    """Ejecuta el aviso (Windows). Los textos van por variables de entorno, nunca dentro del comando."""
    if not sys.platform.startswith("win") or os.environ.get("DJHUB_SIN_AVISOS"):   # las pruebas no avisan
        return False
    aumid = AUMID if register_aumid() else PS_AUMID
    env = {**os.environ, "DJHUB_T": title, "DJHUB_B": body, "DJHUB_AUMID": aumid, "DJHUB_IMG": str(ICON) if ICON.is_file() else ""}
    dlog(f"toast: aumid={aumid} título={title!r} texto={body!r}")
    try:
        r = _ps(_PS, env)
        dlog(f"toast: powershell código={r.returncode} stderr={(r.stderr or b'').decode('utf-8', 'replace').strip()[:400]!r}")
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError) as e:
        dlog(f"toast: no se pudo lanzar powershell: {e!r}")
        return False


def _ps(script: str, env: dict):
    enc = base64.b64encode(script.encode("utf-16-le")).decode()
    return subprocess.run(["powershell.exe", "-NoProfile", "-WindowStyle", "Hidden", "-EncodedCommand", enc], env=env, timeout=60,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), capture_output=True)


_LNK_PS = r"""
$ErrorActionPreference = 'Stop'
Add-Type -TypeDefinition @'
using System; using System.Runtime.InteropServices;
public static class DjhubAumid {
  [StructLayout(LayoutKind.Sequential)] struct PROPERTYKEY { public Guid fmtid; public uint pid; }
  [StructLayout(LayoutKind.Sequential)] struct PROPVARIANT { public ushort vt; public ushort r1, r2, r3; public IntPtr p; public int i; }
  [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")]
  interface IPropertyStore { void GetCount(out uint c); void GetAt(uint i, out PROPERTYKEY k); void GetValue(ref PROPERTYKEY k, out PROPVARIANT v);
    void SetValue(ref PROPERTYKEY k, ref PROPVARIANT v); void Commit(); }
  [DllImport("shell32.dll", CharSet = CharSet.Unicode)] static extern int SHGetPropertyStoreFromParsingName(string path, IntPtr bc, int flags, ref Guid iid, out IPropertyStore ps);
  public static void Set(string lnk, string id) {
    Guid iid = new Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"); IPropertyStore ps;
    int hr = SHGetPropertyStoreFromParsingName(lnk, IntPtr.Zero, 2, ref iid, out ps); if (hr != 0) throw new Exception("store hr=" + hr);
    PROPERTYKEY k = new PROPERTYKEY(); k.fmtid = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"); k.pid = 5;
    PROPVARIANT v = new PROPVARIANT(); v.vt = 31; v.p = Marshal.StringToCoTaskMemUni(id);
    ps.SetValue(ref k, ref v); ps.Commit(); Marshal.ReleaseComObject(ps);
  }
}
'@
$lnk = $env:DJHUB_LNK
New-Item -ItemType Directory -Force -Path (Split-Path $lnk) | Out-Null
$sh = New-Object -ComObject WScript.Shell
$s = $sh.CreateShortcut($lnk)
$s.TargetPath = $env:DJHUB_TARGET; $s.Arguments = [string]$env:DJHUB_ARGS; $s.WorkingDirectory = $env:DJHUB_CWD
$s.IconLocation = $env:DJHUB_ICO; $s.Description = 'DJ hub'; $s.Save()
[DjhubAumid]::Set($lnk, $env:DJHUB_AUMID)
"""


def ensure_shortcut(app_root: Path, ico: Path):
    """Acceso en el menú Inicio con el AppUserModelID de DJ hub: Windows lo exige a las apps sin empaquetar para mostrar nombre e icono en
    los avisos, y hace que la ventana abierta use el icono del acceso (nítido) en la barra de tareas. Idempotente."""
    if not sys.platform.startswith("win") or os.environ.get("DJHUB_NOSHORTCUT"):
        return False
    try:
        from djhub import config as hubcfg
        lnk = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "DJ hub.lnk"
        launcher = Path(app_root) / "DJhub.exe"   # lo instala el instalador; en el repo de desarrollo no está
        if launcher.is_file():
            target, args = str(launcher), ""
        else:
            exe = Path(sys.executable)
            w = exe.with_name("pythonw.exe")
            target = str(w if w.is_file() else exe)
            args = "-X utf8 -m djhub --app --auto-cerrar"
        spec = hashlib.sha1("|".join([target, args, str(app_root), str(ico), AUMID, "1"]).encode()).hexdigest()
        marker = hubcfg.data_dir() / "shortcut.ok"
        if lnk.exists() and marker.exists() and marker.read_text("utf-8").strip() == spec:
            dlog(f"acceso Inicio: ya estaba al día ({lnk})")
            return True
        env = {**os.environ, "DJHUB_LNK": str(lnk), "DJHUB_TARGET": target, "DJHUB_ARGS": args, "DJHUB_CWD": str(app_root),
               "DJHUB_ICO": str(ico), "DJHUB_AUMID": AUMID}
        r = _ps(_LNK_PS, env)
        ok = r.returncode == 0 and lnk.exists()
        dlog(f"acceso Inicio: {'creado' if ok else 'FALLÓ'} {lnk} código={r.returncode} stderr={(r.stderr or b'').decode('utf-8', 'replace').strip()[:400]!r}")
        if ok:
            marker.write_text(spec, "utf-8")
        return ok
    except Exception as e:
        dlog(f"acceso Inicio: error {e!r}")
        return False


def setup(app_root: Path, ico: Path):
    """Al arrancar (Windows): registra el AUMID y deja el acceso del menú Inicio listo. Sin errores hacia fuera."""
    try:
        register_aumid()
        ensure_shortcut(app_root, ico)
    except Exception as e:
        dlog(f"setup: {e!r}")


def _n(v: int, one: str, many: str) -> str:
    return f"{v} {one if v == 1 else many}"


def build_message(items: list[dict]) -> tuple[str, str]:
    """items: trabajos terminados {kind, label, status, counts, tracks} -> (título, texto)."""
    c: dict = {}
    tracks = 0
    for q in items:
        for k, v in (q.get("counts") or {}).items():
            c[k] = c.get(k, 0) + v
        tracks += q.get("tracks") or 0
    ok = c.get("listo", 0) + c.get("revisar", 0) + c.get("omitida", 0)
    bad = c.get("error", 0) or sum(1 for q in items if q.get("status") == "con error")
    if all(q.get("kind", "descarga") == "descarga" for q in items):
        return "DJ hub", f"Descargas listas: {_n(ok, 'canción', 'canciones')}" + (f" ({_n(bad, 'falló', 'fallaron')})" if bad else "")
    tail = f" ({_n(bad, 'con error', 'con error')})" if bad else ""
    if len(items) == 1 and tracks <= 1 and items[0].get("label"):
        return "DJ hub", f"Proceso terminado: {items[0]['label'].removeprefix('Procesando: ').removeprefix('Exportando: ')}{tail}"
    n = tracks or len(items)
    return "DJ hub", f"{_n(n, 'canción procesada', 'canciones procesadas')}{tail}"


def job_done(entry: dict, more_waiting: bool, enabled: bool = True, runner=None):
    """Un trabajo terminó. Con más en espera solo se acumula; al vaciarse la cola, si la ventana no está al frente, avisa."""
    with _lock:
        STATE["pending"].append(entry)
        if more_waiting:
            return False
        items, STATE["pending"] = STATE["pending"], []
    if is_focused() or not enabled:
        dlog(f"job_done: sin aviso (enfocada={is_focused()} activo={enabled})")
        return False
    title, body = build_message(items)
    threading.Thread(target=runner or run_toast, args=(title, body), daemon=True).start()
    return True
