"""Aviso de Windows: texto del mensaje y no avisar con la ventana al frente. El toast real está simulado."""
import os
os.environ.setdefault("DJHUB_SIN_AVISOS", "1")   # sin avisos reales de Windows al probar
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from djhub.core import notify  # noqa: E402


def dl(listo=0, error=0, status="lista"):
    return {"kind": "descarga", "label": "x", "status": status, "counts": {"listo": listo, "error": error}, "tracks": listo + error}


class Notify(unittest.TestCase):
    def setUp(self):
        notify.STATE.update(hb=0, pending=[])
        self.calls, self.ev = [], threading.Event()

    def runner(self, t, b):
        self.calls.append((t, b))
        self.ev.set()

    def test_messages(self):
        self.assertEqual(notify.build_message([dl(12, 1)])[1], "Descargas listas: 12 canciones (1 falló)")
        self.assertEqual(notify.build_message([dl(1)])[1], "Descargas listas: 1 canción")
        self.assertEqual(notify.build_message([dl(5, 2), dl(3)])[1], "Descargas listas: 8 canciones (2 fallaron)")
        one = {"kind": "biblioteca", "label": "Procesando: A - B", "status": "lista", "counts": {"listo": 1}, "tracks": 1}
        self.assertEqual(notify.build_message([one])[1], "Proceso terminado: A - B")
        many = {"kind": "biblioteca", "label": "3 canciones procesándose", "status": "lista", "counts": {"listo": 3}, "tracks": 3}
        self.assertEqual(notify.build_message([many])[1], "3 canciones procesadas")

    def test_skip_when_focused_or_disabled(self):
        notify.set_focus(True)
        self.assertFalse(notify.job_done(dl(1), False, True, self.runner))
        notify.set_focus(False)
        self.assertFalse(notify.job_done(dl(1), False, False, self.runner))
        self.assertEqual(self.calls, [])

    def test_fires_when_unfocused_and_queue_empty(self):
        self.assertFalse(notify.job_done(dl(2), True, True, self.runner))     # aún hay más en espera: acumula
        self.assertTrue(notify.job_done(dl(3, 1), False, True, self.runner))
        self.assertTrue(self.ev.wait(2))
        self.assertEqual(self.calls[0][1], "Descargas listas: 5 canciones (1 falló)")
        self.assertEqual(notify.STATE["pending"], [])

    def test_heartbeat_window(self):
        notify.set_focus(True)
        self.assertTrue(notify.is_focused())
        notify.STATE["hb"] -= notify.FOCUS_TTL + 1          # sin latidos recientes: ya no cuenta como enfocada
        self.assertFalse(notify.is_focused())
        self.assertTrue(notify.job_done(dl(1), False, True, self.runner))
        notify.set_focus(True)
        notify.set_focus(False)                              # perder el foco avisa al instante
        self.assertFalse(notify.is_focused())

    def test_no_toast_off_windows(self):
        if not sys.platform.startswith("win"):
            self.assertFalse(notify.run_toast("a", "b"))


if __name__ == "__main__":
    unittest.main()
