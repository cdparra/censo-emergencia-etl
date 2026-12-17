import argparse
import csv
import os
import sqlite3
import sys
import tempfile
from pathlib import Path


TABLAS = ("hogares", "familias", "personas")
TAMANO_LOTE = 1000


def citar_identificador(identificador: str) -> str:
    return '"' + identificador.replace('"', '""') + '"'


def leer_encabezado(ruta: Path) -> list[str]:
    with ruta.open("r", encoding="utf-8-sig", newline="") as archivo:
        lector = csv.reader(archivo)
        try:
            encabezado = next(lector)
        except StopIteration as exc:
            raise ValueError(f"El archivo no contiene encabezado: {ruta.name}") from exc

    if not encabezado or any(not columna for columna in encabezado):
        raise ValueError(f"El encabezado contiene columnas vacías: {ruta.name}")
    if len(encabezado) != len(set(encabezado)):
        raise ValueError(f"El encabezado contiene columnas duplicadas: {ruta.name}")
    return encabezado


def importar_tabla(
    conexion: sqlite3.Connection,
    nombre_tabla: str,
    archivos: list[Path],
) -> int:
    encabezado = leer_encabezado(archivos[0])
    columnas = ", ".join(f"{citar_identificador(columna)} TEXT" for columna in encabezado)
    tabla_sql = citar_identificador(nombre_tabla)
    conexion.execute(f"CREATE TABLE {tabla_sql} ({columnas})")

    columnas_sql = ", ".join(citar_identificador(columna) for columna in encabezado)
    marcadores = ", ".join("?" for _ in encabezado)
    insercion = f"INSERT INTO {tabla_sql} ({columnas_sql}) VALUES ({marcadores})"
    cantidad = 0

    for ruta in archivos:
        if leer_encabezado(ruta) != encabezado:
            raise ValueError(
                f"Los encabezados de {ruta.name} no coinciden con {archivos[0].name}."
            )

        with ruta.open("r", encoding="utf-8-sig", newline="") as archivo:
            lector = csv.reader(archivo)
            next(lector)
            lote = []
            for fila in lector:
                if len(fila) != len(encabezado):
                    raise ValueError(
                        f"Fila {lector.line_num} de {ruta.name}: se esperaban "
                        f"{len(encabezado)} columnas y se encontraron {len(fila)}."
                    )
                lote.append(fila)
                if len(lote) == TAMANO_LOTE:
                    conexion.executemany(insercion, lote)
                    cantidad += len(lote)
                    lote.clear()

            if lote:
                conexion.executemany(insercion, lote)
                cantidad += len(lote)

    for clave in ("hh_key", "fam_key", "person_key"):
        if clave in encabezado:
            indice = citar_identificador(f"idx_{nombre_tabla}_{clave}")
            conexion.execute(
                f"CREATE INDEX {indice} ON {tabla_sql} ({citar_identificador(clave)})"
            )

    return cantidad


def combinar_bases_publicas(
    directorio_entrada: Path,
    archivo_salida: Path,
    sobrescribir: bool = False,
) -> dict[str, int]:
    directorio_entrada = Path(directorio_entrada)
    archivo_salida = Path(archivo_salida)
    if not directorio_entrada.is_dir():
        raise FileNotFoundError(f"No existe el directorio de entrada: {directorio_entrada}")

    archivos_por_tabla = {
        tabla: sorted(directorio_entrada.glob(f"{tabla}_*.csv"))
        for tabla in TABLAS
    }
    for tabla, archivos in archivos_por_tabla.items():
        if not archivos:
            raise FileNotFoundError(
                f"No se encontraron archivos {tabla}_*.csv en {directorio_entrada}."
            )

    archivos_fuente = {
        ruta.resolve()
        for archivos in archivos_por_tabla.values()
        for ruta in archivos
    }
    if archivo_salida.resolve() in archivos_fuente:
        raise ValueError("El archivo de salida no puede reemplazar uno de los CSV de entrada.")
    if archivo_salida.exists() and not sobrescribir:
        raise FileExistsError(
            f"El archivo de salida ya existe: {archivo_salida}. Use --overwrite para reemplazarlo."
        )

    archivo_salida.parent.mkdir(parents=True, exist_ok=True)
    descriptor, ruta_temporal = tempfile.mkstemp(
        prefix=f"{archivo_salida.name}.",
        suffix=".tmp",
        dir=archivo_salida.parent,
    )
    os.close(descriptor)
    ruta_temporal = Path(ruta_temporal)

    try:
        conexion = sqlite3.connect(ruta_temporal)
        try:
            with conexion:
                cantidades = {
                    tabla: importar_tabla(conexion, tabla, archivos)
                    for tabla, archivos in archivos_por_tabla.items()
                }
            resultado_integridad = conexion.execute("PRAGMA integrity_check").fetchone()[0]
            if resultado_integridad != "ok":
                raise sqlite3.DatabaseError(
                    f"La comprobación de integridad falló: {resultado_integridad}"
                )
        finally:
            conexion.close()

        if sobrescribir:
            os.replace(ruta_temporal, archivo_salida)
        else:
            os.rename(ruta_temporal, archivo_salida)
        return cantidades
    finally:
        if ruta_temporal.exists():
            ruta_temporal.unlink()


def construir_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Combina los CSV públicos _01/_02 en un archivo SQLite con tablas "
            "separadas para hogares, familias y personas."
        ),
        epilog=(
            "Ejemplos:\n"
            "  python combinar_bases_publicas.py\n"
            "  python combinar_bases_publicas.py --input-dir zona_publica "
            "--output zona_publica/analisis_publica.sqlite3 --overwrite"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--input-dir",
        type=Path,
        default=Path("zona_publica"),
        help="Directorio con hogares_*.csv, familias_*.csv y personas_*.csv.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Ruta del archivo SQLite de salida (predeterminado: <input-dir>/analisis_publica.sqlite3).",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Reemplaza el archivo SQLite de salida si ya existe.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = construir_parser()
    args = parser.parse_args(argv)
    archivo_salida = args.output or args.input_dir / "analisis_publica.sqlite3"

    try:
        cantidades = combinar_bases_publicas(
            args.input_dir,
            archivo_salida,
            args.overwrite,
        )
    except (OSError, sqlite3.Error, csv.Error, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(f"Base SQLite creada: {archivo_salida}")
    for tabla, cantidad in cantidades.items():
        print(f"{tabla}: {cantidad} registros")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
