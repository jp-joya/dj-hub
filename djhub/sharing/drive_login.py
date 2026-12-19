"""Inicio de sesión con Google dentro de DJ hub (OAuth de escritorio) para Sharing con Drive.

`SesionLogin.iniciar()` deja un receptor en 127.0.0.1 y devuelve la URL de Google para abrir en el navegador del
sistema; un hilo espera el código, lo cambia por tokens y lee el correo de la cuenta. La interfaz consulta
`estado()` (esperando / listo / error, nunca con tokens) y, ya «listo», `tomar()` entrega el refresh token una sola
vez a quien crea la biblioteca, se une o reconecta. Los tokens nunca salen por `estado()` ni por el log.
"""
from __future__ import annotations

import threading

from djhub.sharing import drive
from djhub.sharing.storage import StorageError


def _dlog(msg: str):
    try:
        from djhub.core import notify
        notify.dlog(msg[:600])
    except Exception:                                             # noqa: BLE001
        pass


class SesionLogin:
    def __init__(self, client_id: str, client_secret: str, transport=None, timeout: float = 180):
        self._id, self._secret, self._transport, self._timeout = client_id, client_secret, transport, timeout
        self._lock = threading.Lock()
        self._intento = 0
        self._receptor = None
        self._hilo = None
        self._estado = "inactivo"
        self._error = None
        self._correo = None
        self._refresh = None

    # --------------------------------------------------------------- públicos
    def iniciar(self) -> str:
        """Empieza un login nuevo (cancela el anterior, si lo hay). -> URL de Google para el navegador."""
        self.cancelar()
        verifier, challenge = drive.generar_pkce()
        state = drive.generar_state()
        receptor = drive.crear_receptor()
        url = drive.auth_url(self._id, receptor.redirect_uri, state, challenge)
        with self._lock:
            self._intento += 1
            n = self._intento
            self._receptor, self._estado, self._error, self._correo, self._refresh = receptor, "esperando", None, None, None
        self._hilo = threading.Thread(target=self._esperar, args=(n, receptor, state, verifier), daemon=True,
                                      name="djhub-drive-login")
        self._hilo.start()
        return url

    def cancelar(self):
        with self._lock:
            rec, self._receptor = self._receptor, None
            if self._estado == "esperando":
                self._estado = "inactivo"
            self._intento += 1                                    # el hilo viejo ya no escribe el estado
        if rec is not None and rec.resultado is None:
            rec.resultado = {"error": "cancelado"}                # corta la espera del hilo

    def estado(self) -> dict:
        with self._lock:
            r = {"estado": self._estado, "correo": self._correo}
            if self._estado == "error":
                r["error"] = self._error
            return r

    def esperar(self, timeout: float = 10):
        """Para las pruebas: espera a que termine el hilo de login."""
        if self._hilo:
            self._hilo.join(timeout)

    def tomar(self) -> tuple[str, str]:
        """(refresh_token, correo) del login terminado, sin borrarlos (así, si la acción falla, no hay que iniciar
        sesión otra vez). Sin login listo -> RuntimeError. Al terminar bien, `olvidar()`."""
        with self._lock:
            if self._estado != "listo" or not self._refresh:
                raise RuntimeError("Inicia sesión con Google primero")
            return self._refresh, self._correo or ""

    def olvidar(self):
        with self._lock:
            self._estado, self._refresh, self._correo = "inactivo", None, None

    # ----------------------------------------------------------------- el hilo
    def _fin(self, n, **campos):
        with self._lock:
            if n != self._intento:
                return False
            for k, v in campos.items():
                setattr(self, "_" + k, v)
            return True

    def _esperar(self, n, receptor, state, verifier):
        try:
            code = drive.esperar_codigo(receptor, state, self._timeout)
            tok = drive.intercambiar_codigo(self._id, self._secret, code, verifier, receptor.redirect_uri,
                                            self._transport)
            info = drive.DriveClient(self._id, self._secret, tok["refresh_token"], transport=self._transport).about()
            self._fin(n, estado="listo", refresh=tok["refresh_token"], correo=info.get("correo") or "")
        except StorageError as e:                                 # mensajes de drive.py: cortos y sin secretos
            _dlog(f"drive login: {type(e).__name__}: {e}")
            self._fin(n, estado="error", error=str(e))
        except Exception as e:                                    # noqa: BLE001
            _dlog(f"drive login: {type(e).__name__}")
            self._fin(n, estado="error", error="No se pudo iniciar sesión con Google")
