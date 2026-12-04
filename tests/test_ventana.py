"""Ventana propia: validar tamaño y posición guardados contra los monitores (función pura, monitores inyectados)."""
import os
os.environ.setdefault("DJHUB_SIN_AVISOS", "1")   # sin avisos reales de Windows al probar
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from djhub.ui.server import ventana_valida  # noqa: E402

MIN = (1040, 700)
UNO = [(0, 0, 1920, 1040)]
DOS = [(0, 0, 1920, 1040), (1920, 0, 2560, 1400)]       # principal + uno a la derecha
IZQ = [(0, 0, 1920, 1040), (-1280, 0, 1280, 984)]       # uno a la izquierda (x negativa)


class VentanaValida(unittest.TestCase):
    def test_dentro_del_monitor_se_respeta(self):
        r = ventana_valida({"x": 100, "y": 80, "w": 1400, "h": 900, "max": False}, UNO, MIN)
        self.assertEqual(r, {"x": 100, "y": 80, "w": 1400, "h": 900, "max": False})

    def test_monitor_secundario_a_la_derecha_y_a_la_izquierda(self):
        r = ventana_valida({"x": 2200, "y": 100, "w": 1400, "h": 900, "max": True}, DOS, MIN)
        self.assertEqual((r["x"], r["y"], r["max"]), (2200, 100, True))
        r = ventana_valida({"x": -1200, "y": 50, "w": 1100, "h": 800, "max": False}, IZQ, MIN)
        self.assertEqual((r["x"], r["y"]), (-1200, 50))

    def test_monitor_desconectado_centra(self):
        # estaba en el segundo monitor, que ya no está
        r = ventana_valida({"x": 2200, "y": 100, "w": 1400, "h": 900, "max": False}, UNO, MIN)
        self.assertIsNone(r["x"])
        self.assertIsNone(r["y"])
        self.assertEqual((r["w"], r["h"]), (1400, 900))

    def test_barra_fuera_de_pantalla_centra(self):
        # arriba de la pantalla: la barra no se alcanza
        self.assertIsNone(ventana_valida({"x": 100, "y": -500, "w": 1400, "h": 900}, UNO, MIN)["x"])
        # debajo del borde inferior
        self.assertIsNone(ventana_valida({"x": 100, "y": 1030, "w": 1400, "h": 900}, UNO, MIN)["x"])
        # casi toda a la derecha: queda poco ancho visible
        self.assertIsNone(ventana_valida({"x": 1900, "y": 100, "w": 1400, "h": 900}, UNO, MIN)["x"])

    def test_tamano_minimo(self):
        r = ventana_valida({"x": 100, "y": 100, "w": 300, "h": 200}, UNO, MIN)
        self.assertEqual((r["w"], r["h"]), MIN)

    def test_tamano_no_pasa_del_monitor(self):
        r = ventana_valida({"x": 0, "y": 0, "w": 5000, "h": 3000}, UNO, MIN)
        self.assertEqual((r["w"], r["h"]), (1920, 1040))
        # monitor más chico que el mínimo: gana el mínimo
        r = ventana_valida({"x": 0, "y": 0, "w": 1200, "h": 800}, [(0, 0, 800, 600)], MIN)
        self.assertEqual((r["w"], r["h"]), MIN)

    def test_estado_invalido(self):
        for malo in (None, {}, {"x": 1, "y": 2}, {"w": "ancho", "h": 5}, "texto"):
            self.assertIsNone(ventana_valida(malo, UNO, MIN))

    def test_sin_posicion_o_sin_monitores(self):
        r = ventana_valida({"w": 1300, "h": 800}, UNO, MIN)
        self.assertEqual((r["x"], r["y"], r["w"], r["h"]), (None, None, 1300, 800))
        r = ventana_valida({"x": 5, "y": 5, "w": 1300, "h": 800}, [], MIN)
        self.assertEqual((r["x"], r["w"]), (None, 1300))


class Arrastrar(unittest.TestCase):
    def test_sin_ventana_no_lanza(self):
        from unittest import mock
        from djhub.ui import server
        api = server.VentanaApi()
        self.assertTrue(callable(getattr(api, "arrastrar", None)))
        with mock.patch.object(server, "_hwnd_ventana", return_value=None):
            self.assertFalse(api.arrastrar())
        with mock.patch.object(server, "_hwnd_ventana", side_effect=RuntimeError("sin ventana")):
            self.assertFalse(api.arrastrar())


class Portapapeles(unittest.TestCase):
    def test_leer_devuelve_texto_sin_lanzar(self):
        from djhub.ui import server
        api = server.VentanaApi()
        self.assertTrue(callable(getattr(api, "leer_portapapeles", None)))
        self.assertIsInstance(api.leer_portapapeles(), str)   # "" si no hay portapapeles o texto


if __name__ == "__main__":
    unittest.main()
