"""Secretos de Sharing.

- `protect` / `unprotect`: guardan las llaves en disco cifradas con la cuenta de Windows (DPAPI, con ctypes).
  Fuera de Windows solo hay base64 (no es cifrado) y `cifrado_real()` devuelve False para que la interfaz avise.
- `encrypt` / `decrypt`: cifrado autenticado solo con la biblioteca estándar, para lo que los managers le dejan a
  cada miembro en la nube: flujo SHA-256 en modo contador + HMAC-SHA256 (cifrar y luego autenticar).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import sys

WIN = sys.platform.startswith("win")


class ManipuladoError(ValueError):
    """El mensaje cifrado no es auténtico (clave equivocada o datos alterados)."""


# ---------------------------------------------------------------------- DPAPI
def cifrado_real() -> bool:
    return WIN


def _dpapi(nombre: str, data: bytes) -> bytes:
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    fn = getattr(crypt32, nombre)
    fn.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                   wintypes.DWORD, ctypes.POINTER(Blob)]
    fn.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    buf = ctypes.create_string_buffer(data, len(data))
    entrada = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    salida = Blob()
    if not fn(ctypes.byref(entrada), None, None, None, None, 0, ctypes.byref(salida)):
        raise OSError(ctypes.WinError())
    try:
        return ctypes.string_at(salida.pbData, salida.cbData)
    finally:
        kernel32.LocalFree(salida.pbData)


def protect(data: bytes) -> str:
    """Bytes -> texto para guardar en un JSON ('dpapi:...' en Windows, 'b64:...' en otros sistemas)."""
    if WIN:
        return "dpapi:" + base64.b64encode(_dpapi("CryptProtectData", data)).decode()
    return "b64:" + base64.b64encode(data).decode()


def unprotect(texto: str) -> bytes:
    tipo, _, resto = texto.partition(":")
    raw = base64.b64decode(resto)
    if tipo == "dpapi":
        if not WIN:
            raise OSError("Estas llaves están cifradas con otra cuenta de Windows")
        return _dpapi("CryptUnprotectData", raw)
    if tipo == "b64":
        return raw
    raise ValueError("Formato de llaves desconocido")


def protect_json(obj) -> str:
    return protect(json.dumps(obj, ensure_ascii=False).encode("utf-8"))


def unprotect_json(texto: str):
    return json.loads(unprotect(texto).decode("utf-8"))


# ------------------------------------------------------- cifrado entre miembros
def nueva_clave() -> bytes:
    return os.urandom(32)


def clave_desde_token(token: str) -> bytes:
    """Clave para envolver la clave de un miembro con el token de administración (sha256 del token)."""
    return hashlib.sha256(token.encode("utf-8")).digest()


def _claves(clave: bytes):
    return hashlib.sha256(b"djhub-enc" + clave).digest(), hashlib.sha256(b"djhub-mac" + clave).digest()


def _flujo(ek: bytes, nonce: bytes, n: int) -> bytes:
    out, i = bytearray(), 0
    while len(out) < n:
        out += hashlib.sha256(ek + nonce + i.to_bytes(8, "big")).digest()
        i += 1
    return bytes(out[:n])


def _xor(a: bytes, b: bytes) -> bytes:
    if not a:
        return b""
    return (int.from_bytes(a, "big") ^ int.from_bytes(b, "big")).to_bytes(len(a), "big")


def encrypt(clave: bytes, datos: bytes) -> bytes:
    ek, mk = _claves(clave)
    nonce = os.urandom(16)
    ct = _xor(datos, _flujo(ek, nonce, len(datos)))
    mac = hmac.new(mk, b"\x01" + nonce + ct, hashlib.sha256).digest()
    return b"\x01" + nonce + ct + mac


def decrypt(clave: bytes, blob: bytes) -> bytes:
    if len(blob) < 1 + 16 + 32 or blob[0] != 1:
        raise ManipuladoError("Mensaje cifrado inválido")
    ek, mk = _claves(clave)
    nonce, ct, mac = blob[1:17], blob[17:-32], blob[-32:]
    esperado = hmac.new(mk, b"\x01" + nonce + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(mac, esperado):
        raise ManipuladoError("El mensaje cifrado fue alterado o la clave no es la correcta")
    return _xor(ct, _flujo(ek, nonce, len(ct)))


def encrypt_json(clave: bytes, obj) -> str:
    """Objeto -> texto base64url, apto para un JSON en la nube."""
    return base64.urlsafe_b64encode(encrypt(clave, json.dumps(obj, ensure_ascii=False).encode("utf-8"))).decode()


def decrypt_json(clave: bytes, texto: str):
    try:
        blob = base64.urlsafe_b64decode(texto.encode())
    except Exception as e:
        raise ManipuladoError("Mensaje cifrado inválido") from e
    return json.loads(decrypt(clave, blob).decode("utf-8"))
