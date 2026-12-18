import argparse
import csv
import os
import re
import sqlite3
import sys
import tempfile
from pathlib import Path


TABLAS = ("hogares", "familias", "personas")
TAMANO_LOTE = 1000


def citar_identificador(identificador: str) -> str:
    return '"' + identificador.replace('"', '""') + '"'


def archivos_por_partes(directorio: Path, tabla: str) -> list[Path]:
    archivos = list(directorio.glob(f"{tabla}_*.csv"))
    por_indice = {}
    for archivo in archivos:
        coincidencia = re.fullmatch(rf"{re.escape(tabla)}_(\d+)\.csv", archivo.name)
        if not coincidencia:
            raise ValueError(
                f"Nombre de archivo por partes no válido: {archivo.name}. "
                f"Se esperaba {tabla}_NN.csv."
            )
        indice = int(coincidencia.group(1))
        if indice in por_indice:
            raise ValueError(
                f"Hay más de un archivo para el índice {indice:02d} de {tabla}."
            )
        por_indice[indice] = archivo
    return [por_indice[indice] for indice in sorted(por_indice)]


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


def exportar_excel(
    archivo_salida: Path,
    archivos_por_tabla: dict[str, list[Path]],
    sobrescribir: bool,
) -> dict[str, int]:
    try:
        from openpyxl import Workbook
        from openpyxl.cell import WriteOnlyCell
    except ImportError as exc:
        raise ImportError(
            "La salida Excel requiere openpyxl. Instale las dependencias con "
            "'python -m pip install -r requirements.txt'."
        ) from exc

    descriptor, ruta_temporal = tempfile.mkstemp(
        prefix=f"{archivo_salida.stem}.",
        suffix=".xlsx",
        dir=archivo_salida.parent,
    )
    os.close(descriptor)
    ruta_temporal = Path(ruta_temporal)

    try:
        libro = Workbook(write_only=True)
        cantidades = {}
        for nombre_tabla, archivos in archivos_por_tabla.items():
            encabezado = leer_encabezado(archivos[0])
            if len(encabezado) > 16_384:
                raise ValueError(f"{archivos[0].name} excede el máximo de columnas de Excel.")

            hoja = libro.create_sheet(title=nombre_tabla)
            hoja.append(celdas_como_texto(hoja, encabezado, WriteOnlyCell))
            cantidad = 0

            for ruta in archivos:
                if leer_encabezado(ruta) != encabezado:
                    raise ValueError(
                        f"Los encabezados de {ruta.name} no coinciden con {archivos[0].name}."
                    )

                with ruta.open("r", encoding="utf-8-sig", newline="") as archivo:
                    lector = csv.reader(archivo)
                    next(lector)
                    for fila in lector:
                        if len(fila) != len(encabezado):
                            raise ValueError(
                                f"Fila {lector.line_num} de {ruta.name}: se esperaban "
                                f"{len(encabezado)} columnas y se encontraron {len(fila)}."
                            )
                        if cantidad >= 1_048_575:
                            raise ValueError(
                                f"La tabla {nombre_tabla} supera el máximo de filas de Excel."
                            )
                        if any(len(valor) > 32_767 for valor in fila):
                            raise ValueError(
                                f"Fila {lector.line_num} de {ruta.name} contiene una celda "
                                "que supera el máximo de caracteres de Excel."
                            )
                        hoja.append(celdas_como_texto(hoja, fila, WriteOnlyCell))
                        cantidad += 1

            cantidades[nombre_tabla] = cantidad

        libro.save(ruta_temporal)
        if sobrescribir:
            os.replace(ruta_temporal, archivo_salida)
        else:
            os.rename(ruta_temporal, archivo_salida)
        return cantidades
    finally:
        if ruta_temporal.exists():
            ruta_temporal.unlink()


def celdas_como_texto(hoja, valores: list[str], crear_celda) -> list:
    celdas = []
    for valor in valores:
        celda = crear_celda(hoja, value=valor)
        celda.data_type = "s"
        celdas.append(celda)
    return celdas


def combinar_bases_publicas(
    directorio_entrada: Path,
    archivo_salida: Path,
    sobrescribir: bool = False,
    formato: str = "sqlite",
) -> dict[str, int]:
    directorio_entrada = Path(directorio_entrada)
    archivo_salida = Path(archivo_salida)
    if not directorio_entrada.is_dir():
        raise FileNotFoundError(f"No existe el directorio de entrada: {directorio_entrada}")
    if formato not in {"sqlite", "excel"}:
        raise ValueError("El formato debe ser 'sqlite' o 'excel'.")

    archivos_consolidados = {
        tabla: directorio_entrada / f"{tabla}.csv"
        for tabla in TABLAS
        if (directorio_entrada / f"{tabla}.csv").is_file()
    }
    if archivos_consolidados and len(archivos_consolidados) != len(TABLAS):
        faltantes = sorted(set(TABLAS) - set(archivos_consolidados))
        raise ValueError(
            "Se encontraron CSV consolidados, pero falta completar el conjunto: "
            f"{', '.join(f'{tabla}.csv' for tabla in faltantes)}. "
            "No se mezclan CSV consolidados con archivos por partes."
        )
    archivos_por_tabla = (
        {tabla: [archivos_consolidados[tabla]] for tabla in TABLAS}
        if archivos_consolidados
        else {
            tabla: archivos_por_partes(directorio_entrada, tabla)
            for tabla in TABLAS
        }
    )
    for tabla, archivos in archivos_por_tabla.items():
        if not archivos:
            raise FileNotFoundError(
                f"No se encontraron {tabla}.csv ni archivos {tabla}_*.csv en {directorio_entrada}."
            )
    if not archivos_consolidados:
        indices_por_tabla = {
            tabla: [ruta.stem.rsplit("_", 1)[1] for ruta in archivos]
            for tabla, archivos in archivos_por_tabla.items()
        }
        referencia = indices_por_tabla[TABLAS[0]]
        if any(indices != referencia for indices in indices_por_tabla.values()):
            raise ValueError(
                "Los CSV por partes deben incluir los mismos sufijos para hogares, "
                "familias y personas."
            )

    archivos_fuente = {
        ruta.resolve()
        for archivos in archivos_por_tabla.values()
        for ruta in archivos
    }
    if archivo_salida.resolve() in archivos_fuente:
        raise ValueError("El archivo de salida no puede reemplazar uno de los CSV de entrada.")
    extensiones_validas = {".xlsx"} if formato == "excel" else {".db", ".sqlite", ".sqlite3"}
    if archivo_salida.suffix.lower() not in extensiones_validas:
        raise ValueError(
            f"La extensión de salida no corresponde al formato '{formato}'."
        )
    if archivo_salida.exists() and not sobrescribir:
        raise FileExistsError(
            f"El archivo de salida ya existe: {archivo_salida}. Use --overwrite para reemplazarlo."
        )

    archivo_salida.parent.mkdir(parents=True, exist_ok=True)
    if formato == "excel":
        return exportar_excel(archivo_salida, archivos_por_tabla, sobrescribir)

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
            "Combina los CSV públicos consolidados o por partes en una base SQLite o un libro Excel "
            "con hojas separadas para hogares, familias y personas."
        ),
        epilog=(
            "Ejemplos:\n"
            "  python combinar_bases_publicas.py\n"
            "  python combinar_bases_publicas.py --format sqlite\n"
            "  python combinar_bases_publicas.py --format excel "
            "--output zona_publica/analisis_publica.xlsx"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--input-dir",
        type=Path,
        default=Path("zona_publica"),
        help=(
            "Directorio con hogares.csv/familias.csv/personas.csv o sus archivos por partes "
            "(tabla_*.csv)."
        ),
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Ruta de salida; la extensión debe corresponder al formato elegido.",
    )
    parser.add_argument(
        "--format",
        "--formato",
        choices=("sqlite", "excel"),
        default="sqlite",
        help="Formato del archivo resultante (predeterminado: sqlite).",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Reemplaza el archivo de salida si ya existe.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = construir_parser()
    args = parser.parse_args(argv)
    extension = ".xlsx" if args.format == "excel" else ".sqlite3"
    archivo_salida = args.output or args.input_dir / f"analisis_publica{extension}"

    try:
        cantidades = combinar_bases_publicas(
            args.input_dir,
            archivo_salida,
            args.overwrite,
            args.format,
        )
    except (ImportError, OSError, sqlite3.Error, csv.Error, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(f"Archivo {args.format} creado: {archivo_salida}")
    for tabla, cantidad in cantidades.items():
        print(f"{tabla}: {cantidad} registros")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
