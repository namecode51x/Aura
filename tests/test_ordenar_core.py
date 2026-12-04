"""Pruebas con archivos reales en una carpeta temporal."""
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

from aura import ordenar_core as core


class OrdenarTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name).resolve()
        self.root, self.logs = base / "Downloads", base / "logs"
        self.root.mkdir()
        self.kw = {"raices": [self.root]}
        self.later = time.time() + 3600

    def tearDown(self):
        self.temp.cleanup()

    def put(self, name, text="x"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def plan(self, **extra):
        return core.planificar(self.root, ahora=self.later, **self.kw, **extra)

    def apply(self, plan_id, **extra):
        return core.aplicar(self.root, plan_id, logs=self.logs, ahora=self.later,
                            **self.kw, **extra)

    def undo(self):
        return core.deshacer(self.root, logs=self.logs, **self.kw)

    def names(self):
        return sorted(p.relative_to(self.root).as_posix()
                      for p in self.root.rglob("*") if p.is_file())

    def test_vista_previa_no_mueve(self):
        self.put("foto.JPG")
        result = self.plan()
        self.assertEqual(result["movimientos"][0]["destino"], "Imágenes/foto.JPG")
        self.assertEqual(self.names(), ["foto.JPG"])

    def test_aplicar_y_deshacer(self):
        for name in ("foto.jpg", "tarea.pdf", "raro.xyz"):
            self.put(name)
        result = self.apply(self.plan()["plan_id"])
        self.assertEqual(result["movidos"], 3)
        self.assertEqual(self.names(), ["Documentos/tarea.pdf", "Imágenes/foto.jpg", "Otros/raro.xyz"])
        self.assertEqual(self.undo()["devueltos"], 3)
        self.assertEqual(self.names(), ["foto.jpg", "raro.xyz", "tarea.pdf"])
        self.assertFalse(self.undo()["ok"])

    def test_no_sobrescribe(self):
        self.put("Documentos/a.pdf", "viejo")
        self.put("a.pdf", "nuevo")
        self.apply(self.plan()["plan_id"])
        self.assertEqual((self.root / "Documentos/a.pdf").read_text(), "viejo")
        self.assertEqual((self.root / "Documentos/a (2).pdf").read_text(), "nuevo")

    def test_plan_viejo_se_rechaza(self):
        self.put("a.pdf")
        old = self.plan()["plan_id"]
        self.put("b.pdf")
        self.assertFalse(self.apply(old)["ok"])
        self.assertEqual(self.names(), ["a.pdf", "b.pdf"])

    def test_saltados(self):
        for name in (".env", "juego.crdownload", "desktop.ini", "acceso.lnk", "dir/dentro.pdf"):
            self.put(name)
        result = self.plan()
        self.assertEqual(result["movimientos"], [])
        self.assertEqual(len(result["saltados"]), 4)

    def test_reciente_se_salta(self):
        self.put("a.pdf")
        result = core.planificar(self.root, **self.kw)
        self.assertEqual(result["movimientos"], [])

    def test_fuera_de_lo_permitido(self):
        self.assertFalse(core.planificar(self.root.parent, **self.kw)["ok"])
        self.assertFalse(core.planificar(self.root / ".." / "logs", **self.kw)["ok"])

    @unittest.skipIf(os.name == "nt", "crear symlinks en Windows pide permisos")
    def test_destino_que_es_enlace(self):
        outside = self.root.parent / "fuera"
        outside.mkdir()
        (self.root / "Documentos").symlink_to(outside, target_is_directory=True)
        self.put("a.pdf")
        self.assertEqual(self.plan()["movimientos"], [])
        self.assertEqual(list(outside.iterdir()), [])

    def test_por_fecha(self):
        path = self.put("a.pdf")
        stamp = time.mktime((2025, 3, 15, 12, 0, 0, 0, 0, -1))
        os.utime(path, (stamp, stamp))
        self.apply(self.plan(por_fecha=True)["plan_id"], por_fecha=True)
        self.assertEqual(self.names(), ["Documentos/2025-03/a.pdf"])
        self.undo()
        self.assertEqual(self.names(), ["a.pdf"])

    def test_deshacer_no_pisa_archivo_nuevo(self):
        self.put("a.pdf", "original")
        self.apply(self.plan()["plan_id"])
        self.put("a.pdf", "otro")
        self.assertFalse(self.undo()["ok"])
        self.assertEqual((self.root / "a.pdf").read_text(), "otro")
        (self.root / "a.pdf").unlink()
        self.assertTrue(self.undo()["ok"])
        self.assertEqual((self.root / "a.pdf").read_text(), "original")

    def test_archivo_desaparecido_no_bloquea(self):
        self.put("a.pdf")
        self.apply(self.plan()["plan_id"])
        (self.root / "Documentos/a.pdf").unlink()
        self.assertFalse(self.undo()["ok"])
        self.assertIn("No tengo ningún orden", self.undo()["texto"])

    def test_cancelacion(self):
        self.put("a.pdf")
        stop = threading.Event()
        stop.set()
        result = self.apply(self.plan()["plan_id"], cancelado=stop)
        self.assertEqual(result["movidos"], 0)
        self.assertEqual(self.names(), ["a.pdf"])


if __name__ == "__main__":
    unittest.main()
