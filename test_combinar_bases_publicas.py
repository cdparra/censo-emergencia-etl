import csv
import sqlite3
import tempfile
import unittest
from pathlib import Path

from combinar_bases_publicas import combinar_bases_publicas


class CombinarBasesPublicasTests(unittest.TestCase):
    def escribir_csv(self, directorio, nombre, columnas, filas):
        ruta = directorio / nombre
        with ruta.open("w", encoding="utf-8-sig", newline="") as archivo:
            escritor = csv.writer(archivo)
            escritor.writerow(columnas)
            escritor.writerows(filas)
        return ruta

    def crear_fuentes(self, directorio):
        fuentes = {
            "hogares_01.csv": (["hh_key", "albergue"], [["h1", "Peña"]]),
            "hogares_02.csv": (["hh_key", "albergue"], [["h2", "Centro"]]),
            "familias_01.csv": (["fam_key", "hh_key"], [["f1", "h1"]]),
            "familias_02.csv": (["fam_key", "hh_key"], [["f2", "h2"]]),
            "personas_01.csv": (["person_key", "fam_key", "nombre"], [["p1", "f1", "Muña"]]),
            "personas_02.csv": (["person_key", "fam_key", "nombre"], [["p2", "f2", "Ana"]]),
        }
        for nombre, (columnas, filas) in fuentes.items():
            self.escribir_csv(directorio, nombre, columnas, filas)

    def test_consolida_las_seis_fuentes_en_tablas_relacionadas(self):
        with tempfile.TemporaryDirectory() as temporal:
            directorio = Path(temporal) / "publica"
            directorio.mkdir()
            salida = Path(temporal) / "analisis.sqlite3"
            self.crear_fuentes(directorio)

            cantidades = combinar_bases_publicas(directorio, salida)

            self.assertEqual(cantidades, {"hogares": 2, "familias": 2, "personas": 2})
            conexion = sqlite3.connect(salida)
            try:
                tablas = {
                    fila[0]
                    for fila in conexion.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }
                self.assertEqual(tablas, {"hogares", "familias", "personas"})
                self.assertEqual(
                    conexion.execute(
                        "SELECT nombre FROM personas WHERE person_key = 'p1'"
                    ).fetchone(),
                    ("Muña",),
                )
            finally:
                conexion.close()

    def test_no_crea_base_si_los_encabezados_no_coinciden(self):
        with tempfile.TemporaryDirectory() as temporal:
            directorio = Path(temporal) / "publica"
            directorio.mkdir()
            self.crear_fuentes(directorio)
            self.escribir_csv(
                directorio,
                "hogares_02.csv",
                ["hh_key", "campo_distinto"],
                [["h2", "valor"]],
            )
            salida = Path(temporal) / "analisis.sqlite3"

            with self.assertRaisesRegex(ValueError, "no coinciden"):
                combinar_bases_publicas(directorio, salida)

            self.assertFalse(salida.exists())

    def test_no_reemplaza_una_base_existente_sin_confirmacion(self):
        with tempfile.TemporaryDirectory() as temporal:
            directorio = Path(temporal) / "publica"
            directorio.mkdir()
            self.crear_fuentes(directorio)
            salida = Path(temporal) / "analisis.sqlite3"
            salida.write_bytes(b"base existente")

            with self.assertRaises(FileExistsError):
                combinar_bases_publicas(directorio, salida)

            self.assertEqual(salida.read_bytes(), b"base existente")

    def test_no_permite_reemplazar_un_csv_de_entrada(self):
        with tempfile.TemporaryDirectory() as temporal:
            directorio = Path(temporal) / "publica"
            directorio.mkdir()
            self.crear_fuentes(directorio)
            entrada = directorio / "hogares_01.csv"
            contenido_original = entrada.read_bytes()

            with self.assertRaisesRegex(ValueError, "no puede reemplazar"):
                combinar_bases_publicas(directorio, entrada, sobrescribir=True)

            self.assertEqual(entrada.read_bytes(), contenido_original)


if __name__ == "__main__":
    unittest.main()
