"""Listas de canciones: reglas vivas + a mano, orden, persistencia y seguimiento de rutas."""
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from djhub.core import catalog, listas  # noqa: E402
from djhub.core import organizer as om  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "sample.m4a"


def fila(root, folder, name, sub=""):
    return {"path": str(Path(root, folder, name + ".mp3")), "folder": folder, "subgenero": sub, "name": name}


class Listas(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["DJHUB_DATA"] = os.path.join(self.tmp.name, "data")
        self.root = Path(self.tmp.name, "Music")
        self.root.mkdir()
        Path(self.tmp.name, "_config").mkdir()
        self.cfg = mock.patch.dict(om.C, {"root": self.root, "trash": Path(self.tmp.name, "_papelera"),
                                          "cfgdir": Path(self.tmp.name, "_config"),
                                          "default_genre": {"folder": "Sin clasificar"}, "genres": []}, clear=False)
        self.cfg.start()
        self.ci = mock.patch.object(om, "collection_index")
        self.ci.start()
        r = str(self.root)
        self.filas = [fila(r, "Techno", "Zeta - Uno", "Peak"), fila(r, "Techno", "Alfa - Dos", "Acid"),
                      fila(r, "Acid", "Beta - Tres", "Acid"), fila(r, "Psy", "Gama - Cuatro", "Full On")]

    def tearDown(self):
        self.ci.stop()
        self.cfg.stop()
        self.tmp.cleanup()

    def nombres(self, l):
        return [Path(p).stem for p in listas.canciones(l, self.filas)]

    def test_crear_y_validar(self):
        self.assertEqual(listas.cargar(), [])
        with self.assertRaises(ValueError):
            listas.guardar_lista({"nombre": "  "})
        a = listas.guardar_lista({"nombre": "Warmup", "carpetas": ["Techno"]})
        with self.assertRaises(ValueError) as cm:
            listas.guardar_lista({"nombre": "warmup"})
        self.assertEqual(str(cm.exception), "Ya hay una lista con ese nombre")
        b = listas.guardar_lista({"id": a["id"], "nombre": "Warmup 2", "carpetas": ["Techno", "Psy"]})
        self.assertEqual((b["id"], len(listas.cargar())), (a["id"], 1))
        self.assertEqual(listas.obtener(a["id"])["carpetas"], ["Techno", "Psy"])
        self.assertTrue(listas.borrar(a["id"]) and not listas.borrar(a["id"]))

    def test_orden_regla_y_manuales(self):
        l = listas.guardar_lista({"nombre": "X", "carpetas": ["Techno", "Acid"]})
        l = listas.agregar(l["id"], [self.filas[3]["path"], self.filas[3]["path"]])
        self.assertEqual(self.nombres(l), ["Beta - Tres", "Alfa - Dos", "Zeta - Uno", "Gama - Cuatro"])
        self.assertEqual(len(l["agregadas"]), 1)

    def test_carpetas_y_subgeneros_combinados(self):
        l = listas.guardar_lista({"nombre": "X", "carpetas": ["Psy"], "subgeneros": ["Acid"]})
        self.assertEqual(sorted(self.nombres(l)), ["Alfa - Dos", "Beta - Tres", "Gama - Cuatro"])
        self.assertEqual(listas.conteos_subgeneros(self.filas), {"Peak": 1, "Acid": 2, "Full On": 1})
        gone = listas.guardar_lista({"nombre": "Y", "carpetas": ["Ya no existe"]})
        self.assertEqual(self.nombres(gone), [])

    def test_sacar_y_agregar(self):
        l = listas.guardar_lista({"nombre": "X", "carpetas": ["Techno"]})
        p = self.filas[0]["path"]
        l = listas.sacar(l["id"], [p], self.filas)               # entra por regla: va a sacadas
        self.assertNotIn("Zeta - Uno", self.nombres(l))
        self.assertEqual(len(l["sacadas"]), 1)
        l = listas.agregar(l["id"], [p])                         # agregar la quita de sacadas
        self.assertEqual((l["sacadas"], "Zeta - Uno" in self.nombres(l)), ([], True))
        l = listas.sacar(l["id"], [p], self.filas)               # agregada y por regla: se quita de ambos lados
        self.assertEqual((l["agregadas"], len(l["sacadas"])), ([], 1))
        l = listas.agregar(l["id"], [self.filas[3]["path"]])
        l = listas.sacar(l["id"], [self.filas[3]["path"]], self.filas)    # solo manual: no va a sacadas
        self.assertEqual((l["agregadas"], len(l["sacadas"])), ([], 1))
        l2 = listas.guardar_lista({"nombre": "Z"})
        l2 = listas.agregar(l2["id"], ["a.mp3"])
        self.assertEqual(listas.sacar(l2["id"], ["a.mp3"])["sacadas"], [])
        self.assertEqual(listas.sacar(l2["id"], ["b.mp3"])["sacadas"], ["b.mp3"])   # sin filas y no agregada

    def test_renombrar_y_persistencia(self):
        l = listas.guardar_lista({"nombre": "X"})
        listas.agregar(l["id"], ["v.mp3", "w.mp3"])
        listas.sacar(l["id"], ["s.mp3"])
        self.assertEqual(listas.renombrar({"v.mp3": "n.mp3", "s.mp3": "t.mp3", "nada": "x"}), 2)
        self.assertEqual(listas.renombrar({"nada": "x"}), 0)
        d = listas.obtener(l["id"])
        self.assertEqual((d["agregadas"], d["sacadas"]), (["n.mp3", "w.mp3"], ["t.mp3"]))
        self.assertTrue(Path(self.tmp.name, "_config", "listas.json").is_file())
        self.assertFalse(Path(self.tmp.name, "_config", "listas.json.tmp").exists())
        self.assertEqual(listas.cargar()[0]["agregadas"], ["n.mp3", "w.mp3"])

    @unittest.skipUnless(FIX.is_file(), "falta sample.m4a")
    def test_catalog_edit_sigue_la_ruta(self):
        for f in ("Techno", "Acid"):
            (self.root / f).mkdir()
        src = self.root / "Techno" / "A - B.m4a"
        shutil.copy(FIX, src)
        l = listas.guardar_lista({"nombre": "X"})
        listas.agregar(l["id"], [str(src)])
        r = catalog.edit(str(src), {"folder": "Acid"})
        self.assertTrue(r["ok"], r)
        self.assertEqual(listas.obtener(l["id"])["agregadas"], [r["path"]])
        d = catalog.delete([r["path"]])
        self.assertEqual(listas.obtener(l["id"])["agregadas"], [d["moved"][r["path"]]])
        catalog.undo(d["moved"])
        self.assertEqual(listas.obtener(l["id"])["agregadas"], [r["path"]])


if __name__ == "__main__":
    unittest.main()
