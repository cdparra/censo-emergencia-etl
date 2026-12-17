import tempfile
import unittest
from pathlib import Path

from desencriptar_pii import desencriptar_archivos
from proteccion_datos import cargar_configuracion, obtener_fernet


class DesencriptarPiiTests(unittest.TestCase):
    def test_descifra_archivos_cifrados_en_el_directorio(self):
        with tempfile.TemporaryDirectory() as temporal:
            raiz = Path(temporal)
            entrada = raiz / "cifrados"
            salida = raiz / "descifrados"
            entrada.mkdir()
            contenido_csv = "id,nombre\n1,Muña\n".encode("utf-8")
            fernet = obtener_fernet("clave de prueba", "sal de prueba")
            (entrada / "personas_pii.csv.enc").write_bytes(fernet.encrypt(contenido_csv))

            generados = desencriptar_archivos(entrada, salida, fernet)

            self.assertEqual(generados, [salida / "personas_pii.csv"])
            self.assertEqual(generados[0].read_bytes(), b"\xef\xbb\xbf" + contenido_csv)

    def test_no_duplica_el_bom_utf8(self):
        with tempfile.TemporaryDirectory() as temporal:
            raiz = Path(temporal)
            entrada = raiz / "cifrados"
            salida = raiz / "descifrados"
            entrada.mkdir()
            contenido_csv = b"\xef\xbb\xbfid,nombre\n1,Mu\xc3\xb1a\n"
            fernet = obtener_fernet("clave", "sal")
            (entrada / "personas_pii.csv.enc").write_bytes(fernet.encrypt(contenido_csv))

            generados = desencriptar_archivos(entrada, salida, fernet)

            self.assertEqual(generados[0].read_bytes(), contenido_csv)

    def test_rechaza_clave_incorrecta_sin_crear_csv_de_salida(self):
        with tempfile.TemporaryDirectory() as temporal:
            raiz = Path(temporal)
            entrada = raiz / "cifrados"
            salida = raiz / "descifrados"
            entrada.mkdir()
            cifrador = obtener_fernet("clave correcta", "sal")
            (entrada / "hogares_pii.csv.enc").write_bytes(cifrador.encrypt(b"id\n1\n"))
            clave_incorrecta = obtener_fernet("clave incorrecta", "sal")

            with self.assertRaisesRegex(ValueError, "verifique la clave y la sal"):
                desencriptar_archivos(entrada, salida, clave_incorrecta)

            self.assertFalse((salida / "hogares_pii.csv").exists())

    def test_no_reemplaza_salida_sin_confirmacion(self):
        with tempfile.TemporaryDirectory() as temporal:
            raiz = Path(temporal)
            entrada = raiz / "cifrados"
            salida = raiz / "descifrados"
            entrada.mkdir()
            fernet = obtener_fernet("clave", "sal")
            (entrada / "familias_pii.csv.enc").write_bytes(fernet.encrypt(b"id\n1\n"))
            salida.mkdir()
            destino = salida / "familias_pii.csv"
            destino.write_bytes(b"contenido existente")

            with self.assertRaises(FileExistsError):
                desencriptar_archivos(entrada, salida, fernet)

            self.assertEqual(destino.read_bytes(), b"contenido existente")

    def test_configuracion_acepta_comentarios_de_linea(self):
        with tempfile.TemporaryDirectory() as temporal:
            ruta = Path(temporal) / "settings.json"
            ruta.write_text(
                '{\n  // UID alternativo\n  "encryption_key": "test"\n}\n',
                encoding="utf-8",
            )

            self.assertEqual(cargar_configuracion(ruta), {"encryption_key": "test"})


if __name__ == "__main__":
    unittest.main()
