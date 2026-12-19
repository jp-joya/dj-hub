"""Pruebas de exportación, filtrado, aplicación e integración por Sharing de configuración de VirtualDJ."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from djhub.sharing import sync, vdj_config
from djhub.sharing.storage import AccesoDenegado, LocalStorage

SETTINGS_EJEMPLO = """<?xml version="1.0" encoding="UTF-8"?>
<settings>
 <audioConfig current="config 1">
  <setup name="ASIO4ALL"><line /></setup>
 </audioConfig>
 <automation>
  <autoBPMMatch modified="yes">no</autoBPMMatch>
  <quantizeLoop modified="yes">yes</quantizeLoop>
 </automation>
 <controls>
  <vinylMode modified="yes">yes</vinylMode>
  <crossfaderDisable modified="yes">yes</crossfaderDisable>
  <internalPluginLocations>C:\\Program Files\\Plugins</internalPluginLocations>
 </controls>
 <skins>
  <keyDisplay modified="yes">Harmonic</keyDisplay>
  <skinPosition>(0x0 1920x1080)</skinPosition>
  <skinWindows><w /></skinWindows>
 </skins>
 <browser>
  <fontSize modified="yes">1.0</fontSize>
  <rootFoldersLocation>E:\\Docs\\DJ\\Music</rootFoldersLocation>
  <lastSelectedFolder>E:\\Docs\\DJ\\Music\\Techno</lastSelectedFolder>
  <seratoFolder>C:\\Users\\demo\\Music\\_Serato_</seratoFolder>
 </browser>
 <internet>
  <internetLogin>usuario@ejemplo.com</internetLogin>
  <internetProxyPassword>secreto123</internetProxyPassword>
  <gdriveRefreshCode>tok_privado</gdriveRefreshCode>
 </internet>
 <broadcast>
  <broadcastVideoKey>llave_stream</broadcastVideoKey>
 </broadcast>
 <options>
  <language>Spanish</language>
  <loadSecurity>silent</loadSecurity>
  <lastUsedBuild>9813</lastUsedBuild>
  <guid>11111111-2222-3333-4444-555555555555</guid>
  <databaseBackupLocation>D:\\Backups</databaseBackupLocation>
 </options>
</settings>
"""

MAPPER_XML = '<mapper device="KEYBOARD" version="801"><map value="A" action="play_pause"/></mapper>'
PAD_XML = '<page name="FLX4 Pad FX"><pad num="1" action="effect_active"/></page>'


def _poblar_vdj(home: Path, *, settings=SETTINGS_EJEMPLO, mapper=MAPPER_XML, pad=PAD_XML):
    home.mkdir(parents=True, exist_ok=True)
    if settings is not None:
        (home / "settings.xml").write_text(settings, encoding="utf-8")
    if mapper is not None:
        (home / "Mappers").mkdir(exist_ok=True)
        (home / "Mappers" / "KEYBOARD - custom.xml").write_text(mapper, encoding="utf-8")
    if pad is not None:
        (home / "Pads").mkdir(exist_ok=True)
        (home / "Pads" / "FLX4 Pad FX.xml").write_text(pad, encoding="utf-8")


class TestVdjConfigLocal(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_filtrar_ajustes_quita_datos_personales_y_maquina(self):
        aj, ver, omit = vdj_config.filtrar_ajustes(SETTINGS_EJEMPLO)
        self.assertEqual(ver, "9813")
        self.assertGreater(omit, 0)
        self.assertEqual(aj["automation"]["autoBPMMatch"], "no")
        self.assertEqual(aj["controls"]["vinylMode"], "yes")
        self.assertEqual(aj["skins"]["keyDisplay"], "Harmonic")
        self.assertEqual(aj["browser"]["fontSize"], "1.0")
        self.assertEqual(aj["options"]["language"], "Spanish")
        blob = json.dumps(aj, ensure_ascii=False).lower()
        for prohibido in ("audioconfig", "asio4all", "internet", "usuario@ejemplo.com", "secreto123",
                          "tok_privado", "broadcast", "llave_stream", "11111111", "skinposition",
                          "rootfolderslocation", "lastselectedfolder", "seratofolder", "c:\\", "e:\\", "d:\\"):
            self.assertNotIn(prohibido, blob)

    def test_exportar_carpeta_y_seleccion_de_items(self):
        home = self.base / "vdj-a"
        _poblar_vdj(home)
        with mock.patch("djhub.analyzer.vdj.virtualdj_running", return_value=False):
            info = vdj_config.inspeccionar_carpeta(home)
        self.assertTrue(info["encontrado"])
        self.assertEqual(info["version_vdj"], "9813")
        self.assertEqual(info["mappers"], ["KEYBOARD - custom.xml"])
        self.assertEqual(info["pads"], ["FLX4 Pad FX.xml"])
        self.assertGreater(info["ajustes_n"], 0)

        solo_pads = vdj_config.exportar_carpeta(home, items=["pads"], autor="Ana")
        self.assertEqual(solo_pads["items"], ["pads"])
        self.assertEqual(solo_pads["mappers"], [])
        self.assertEqual(solo_pads["ajustes"], {})
        self.assertEqual(len(solo_pads["pads"]), 1)

    def test_exportar_zip_anidado(self):
        zp = self.base / "respaldo.zip"
        with zipfile.ZipFile(zp, "w") as z:
            z.writestr("VirtualDJ-backup/AppData-Local-VirtualDJ/settings.xml", SETTINGS_EJEMPLO)
            z.writestr("VirtualDJ-backup/AppData-Local-VirtualDJ/Mappers/KEYBOARD - custom.xml", MAPPER_XML)
            z.writestr("VirtualDJ-backup/AppData-Local-VirtualDJ/Pads/FLX4 Pad FX.xml", PAD_XML)
            z.writestr("VirtualDJ-backup/D-VirtualDJ/database.xml", "<VirtualDJ_Database/>")
        paq = vdj_config.exportar_zip(zp, autor="Ana")
        self.assertEqual(paq["items"], ["mappers", "pads", "ajustes"])
        self.assertEqual(paq["version_vdj"], "9813")
        self.assertEqual(paq["resumen"]["mappers"], 1)
        self.assertEqual(paq["resumen"]["pads"], 1)
        self.assertNotIn("internet", paq["ajustes"])

    def test_validar_paquete_rechaza_rutas_inseguras_y_refiltra_remoto(self):
        malo_nombre = {"programa": "virtualdj", "mappers": [{"nombre": "../evil.xml", "contenido": MAPPER_XML}]}
        with self.assertRaises(ValueError):
            vdj_config.validar_paquete(malo_nombre)

        remoto_sucio = {
            "programa": "virtualdj",
            "autor": "Alguien",
            "mappers": [],
            "pads": [],
            "ajustes": {
                "internet": {"internetLogin": "malo@evil.com"},
                "controls": {"vinylMode": "yes", "secretToken": "xyz", "otro": "C:\\Windows\\System32"},
            },
        }
        limpio = vdj_config.validar_paquete(remoto_sucio)
        self.assertNotIn("internet", limpio["ajustes"])
        self.assertEqual(limpio["ajustes"]["controls"], {"vinylMode": "yes"})

    def test_aplicar_fusiona_settings_hace_backup_y_bloquea_si_vdj_abierto(self):
        home_a = self.base / "vdj-a"
        home_b = self.base / "vdj-b"
        _poblar_vdj(home_a)
        _poblar_vdj(
            home_b,
            settings="""<?xml version="1.0" encoding="UTF-8"?>
<settings>
 <audioConfig current="mi-placa"><setup name="MiInterfaz"/></audioConfig>
 <internet><internetLogin>beto@ejemplo.com</internetLogin></internet>
 <options><lastUsedBuild>9500</lastUsedBuild><guid>guid-de-beto</guid></options>
 <controls><vinylMode>no</vinylMode></controls>
</settings>""",
            mapper='<mapper device="KEYBOARD"><map value="Z" action="cue"/></mapper>',
            pad=None,
        )
        paq = vdj_config.exportar_carpeta(home_a, autor="Ana")

        with mock.patch("djhub.analyzer.vdj.virtualdj_running", return_value=True):
            with self.assertRaises(RuntimeError):
                vdj_config.aplicar_paquete(paq, home_b)

        with mock.patch("djhub.analyzer.vdj.virtualdj_running", return_value=False):
            res = vdj_config.aplicar_paquete(paq, home_b)

        self.assertEqual(res["aplicados"]["mappers"], ["KEYBOARD - custom.xml"])
        self.assertEqual(res["aplicados"]["pads"], ["FLX4 Pad FX.xml"])
        self.assertGreater(res["aplicados"]["ajustes"], 0)
        self.assertIn("9813", res["aviso_version"])
        self.assertIn("9500", res["aviso_version"])
        bdir = Path(res["backup"])
        self.assertTrue((bdir / "settings.xml").is_file())
        self.assertTrue((bdir / "Mappers" / "KEYBOARD - custom.xml").is_file())

        # Los datos personales y de hardware de Beto siguen intactos; las preferencias de Ana se fusionaron
        final_xml = (home_b / "settings.xml").read_text("utf-8")
        self.assertIn("beto@ejemplo.com", final_xml)
        self.assertIn("MiInterfaz", final_xml)
        self.assertIn("guid-de-beto", final_xml)
        self.assertIn("<vinylMode>yes</vinylMode>", final_xml)
        self.assertIn("<keyDisplay>Harmonic</keyDisplay>", final_xml)
        self.assertTrue((home_b / "Pads" / "FLX4 Pad FX.xml").is_file())


class TestVdjConfigSharing(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.nube_dir = self.base / "nube"
        self.nube = LocalStorage(self.nube_dir)

    def tearDown(self):
        self._tmp.cleanup()

    def _motor(self, nombre: str, rol: str, vdj_dir: Path) -> sync.Sharing:
        cfg_dir = self.base / f"cfg-{nombre}"
        dat_dir = self.base / f"dat-{nombre}"
        mus_dir = self.base / f"mus-{nombre}"
        for d in (cfg_dir, dat_dir, mus_dir):
            d.mkdir(parents=True, exist_ok=True)
        conn = {
            "backend": "local",
            "nombre_biblioteca": "Crew",
            "mi_nombre": nombre,
            "rol": rol,
            "carpeta": str(self.nube_dir),
            "es_creador": rol == "manager",
        }
        raw = {"music_root": str(mus_dir), "analyzer": {"virtualdj_home": str(vdj_dir)},
               "sharing": {"backend": "local"}}
        with mock.patch.dict(os.environ, {"DJHUB_CONFIG": str(cfg_dir), "DJHUB_DATA": str(dat_dir)}):
            m = sync.Sharing(raw=raw, conn=conn)
        m.storage = self.nube
        return m

    def test_publicar_listar_y_aplicar_entre_dos_pcs(self):
        vdj_a = self.base / "vdj-ana"
        vdj_b = self.base / "vdj-beto"
        _poblar_vdj(vdj_a)
        _poblar_vdj(vdj_b, settings="<settings><internet><internetLogin>b@x.com</internetLogin></internet><controls><vinylMode>no</vinylMode></controls></settings>", mapper=None, pad=None)

        ana = self._motor("Ana", "manager", vdj_a)
        beto = self._motor("Beto", "listener", vdj_b)

        # Listener no puede subir configuración
        with self.assertRaises(AccesoDenegado):
            beto.publicar_vdj()

        pub = ana.publicar_vdj()
        self.assertEqual(pub["autor"], "Ana")
        self.assertEqual(pub["resumen"]["mappers"], 1)

        disp = beto.vdj_disponibles()
        self.assertEqual(len(disp), 1)
        self.assertEqual(disp[0]["nombre"], "Ana")
        self.assertFalse(disp[0]["es_mio"])

        res = beto.aplicar_vdj("Ana", comprobar_abierto=False)
        self.assertEqual(res["aplicados"]["mappers"], ["KEYBOARD - custom.xml"])
        final = (vdj_b / "settings.xml").read_text("utf-8")
        self.assertIn("b@x.com", final)
        self.assertIn("<vinylMode>yes</vinylMode>", final)

    def test_rutas_http_vdj(self):
        from djhub.ui import server
        vdj_a = self.base / "vdj-http"
        _poblar_vdj(vdj_a)
        ana = self._motor("Ana", "manager", vdj_a)

        with mock.patch("djhub.sharing.sync.instancia", return_value=ana), \
                mock.patch("djhub.analyzer.vdj.virtualdj_running", return_value=False):
            r0 = server.sharing_api("GET", "/api/sharing/vdj", {}, {})
            self.assertTrue(r0["ok"])
            self.assertTrue(r0["local"]["encontrado"])
            self.assertEqual(r0["compartidas"], [])

            r1 = server.sharing_api("POST", "/api/sharing/vdj/publicar", {}, {"items": ["mappers", "ajustes"]})
            self.assertTrue(r1["ok"])
            self.assertEqual(r1["items"], ["mappers", "ajustes"])

            r2 = server.sharing_api("GET", "/api/sharing/vdj", {}, {})
            self.assertEqual(len(r2["compartidas"]), 1)
            self.assertTrue(r2["compartidas"][0]["es_mio"])

            r3 = server.sharing_api("POST", "/api/sharing/vdj/aplicar", {},
                                    {"miembro": "Ana", "items": ["mappers", "ajustes"]})
            self.assertTrue(r3["ok"])
            self.assertEqual(r3["aplicados"]["mappers"], ["KEYBOARD - custom.xml"])


if __name__ == "__main__":
    unittest.main()
