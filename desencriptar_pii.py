import argparse
import codecs
import sys
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from proteccion_datos import cargar_configuracion, obtener_fernet


def desencriptar_archivos(
    directorio_entrada: Path,
    directorio_salida: Path,
    fernet: Fernet,
    nombres_archivo: list[str] | None = None,
    sobrescribir: bool = False,
) -> list[Path]:
    """Desencripta archivos CSV Fernet .csv.enc a un directorio restringido."""
    directorio_entrada = Path(directorio_entrada)
    directorio_salida = Path(directorio_salida)
    if not directorio_entrada.is_dir():
        raise FileNotFoundError(f"No existe el directorio de entrada: {directorio_entrada}")

    if nombres_archivo is None:
        entradas = sorted(directorio_entrada.glob("*.csv.enc"))
    else:
        entradas = []
        for nombre in nombres_archivo:
            if Path(nombre).name != nombre or not nombre.endswith(".csv.enc"):
                raise ValueError(f"Nombre de archivo no válido: {nombre}")
            entradas.append(directorio_entrada / nombre)

    if not entradas:
        raise FileNotFoundError(f"No hay archivos .csv.enc en {directorio_entrada}")

    for entrada in entradas:
        if not entrada.is_file():
            raise FileNotFoundError(f"No existe el archivo cifrado: {entrada}")
        salida = directorio_salida / entrada.name[:-4]
        if salida.exists() and not sobrescribir:
            raise FileExistsError(
                f"El archivo de salida ya existe: {salida}. Use --overwrite para reemplazarlo."
            )

    directorio_salida.mkdir(parents=True, exist_ok=True)
    salidas = []
    for entrada in entradas:
        salida = directorio_salida / entrada.name[:-4]
        try:
            contenido = fernet.decrypt(entrada.read_bytes())
        except InvalidToken as exc:
            raise ValueError(
                f"No se pudo desencriptar {entrada.name}; verifique la clave y la sal "
                "configuradas."
            ) from exc
        if not contenido.startswith(codecs.BOM_UTF8):
            contenido = codecs.BOM_UTF8 + contenido

        modo = "wb" if sobrescribir else "xb"
        with salida.open(modo) as archivo_salida:
            archivo_salida.write(contenido)
        salidas.append(salida)

    return salidas


def construir_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Desencripta los CSV PII generados por censo-emergencia-etl.py.",
        add_help=False,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Ejemplos:\n"
            "  python desencriptar_pii.py\n"
            "  python desencriptar_pii.py --input-dir zona_restringida "
            "--output-dir zona_restringida_clara\n"
            "  python desencriptar_pii.py --files personas_pii.csv.enc\n\n"
            "Los CSV resultantes contienen datos personales sin cifrar."
        ),
    )
    parser.add_argument(
        "-h",
        "--help",
        "--ayuda",
        action="help",
        help="Muestra esta ayuda y termina.",
    )
    parser.add_argument(
        "--settings",
        type=Path,
        default=Path("settings.json"),
        help="Ruta del archivo de configuración (predeterminado: settings.json).",
    )
    parser.add_argument(
        "--input-dir",
        type=Path,
        help="Directorio con archivos .csv.enc; por defecto usa dir_zona1_pii.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        help="Directorio de salida; por defecto agrega _desencriptada al de entrada.",
    )
    parser.add_argument(
        "--files",
        nargs="+",
        metavar="ARCHIVO",
        help="Archivos .csv.enc concretos; por defecto procesa todos los del directorio.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Reemplaza archivos CSV de salida existentes.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = construir_parser()
    args = parser.parse_args(argv)
    try:
        configuracion = cargar_configuracion(args.settings)
        clave = configuracion["encryption_key"]
        sal = configuracion["secret_salt"]
        if not isinstance(clave, str) or not isinstance(sal, str):
            raise ValueError("'encryption_key' y 'secret_salt' deben ser texto.")

        directorio_entrada = args.input_dir or Path(
            configuracion.get("dir_zona1_pii", "zona1_pii_restringida")
        )
        directorio_salida = args.output_dir or directorio_entrada.with_name(
            directorio_entrada.name + "_desencriptada"
        )
        fernet = obtener_fernet(clave, sal)
        salidas = desencriptar_archivos(
            directorio_entrada,
            directorio_salida,
            fernet,
            args.files,
            args.overwrite,
        )
    except (FileExistsError, FileNotFoundError, KeyError, OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(f"{len(salidas)} archivo(s) desencriptado(s) en {directorio_salida}")
    print("Aviso: los CSV resultantes contienen datos personales sin cifrar.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
