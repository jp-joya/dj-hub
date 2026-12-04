"""Guardar un cambio parcial de la config (p. ej. el programa DJ) no exige mandar la carpeta de música."""
import os
os.environ.setdefault("DJHUB_SIN_AVISOS", "1")   # sin avisos reales de Windows al probar
import unittest
from unittest import mock

from djhub.ui import server


class GuardadoParcial(unittest.TestCase):
    def guardar(self, guardada, cambio):
        out = {}
        with mock.patch.object(server.hubcfg, "load_raw", return_value=guardada), \
             mock.patch.object(server.hubcfg, "save_raw", side_effect=out.update), \
             mock.patch.object(server, "reload_config", return_value=True), \
             mock.patch.object(server.Path, "mkdir"):
            return server.save_config(cambio), out

    def test_cambio_parcial_conserva_lo_demas(self):
        r, out = self.guardar({"music_root": "M:/musica", "inbox": "Nuevas"}, {"export": {"target": "rekordbox"}})
        self.assertTrue(r["ok"])
        self.assertEqual((out["music_root"], out["inbox"], out["export"]), ("M:/musica", "Nuevas", {"target": "rekordbox"}))

    def test_sin_carpeta_en_ningun_lado(self):
        r, out = self.guardar({}, {"export": {"target": "virtualdj"}})
        self.assertFalse(r["ok"])
        self.assertEqual(out, {})


if __name__ == "__main__":
    unittest.main()
