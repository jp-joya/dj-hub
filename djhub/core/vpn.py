"""¿Estás conectado a la VPN? Muchas canciones de SoundCloud no están disponibles en algunos países.

Se detecta por el adaptador de red de la VPN (OpenVPN usa TAP-Windows / Wintun / ovpn-dco) que esté
conectado. Opcional (config `vpn.check_country`): preguntar el país de tu IP a ipinfo.io y compararlo
con `vpn.home_country`; está apagado por defecto porque consulta un servicio externo.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import urllib.request

ADAPTER = re.compile(r"tap-windows|wintun|openvpn|ovpn|data channel offload|wireguard|nordlynx|protonvpn|expressvpn", re.I)
IGNORE = re.compile(r"tailscale|zerotier|hyper-v|virtualbox|vmware", re.I)   # redes privadas, no cambian el país
_cache = {"t": 0, "v": None}


def _run(cmd):
    try:
        kw = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}
        return subprocess.run(cmd, capture_output=True, text=True, timeout=8, **kw).stdout
    except Exception:
        return ""


def adapters_up() -> list[str]:
    if os.name == "nt":
        out = _run(["powershell", "-NoProfile", "-Command",
                    "Get-NetAdapter | Where-Object Status -eq 'Up' | ForEach-Object { $_.Name + ' | ' + $_.InterfaceDescription }"])
        return [ln.strip() for ln in out.splitlines() if ADAPTER.search(ln) and not IGNORE.search(ln)]
    out = _run(["ifconfig"]) if sys.platform == "darwin" else _run(["ip", "-o", "link", "show", "up"])
    return sorted(set(re.findall(r"\b(utun\d+|tun\d+|tap\d+|wg\d+)\b", out)))


def country() -> str:
    try:
        req = urllib.request.Request("https://ipinfo.io/json", headers={"User-Agent": "djhub"})
        return json.loads(urllib.request.urlopen(req, timeout=5).read()).get("country", "")
    except Exception:
        return ""


def status(cfg: dict | None = None, max_age: float = 20) -> dict:
    """-> {on: bool|None, via, detail}. Se guarda en caché unos segundos (la UI pregunta seguido)."""
    if _cache["v"] and time.time() - _cache["t"] < max_age:
        return _cache["v"]
    v = (cfg or {}).get("vpn") or {}
    ad = adapters_up()
    res = {"on": bool(ad), "via": "adaptador", "detail": ", ".join(ad)[:120] or "Ningún adaptador de VPN conectado"}
    if not ad and v.get("check_country"):
        c = country()
        home = (v.get("home_country") or "").upper()
        if c and home:
            res = {"on": c != home, "via": "país", "detail": f"Tu IP sale por {c}"}
    _cache.update(t=time.time(), v=res)
    return res
