"""Sharing: organización de carpetas por persona, destino al bajar y «Sincronizar con…».

Sin red: la nube es una carpeta y cada «PC» usa carpetas temporales (ver `PC` en test_sharing). Mover usa
`catalog.edit` de verdad, con la raíz de la biblioteca apuntando al tempdir y sin reescribir tags.
"""
import os
os.environ.setdefault("DJHUB_SIN_AVISOS", "1")   # sin avisos reales de Windows al probar
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from test_sharing import PC, SAMPLE  # noqa: E402

from djhub.analyzer import cache  # noqa: E402
from djhub.core import organizer as om  # noqa: E402
from djhub.sharing import sync  # noqa: E402
from djhub.sharing.storage import AccesoDenegado, LocalStorage  # noqa: E402

ORG_ANA = "usuarios/Ana/organizacion.json"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.nube = LocalStorage(self.base / "nube")
        self.avisos = []
        self.A, self.B = PC(self.base, "ana"), PC(self.base, "beto")

    def tearDown(self):
        self.tmp.cleanup()

    def motor(self, pc, nombre, rol="manager", storage=None):
        conn = {"backend": "local", "rol": rol, "mi_nombre": nombre, "nombre_biblioteca": "Crew", "miembro_id": nombre}
        return sync.Sharing(raw=dict(pc.raw), conn=conn, storage=storage or self.nube,
                            aviso=lambda t, c: self.avisos.append((t, c)), sleep=lambda s: None)

    def org(self, clave=ORG_ANA):
        return self.nube.get_json(clave)

    def sha(self, p):
        return hashlib.sha256(Path(p).read_bytes()).hexdigest()


class Publicar(Base):
    def test_publica_las_elegibles_y_solo_si_cambia(self):
        with self.A:
            self.A.cancion("Hard Techno", "Uno - Tema Uno", dur=200)
            self.A.cancion("Propias", "Yo - Edit Propio", dur=100, extra=b"y")          # excluida
            self.A.cancion("_papelera", "Basura - Vieja", dur=100, extra=b"z")          # técnica
            self.A.cancion("Acid", "Sin - Analizar", dur=100, extra=b"w", registrar=False)
            ana = self.motor(self.A, "Ana")
            self.assertTrue(ana.publicar_organizacion())
            d = self.org()
            self.assertEqual(len(d["canciones"]), 1)
            e = next(iter(d["canciones"].values()))
            self.assertEqual((e["carpeta"], e["artista"], e["titulo"], e["duracion"]), ("Hard Techno", "Uno", "Tema Uno", 200.0))
            self.assertTrue(d["actualizado"])
            antes = (self.base / "nube" / ORG_ANA).stat().st_mtime_ns
            self.assertFalse(ana.publicar_organizacion())                               # sin cambios: no escribe
            self.assertEqual((self.base / "nube" / ORG_ANA).stat().st_mtime_ns, antes)
            self.A.cancion("Acid", "Dos - Tema Dos", dur=210, extra=b"dos")
            self.assertTrue(ana.publicar_organizacion())
            self.assertEqual(len(self.org()["canciones"]), 2)

    def test_incluye_lo_que_no_subo_pero_no_lo_privado(self):
        with self.A:
            self.A.cancion("Hard Techno", "Uno - Tema Uno")
            self.A.cancion("Industrial", "Dos - No Subo", extra=b"dos")
            self.A.cancion("Propias", "Yo - Mi Edit", extra=b"yo")
            self.A.raw = {**self.A.raw, "sharing": {"excluir": ["Propias", "Industrial"]}}
            self.assertTrue(self.motor(self.A, "Ana").publicar_organizacion())
            carpetas = sorted(e["carpeta"] for e in self.org()["canciones"].values())
            self.assertEqual(carpetas, ["Hard Techno", "Industrial"])

    def test_la_firma_sobrevive_al_reinicio(self):
        with self.A:
            self.A.cancion("Hard Techno", "Uno - Tema Uno")
            self.assertTrue(self.motor(self.A, "Ana").publicar_organizacion())
            self.assertFalse(self.motor(self.A, "Ana").publicar_organizacion())

    def test_sin_canciones_no_publica(self):
        with self.A:
            self.assertFalse(self.motor(self.A, "Ana").publicar_organizacion())
        self.assertIsNone(self.org())

    def test_listener_no_escribe(self):
        class SoloLectura(LocalStorage):
            def put_json(self, key, obj):
                raise AccesoDenegado("solo lectura")
        with self.B:
            self.B.cancion("Hard Techno", "Uno - Tema Uno")
            lis = self.motor(self.B, "Lis", "listener", SoloLectura(self.base / "nube"))
            self.assertFalse(lis.publicar_organizacion())
            self.assertNotIn("org_firma", lis.est)                                      # lo reintenta cuando pueda

    def test_el_vigilante_y_la_subida_la_publican(self):
        with self.A:
            self.A.cancion("Hard Techno", "Uno - Tema Uno")
            ana = self.motor(self.A, "Ana")
            ana.encolar_biblioteca()
            self.assertTrue(ana.esperar_subida())
            self.assertEqual(len(self.org()["canciones"]), 1)                           # al terminar la subida
            self.A.cancion("Acid", "Dos - Tema Dos", dur=210, extra=b"dos", registrar=True)
            ana.revisar()                                                               # en la vuelta del vigilante
            self.assertEqual(len(self.org()["canciones"]), 2)


class Mundo(Base):
    """Ana tiene su biblioteca organizada y subida; Beto tiene la suya a medias."""

    def setUp(self):
        super().setUp()
        with self.A:
            self.uno = self.A.cancion("Hard Techno", "Artista Uno - Tema Uno", dur=200)
            self.dos = self.A.cancion("Psytrance", "Artista Dos - Tema Dos", dur=300, extra=b"dos")
            self.tres = self.A.cancion("Sin clasificar", "Artista Tres - Tema Tres", dur=250, extra=b"tres")
            self.cuatro = self.A.cancion("Acid", "Artista Cuatro - Tema Cuatro", dur=220, extra=b"cuatro")
            self.cinco = self.A.cancion("Schranz", "Artista Cinco - Tema Cinco", dur=230, extra=b"cinco")
            self.seis = self.A.cancion("Bounce", "Artista Seis - Tema Seis", dur=240, extra=b"seis")
            self.ana = self.motor(self.A, "Ana")
            self.ana.encolar_biblioteca()
            self.assertTrue(self.ana.esperar_subida())
        h5 = self.sha(self.cinco)                                                       # «Cinco» ya no está en la nube
        self.nube.delete(f"canciones/{h5}.m4a")
        self.nube.delete(f"analisis/{h5}.json")
        with self.B:
            self.b_uno = self.B.cancion("Acid", "Artista Uno - Tema Uno", dur=200)                      # mismo hash
            self.b_dos = self.B.cancion("Hard Techno", "Artista Dos - Tema Dos", dur=301, extra=b"otro")  # repetida
            self.b_tres = self.B.cancion("Hard Techno", "Artista Tres - Tema Tres", dur=250, extra=b"tres")
            self.b_cuatro = self.B.cancion("Propias", "Artista Cuatro - Tema Cuatro", dur=220, extra=b"cuatro")
            self.b_solo = self.B.cancion("Hard Techno", "Solo Beto - Tema Beto", dur=180, extra=b"beto")
            self.beto = self.motor(self.B, "Beto")

    # ------------------------------------------------------------ bajar con destino
    def hashes_para_bajar(self):
        return [f["hash"] for f in self.beto.comparar()["para_bajar"]]

    def test_organizaciones_no_me_incluye(self):
        with self.B:
            self.beto.publicar_organizacion()
            self.assertEqual([o["nombre"] for o in self.beto.organizaciones()], ["Ana"])
            self.assertEqual(self.beto.organizaciones()[0]["canciones"], 6)
        with self.A:
            self.assertEqual([o["nombre"] for o in self.ana.organizaciones()], ["Beto"])

    def test_bajar_por_defecto_va_a_sin_clasificar(self):
        with self.B:
            res = self.beto.bajar([self.sha(self.seis)])
            self.assertEqual(Path(res["rutas"][0]).parent.name, "Sin clasificar")
            res = self.beto.bajar([self.sha(self.seis)], destino="sin_clasificar")      # ya la tiene
            self.assertEqual(res["saltadas"], 1)

    def test_bajar_a_la_carpeta_del_miembro(self):
        with self.B:
            res = self.beto.bajar([self.sha(self.seis)], destino="Ana")
            self.assertEqual((res["bajadas"], res["errores"]), (1, []))
            self.assertEqual(Path(res["rutas"][0]).parent.name, "Bounce")
            self.assertIn("compartida", cache.load()[res["rutas"][0]])                  # llega analizada

    def test_miembro_con_sin_clasificar_o_sin_organizacion(self):
        with self.B:
            meta = self.beto.catalogo_nube()[self.sha(self.tres)]                        # Ana la tiene en Sin clasificar
            self.assertEqual(self.beto._carpeta_de_destino("Ana")(meta), "Sin clasificar")
            self.assertEqual(self.beto._carpeta_de_destino("Ana")(self.beto.catalogo_nube()[self.sha(self.seis)]), "Bounce")
            with self.assertRaises(KeyError):
                self.beto.bajar([self.sha(self.seis)], destino="Nadie")
            with self.assertRaises(ValueError):
                self.beto.bajar([self.sha(self.seis)], destino="Beto")                   # no soy yo

    def test_carpeta_de_la_nube_no_es_de_fiar(self):
        self.nube.put_json("usuarios/Mala/organizacion.json", {"canciones": {
            self.sha(self.seis): {"carpeta": "../_papelera", "artista": "Artista Seis", "titulo": "Tema Seis", "duracion": 240}}})
        with self.B:
            res = self.beto.bajar([self.sha(self.seis)], destino="Mala")
            self.assertEqual(Path(res["rutas"][0]).parent, self.B.musica / "Sin clasificar")

    # ---------------------------------------------------------------- plan
    def test_plan(self):
        with self.B:
            plan = self.beto.plan_sincronizar("Ana")
        movs = {Path(m["ruta"]).name: (m["de"], m["a"]) for m in plan["mover"]}
        self.assertEqual(movs, {"Artista Uno - Tema Uno.m4a": ("Acid", "Hard Techno"),          # por hash
                                "Artista Dos - Tema Dos.m4a": ("Hard Techno", "Psytrance")})    # por repetida
        self.assertEqual([(b["carpeta"], b["titulo"]) for b in plan["bajar"]], [("Bounce", "Tema Seis")])
        self.assertEqual(plan["no_en_nube"], 1)                                                  # Cinco
        self.assertEqual(plan["quedan"], 1)                                                      # Solo Beto
        self.assertEqual(plan["sin_cambio"], 2)       # Tres (Ana: Sin clasificar) y Cuatro (mía, en carpeta excluida)
        self.assertEqual(plan["bytes_bajar"], plan["bajar"][0]["size"])
        self.assertGreater(plan["bytes_bajar"], 0)
        r = sync.Sharing.resumen_plan(plan, muestra=1)
        json.dumps(r)
        self.assertEqual((r["mover"], r["bajar"], len(r["muestra"]["mover"])), (2, 1, 1))
        self.assertEqual({c["carpeta"]: (c["mover"], c["bajar"]) for c in r["carpetas"]},
                         {"Hard Techno": (1, 0), "Psytrance": (1, 0), "Bounce": (0, 1)})

    def test_plan_no_baja_lo_descartado(self):
        with self.B:
            self.beto.descartar([self.sha(self.seis)])
            self.assertEqual(self.beto.plan_sincronizar("Ana")["bajar"], [])

    def test_plan_sin_organizacion_del_otro(self):
        with self.A:
            with self.assertRaises(KeyError):
                self.ana.plan_sincronizar("Beto")

    # ------------------------------------------------------------ sincronizar
    def test_sincronizar_mueve_y_baja(self):
        exportaciones = []
        with self.B, mock.patch.dict(om.C, {"root": self.B.musica}), \
                mock.patch.object(om, "write_tags"), mock.patch.object(om, "genre_by_folder", return_value={}), \
                mock.patch("djhub.analyzer.vdj.database_for", return_value=""),                 mock.patch("djhub.exporters.after_import", side_effect=lambda raw, log=print: exportaciones.append(1)):
            res = self.beto.sincronizar("Ana")
            self.assertEqual((res["movidas"], res["bajadas"], res["errores"]), (2, 1, []))
            self.assertEqual(exportaciones, [1])                                        # una sola exportación
            m = self.B.musica
            self.assertTrue((m / "Hard Techno" / "Artista Uno - Tema Uno.m4a").is_file())
            self.assertTrue((m / "Psytrance" / "Artista Dos - Tema Dos.m4a").is_file())
            self.assertTrue((m / "Bounce" / "Artista Seis - Tema Seis.m4a").is_file())
            self.assertFalse(self.b_uno.exists() or self.b_dos.exists())
            self.assertTrue(self.b_tres.is_file() and self.b_cuatro.is_file() and self.b_solo.is_file())   # no se tocan
            c = cache.load()                                                            # la caché sigue a los archivos
            nuevo = str(m / "Hard Techno" / "Artista Uno - Tema Uno.m4a")
            self.assertEqual(c[nuevo]["bpm"], 150.0)
            self.assertNotIn(str(self.b_uno), c)
            self.assertTrue(c[nuevo]["manual"]["carpeta"])
            self.assertEqual(self.avisos[-1], ("Sharing", "Biblioteca sincronizada con Ana"))
            self.assertIsNone(self.beto._sincronia)
            again = self.beto.plan_sincronizar("Ana")                                   # ya quedó igual
            self.assertEqual((again["mover"], again["bajar"]), ([], []))
            self.assertEqual(len(self.org("usuarios/Beto/organizacion.json")["canciones"]), 5 + 1 - 1)   # publicó la suya

    def test_sincronizar_no_pisa_un_archivo(self):
        with self.B:
            ocupado = self.B.cancion("Hard Techno", "Artista Uno - Tema Uno", dur=500, extra=b"ocupado")   # otro tema, mismo nombre
        with self.B, mock.patch.dict(om.C, {"root": self.B.musica}), \
                mock.patch.object(om, "write_tags"), mock.patch.object(om, "genre_by_folder", return_value={}), \
                mock.patch("djhub.analyzer.vdj.database_for", return_value=""),                 mock.patch("djhub.exporters.after_import"):
            antes = ocupado.read_bytes()
            res = self.beto.sincronizar("Ana")
            self.assertEqual(res["movidas"], 1)                                         # solo «Dos»
            self.assertEqual(len(res["errores"]), 1)
            self.assertIn("Ya existe", res["errores"][0]["error"])
            self.assertEqual(ocupado.read_bytes(), antes)
            self.assertTrue(self.b_uno.is_file())                                       # la que no se pudo mover sigue donde estaba


    def test_sincronizar_actualiza_virtualdj_por_ruta(self):
        db = self.B.musica.parent / "database.xml"
        db.write_text('<?xml version="1.0" encoding="UTF-8"?>\n<VirtualDJ_Database Version="8">'
                      f'<Song FilePath="{self.b_uno}" FileSize="1"><Tags Author="Artista Uno"/></Song>'
                      '</VirtualDJ_Database>', "utf-8")
        with self.B, mock.patch.dict(om.C, {"root": self.B.musica}),                 mock.patch.object(om, "write_tags"), mock.patch.object(om, "genre_by_folder", return_value={}),                 mock.patch("djhub.analyzer.vdj.database_for", return_value=str(db)),                 mock.patch("djhub.analyzer.vdj.virtualdj_running", return_value=False),                 mock.patch("djhub.exporters.after_import"):
            res = self.beto.sincronizar("Ana")
        self.assertEqual(res["errores"], [])
        nuevo = self.B.musica / "Hard Techno" / "Artista Uno - Tema Uno.m4a"
        texto = db.read_text("utf-8")
        self.assertIn(str(nuevo), texto)                                                # mismo historial, ruta nueva
        self.assertNotIn(str(self.b_uno), texto)
        self.assertTrue(any((db.parent / "backups-djhub").glob("database-*.xml")))

    def test_sincronizar_con_virtualdj_abierto_no_empieza(self):
        with self.B, mock.patch.dict(om.C, {"root": self.B.musica}),                 mock.patch("djhub.analyzer.vdj.database_for", return_value="x.xml"),                 mock.patch("djhub.analyzer.vdj.virtualdj_running", return_value=True):
            with self.assertRaises(RuntimeError):
                self.beto.sincronizar("Ana")
        self.assertTrue(self.b_uno.is_file())                                           # no movió nada


if __name__ == "__main__":
    unittest.main()
