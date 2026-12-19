"""Capa de almacenamiento de Sharing. Agregar otro servicio = escribir otra clase con estas operaciones.

Las claves son rutas con '/', por ejemplo `canciones/<hash>.m4a` o `usuarios/ana/descartadas.json`.
"""
from __future__ import annotations

from djhub.config import reemplazar as _reemplazar

import hashlib
import json
import os
from pathlib import Path

CHUNK = 1 << 20


class StorageError(RuntimeError):
    pass


class AccesoDenegado(StorageError):
    """Las llaves no sirven o ya no tienen permiso (por ejemplo, revocadas)."""


class Storage:
    def list(self, prefix: str = "") -> list[dict]:
        """-> [{"key", "size"}] de todo lo que empieza con prefix."""
        raise NotImplementedError

    def put_file(self, key: str, path, progress=None):
        """Sube un archivo. progress(bytes_nuevos) se llama a medida que avanza."""
        raise NotImplementedError

    def put_json(self, key: str, obj):
        raise NotImplementedError

    def get_file(self, key: str, dest, progress=None):
        raise NotImplementedError

    def get_json(self, key: str):
        """-> el objeto, o None si no existe."""
        raise NotImplementedError

    def delete(self, key: str):
        raise NotImplementedError

    def exists(self, key: str) -> bool:
        raise NotImplementedError


def _dump(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


def _copy(src, dst, progress, hasher=None):
    while True:
        b = src.read(CHUNK)
        if not b:
            break
        dst.write(b)
        if hasher is not None:
            hasher.update(b)
        if progress:
            progress(len(b))


# ---------------------------------------------------------------------- local
TOKENS_LOCAL = ".tokens.json"      # registro de accesos de la «nube» local: {id: "read" | "write"}


class LocalStorage(Storage):
    """Una carpeta como si fuera la nube: para pruebas y para el modo de desarrollo (`sharing.backend: local`).
    Con `acceso=(id_del_token, ...)` simula los permisos de R2: el id tiene que estar en el registro
    `.tokens.json` (si no, AccesoDenegado) y los accesos de lectura no pueden escribir ni borrar."""

    def __init__(self, carpeta, acceso: str | None = None):
        self.root = Path(carpeta)
        self.root.mkdir(parents=True, exist_ok=True)
        self.acceso = acceso

    def _permiso(self, escribir: bool):
        if self.acceso is None:
            return
        try:
            rol = json.loads((self.root / TOKENS_LOCAL).read_text("utf-8")).get(self.acceso)
        except (OSError, ValueError):
            rol = None
        if rol is None or (escribir and rol != "write"):
            raise AccesoDenegado("Sin permiso en la biblioteca: el acceso fue revocado o no alcanza")

    def _p(self, key: str) -> Path:
        partes = [x for x in key.split("/") if x]
        if not partes or any(x in (".", "..") or ":" in x or "\\" in x for x in partes):
            raise StorageError(f"Clave no válida: {key!r}")
        return self.root.joinpath(*partes)

    def list(self, prefix=""):
        self._permiso(False)
        out = []
        for f in self.root.rglob("*"):
            if f.is_file() and not f.name.endswith(".part") and not f.name.startswith("."):
                k = f.relative_to(self.root).as_posix()
                if k.startswith(prefix):
                    out.append({"key": k, "size": f.stat().st_size})
        return sorted(out, key=lambda x: x["key"])

    def _write(self, key, escribir):
        self._permiso(True)
        dest = self._p(key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        try:
            with open(tmp, "wb") as f:
                escribir(f)
            _reemplazar(tmp, dest)
        finally:
            tmp.unlink(missing_ok=True)

    def put_file(self, key, path, progress=None):
        with open(path, "rb") as src:
            self._write(key, lambda f: _copy(src, f, progress))

    def put_json(self, key, obj):
        self._write(key, lambda f: f.write(_dump(obj)))

    def get_file(self, key, dest, progress=None):
        self._permiso(False)
        src = self._p(key)
        if not src.is_file():
            raise StorageError(f"No existe en la biblioteca: {key}")
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with open(src, "rb") as s, open(dest, "wb") as d:
            _copy(s, d, progress)

    def get_json(self, key):
        self._permiso(False)
        p = self._p(key)
        return json.loads(p.read_text("utf-8")) if p.is_file() else None

    def delete(self, key):
        self._permiso(True)
        self._p(key).unlink(missing_ok=True)

    def exists(self, key):
        self._permiso(False)
        return self._p(key).is_file()


# ------------------------------------------------------------------------- R2
class R2Storage(Storage):
    """Cloudflare R2 por su API compatible con S3 (boto3)."""

    def __init__(self, endpoint: str, key: str, secret: str, bucket: str, client=None):
        self.bucket = bucket
        self.endpoint = endpoint
        self.client = client or self._make(endpoint, key, secret)

    @staticmethod
    def _make(endpoint, key, secret):
        import boto3
        from botocore.config import Config
        cfg = Config(retries={"max_attempts": 5, "mode": "standard"}, signature_version="s3v4",
                     connect_timeout=15, read_timeout=60, max_pool_connections=16,
                     # R2 no acepta los checksums nuevos que boto3 agrega por defecto
                     request_checksum_calculation="when_required", response_checksum_validation="when_required")
        return boto3.client("s3", endpoint_url=endpoint, aws_access_key_id=key, aws_secret_access_key=secret,
                            region_name="auto", config=cfg)

    @staticmethod
    def _code(e) -> str:
        r = getattr(e, "response", None) or {}
        return str((r.get("Error") or {}).get("Code", ""))

    def _wrap(self, fn, *a, **kw):
        from botocore.exceptions import BotoCoreError, ClientError
        try:
            return fn(*a, **kw)
        except ClientError as e:
            c = self._code(e)
            if c in ("AccessDenied", "InvalidAccessKeyId", "SignatureDoesNotMatch", "403", "Unauthorized"):
                raise AccesoDenegado("Sin permiso en la biblioteca: el acceso fue revocado o no alcanza") from e
            raise
        except BotoCoreError as e:
            raise StorageError(f"Error de red con la nube: {e}") from e

    def list(self, prefix=""):
        out, token = [], None
        while True:
            kw = {"Bucket": self.bucket, "Prefix": prefix}
            if token:
                kw["ContinuationToken"] = token
            r = self._wrap(self.client.list_objects_v2, **kw)
            out += [{"key": o["Key"], "size": o["Size"]} for o in r.get("Contents") or []]
            if not r.get("IsTruncated"):
                return out
            token = r.get("NextContinuationToken")

    def put_file(self, key, path, progress=None):
        from boto3.s3.transfer import TransferConfig
        tc = TransferConfig(multipart_threshold=64 << 20, multipart_chunksize=32 << 20, max_concurrency=8)
        self._wrap(self.client.upload_file, str(path), self.bucket, key, Callback=progress, Config=tc)

    def put_json(self, key, obj):
        self._wrap(self.client.put_object, Bucket=self.bucket, Key=key, Body=_dump(obj),
                   ContentType="application/json")

    def get_file(self, key, dest, progress=None):
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        r = self._wrap(self.client.get_object, Bucket=self.bucket, Key=key)
        with open(dest, "wb") as d:
            _copy(r["Body"], d, progress)

    def get_file_sha256(self, key, dest, progress=None) -> str:
        """Descarga `key` a `dest` devolviendo su SHA-256 calculado al vuelo."""
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        h = hashlib.sha256()
        r = self._wrap(self.client.get_object, Bucket=self.bucket, Key=key)
        with open(dest, "wb") as d:
            _copy(r["Body"], d, progress, h)
        return h.hexdigest()

    def get_json(self, key):
        from botocore.exceptions import ClientError
        try:
            r = self._wrap(self.client.get_object, Bucket=self.bucket, Key=key)
        except ClientError as e:
            if self._code(e) in ("NoSuchKey", "404"):
                return None
            raise
        return json.loads(r["Body"].read().decode("utf-8"))

    def delete(self, key):
        self._wrap(self.client.delete_object, Bucket=self.bucket, Key=key)

    def exists(self, key):
        from botocore.exceptions import ClientError
        try:
            self._wrap(self.client.head_object, Bucket=self.bucket, Key=key)
            return True
        except ClientError as e:
            if self._code(e) in ("404", "NoSuchKey", "NotFound"):
                return False
            raise
