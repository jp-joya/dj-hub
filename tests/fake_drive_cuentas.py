"""Drive falso con varias cuentas de Google que respeta permisos (para las pruebas de Sharing con Drive).

Sobre `FakeDrive` (tests/test_sharing_drive.py), agrega: tokens por cuenta (refresh `R:<correo>`, código `C:<correo>`),
dueño de las carpetas creadas en «root», permisos heredados por la carpeta (owner > writer > reader), 404 si no hay
acceso (con `files.list` sobre un padre sin acceso devolviendo lista vacía, como Drive) y 403 si el rol no alcanza.
"""
import json
import re
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_sharing_drive import SECRETO, FakeDrive  # noqa: E402

from djhub.sharing import drive  # noqa: E402

RANGO = {"reader": 1, "writer": 2, "owner": 3}


class FakeDriveCuentas(FakeDrive):
    def __init__(self, writers_comparten=True):
        super().__init__()
        self.cuentas = {}                    # access token -> correo
        self.tokens_vigentes = self.cuentas  # `in` sobre el dict
        self.owner = {}                      # carpeta creada en «root» -> correo
        self.writers_comparten = writers_comparten
        self.refresh_invalidos = set()
        self.rotar = False
        self.np = 0

    def _nuevo(self, name, parent, mime, data=b""):
        self.n += 1
        fid = f"FAKE-id-{self.n:010d}"
        self.files[fid] = {"name": name, "parent": parent, "mime": mime, "data": bytes(data),
                           "modified": f"{self.n:012d}", "created": f"{self.n:012d}"}
        return fid

    # ------------------------------------------------------------- permisos
    def rol_de(self, correo, fid):
        mejor = 0
        while fid in self.files:
            if self.owner.get(fid) == correo:
                return "owner"
            for p in self.perms.get(fid, []):
                if p["emailAddress"].lower() == correo.lower():
                    mejor = max(mejor, RANGO[p["role"]])
            fid = self.files[fid]["parent"]
        return {0: None, 1: "reader", 2: "writer"}[mejor]

    def _puede(self, correo, fid, minimo):
        r = self.rol_de(correo, fid)
        return r is not None and RANGO[r] >= RANGO[minimo]

    def _token(self, form):
        if form.get("grant_type") == ["refresh_token"]:
            rt = (form.get("refresh_token") or [""])[0]
            if not rt.startswith("R:") or rt in self.refresh_invalidos or form.get("client_secret") != [SECRETO]:
                return self._r(400, {"error": "invalid_grant"})
            self.refrescos += 1
            tok = f"tok{self.refrescos}"
            self.cuentas[tok] = rt.split(":")[1]
            out = {"access_token": tok, "expires_in": 3600}
            if self.rotar:
                out["refresh_token"] = rt.split(":")[0] + ":" + rt.split(":")[1] + ":v" + str(self.refrescos)
            return self._r(200, out)
        code = (form.get("code") or [""])[0]
        if not code.startswith("C:"):
            return self._r(400, {"error": "invalid_grant"})
        self.ultimo_intercambio = form
        return self._r(200, {"access_token": "t0", "refresh_token": "R:" + code[2:], "expires_in": 3600})

    # ------------------------------------------------------------- peticiones
    def __call__(self, method, url, headers, body):
        with self._lock:
            return self._atender_cuentas(method, url, headers, body)

    def _atender_cuentas(self, method, url, headers, body):
        u = urllib.parse.urlparse(url)
        p = u.path
        if url.startswith(drive.TOKEN_URL) or self.fallos or p.startswith("/upload/session/"):
            return super()._atender(method, url, headers, body)
        tok = (headers or {}).get("Authorization", "").removeprefix("Bearer ")
        correo = self.cuentas.get(tok)
        if correo is None:
            return super()._atender(method, url, headers, body)          # 401
        self.log.append((method, url))
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        if p == "/drive/v3/about":
            return self._r(200, {"user": {"emailAddress": correo, "displayName": correo.split("@")[0]},
                                 "storageQuota": {"usage": "10", "limit": "100"}})
        if p == "/drive/v3/files" and method == "GET":
            padre = re.search(r"'((?:[^'\\]|\\.)*)' in parents", q["q"]).group(1)
            if not self._puede(correo, padre, "reader"):
                return self._r(200, {"files": []})                        # Drive: padre sin acceso -> lista vacía
            return self._listar(q)
        if p == "/drive/v3/files" and method == "POST":
            d = json.loads(body)
            padre = d["parents"][0]
            if padre != "root" and not self._puede(correo, padre, "writer"):
                return self._err(404 if self.rol_de(correo, padre) is None else 403, "forbidden")
            fid = self._nuevo(d["name"], padre, d.get("mimeType", ""))
            if padre == "root":
                self.owner[fid] = correo
            return self._r(200, self._meta(fid))
        if p.startswith("/upload/drive/v3/files"):
            if method == "PATCH":
                objetivo = p.rsplit("/", 1)[-1]
            elif q.get("uploadType") == "multipart":
                objetivo = self._parse_multipart(headers, body)[0]["parents"][0]
            else:
                objetivo = json.loads(body)["parents"][0]
            r = self._acceso(correo, objetivo, "writer")
            return r if r else self._abrir_subida(method, p, q, headers, body)
        m = re.fullmatch(r"/drive/v3/files/([^/]+)(/permissions(?:/([^/]+))?)?", p)
        if not m:
            return self._err(404, "notFound")
        fid, sub, pid = m.group(1), m.group(2), m.group(3)
        if fid not in self.files:
            return self._err(404, "notFound")
        if sub:
            return self._permisos(correo, method, fid, pid, body)
        minimo = "writer" if method in ("DELETE", "PATCH") else "reader"
        r = self._acceso(correo, fid, minimo)
        if r:
            return r
        return super()._atender(method, url, headers, body)

    def _acceso(self, correo, fid, minimo):
        if self.rol_de(correo, fid) is None:
            return self._err(404, "notFound")
        if not self._puede(correo, fid, minimo):
            return self._err(403, "insufficientFilePermissions")
        return None

    def _permisos(self, correo, method, fid, pid, body):
        minimo = "writer" if self.writers_comparten else "owner"
        r = self._acceso(correo, fid, "reader")
        if r:
            return r
        if method != "GET" and not self._puede(correo, fid, minimo):
            return self._err(403, "insufficientFilePermissions")
        lst = self.perms.setdefault(fid, [])
        if method == "GET":
            return self._r(200, {"permissions": lst})
        if method == "POST":
            d = json.loads(body)
            for x in lst:
                if x["emailAddress"].lower() == d["emailAddress"].lower():
                    x["role"] = d["role"]
                    return self._r(200, x)
            if "@" not in d["emailAddress"] or d["emailAddress"].endswith("@sin-google.test"):
                return self._err(400, "invalidSharingRequest")
            self.np += 1
            perm = {"id": f"perm{self.np}", "type": d["type"], "role": d["role"], "emailAddress": d["emailAddress"]}
            lst.append(perm)
            return self._r(200, perm)
        actual = next((x for x in lst if x["id"] == pid), None)
        if actual is None:
            return self._err(404, "notFound")
        if method == "PATCH":
            actual["role"] = json.loads(body)["role"]
            return self._r(200, actual)
        self.perms[fid] = [x for x in lst if x["id"] != pid]
        return self._r(204)
