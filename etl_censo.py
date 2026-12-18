import argparse
import hashlib
import hmac
import re
import sys
from pathlib import Path
from typing import Any

import pandas as pd
import requests
from cryptography.fernet import Fernet

from claves_publicas import LlavesPublicas
from proteccion_datos import cargar_configuracion, obtener_fernet


TABLES = ("hh_pii", "hh_anon", "fam_pii", "fam_anon", "per_pii", "per_anon")
TABLE_KEYS = {
    "hh_pii": {"hh_key": "$hh_key"},
    "hh_anon": {"hh_key": "$hh_key_public"},
    "fam_pii": {"fam_key": "$fam_key", "hh_key": "$hh_key"},
    "fam_anon": {"fam_key": "$fam_key_public", "hh_key": "$hh_key_public"},
    "per_pii": {
        "person_key": "$person_key",
        "fam_key": "$fam_key",
        "hh_key": "$hh_key",
    },
    "per_anon": {
        "person_key": "$person_key_public",
        "fam_key": "$fam_key_public",
        "hh_key": "$hh_key_public",
    },
}
CONTEXT_KEYS = {
    "hh_key",
    "hh_key_public",
    "fam_key",
    "fam_key_public",
    "person_key",
    "person_key_public",
    "family_count",
    "person_count",
    "family_index",
    "person_index",
}
RECORD_KEYS = {"household", "family", "person"}


def construir_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Descarga y anonimiza datos de formularios Kobo.")
    parser.add_argument(
        "--settings",
        type=Path,
        default=Path("settings.json"),
        help="Ruta del archivo de credenciales y opciones (predeterminado: settings.json).",
    )
    parser.add_argument(
        "--data-config",
        type=Path,
        default=Path("datos_a_descargar.json"),
        help="Ruta del esquema de campos (predeterminado: datos_a_descargar.json).",
    )
    parser.add_argument(
        "--desvincular-publicos",
        action="store_true",
        help=(
            "Usa claves aleatorias en las tablas públicas y escribe un conjunto "
            "consolidado en la subcarpeta desvinculados."
        ),
    )
    return parser


def normalizar_asset_uuids(valor: Any) -> list[str]:
    if isinstance(valor, str):
        assets = [valor]
    elif isinstance(valor, list):
        assets = valor
    else:
        raise ValueError("'asset_uuid' debe ser un UUID o una lista de UUID.")

    if not assets or any(not isinstance(asset, str) or not asset.strip() for asset in assets):
        raise ValueError("'asset_uuid' debe contener al menos un UUID no vacío.")
    assets = [asset.strip() for asset in assets]
    if len(assets) != len(set(assets)):
        raise ValueError("'asset_uuid' no puede contener UUID duplicados.")
    return assets


def combinar_configuracion(base: dict, override: dict) -> dict:
    resultado = dict(base)
    for clave, valor in override.items():
        if isinstance(valor, dict) and isinstance(resultado.get(clave), dict):
            resultado[clave] = combinar_configuracion(resultado[clave], valor)
        else:
            resultado[clave] = valor
    return resultado


def validar_esquema(esquema: Any, posicion: int) -> dict:
    if not isinstance(esquema, dict):
        raise ValueError(f"El esquema del formulario {posicion:02d} debe ser un objeto JSON.")
    for nombre in ("families_field", "people_field", "age_field"):
        if not isinstance(esquema.get(nombre), str) or not esquema[nombre].strip():
            raise ValueError(
                f"El esquema del formulario {posicion:02d} requiere un campo "
                f"'{nombre}' no vacío."
            )

    tablas = esquema.get("tables")
    if not isinstance(tablas, dict):
        raise ValueError(f"El esquema del formulario {posicion:02d} requiere el objeto 'tables'.")
    faltantes = [tabla for tabla in TABLES if tabla not in tablas]
    if faltantes:
        raise ValueError(
            f"Faltan definiciones de tablas en el formulario {posicion:02d}: "
            f"{', '.join(faltantes)}."
        )

    for tabla in TABLES:
        campos = tablas[tabla]
        if not isinstance(campos, dict):
            raise ValueError(f"La definición '{tabla}' del formulario {posicion:02d} debe ser objeto.")
        for campo, especificacion in campos.items():
            if not isinstance(campo, str) or not campo:
                raise ValueError(f"Hay un nombre de columna no válido en '{tabla}'.")
            if isinstance(especificacion, str):
                if especificacion.startswith("$") and especificacion[1:] not in CONTEXT_KEYS:
                    raise ValueError(
                        f"Referencia de contexto desconocida en '{tabla}.{campo}': "
                        f"{especificacion}."
                    )
                continue
            if not isinstance(especificacion, dict):
                raise ValueError(
                    f"La especificación de '{tabla}.{campo}' debe ser texto u objeto."
                )
            permitidas = {
                "field",
                "record",
                "fallback_field",
                "fallback_context",
                "transform",
                "when",
            }
            desconocidas = set(especificacion) - permitidas
            if desconocidas:
                raise ValueError(
                    f"Propiedades no reconocidas en '{tabla}.{campo}': "
                    f"{', '.join(sorted(desconocidas))}."
                )
            if not isinstance(especificacion.get("field"), str):
                raise ValueError(f"'{tabla}.{campo}' debe definir un campo de origen.")
            if especificacion.get("record") not in (None, *RECORD_KEYS):
                raise ValueError(f"'record' no es válido en '{tabla}.{campo}'.")
            if "fallback_field" in especificacion and not isinstance(
                especificacion["fallback_field"], str
            ):
                raise ValueError(f"'fallback_field' no es válido en '{tabla}.{campo}'.")
            if especificacion.get("fallback_context") not in (None, *CONTEXT_KEYS):
                raise ValueError(f"'fallback_context' no es válido en '{tabla}.{campo}'.")
            if especificacion.get("transform") not in (None, "date"):
                raise ValueError(f"Transformación no reconocida en '{tabla}.{campo}'.")
            condicion = especificacion.get("when")
            if condicion is not None and (
                not isinstance(condicion, dict)
                or set(condicion) != {"field", "equals"}
                or not isinstance(condicion["field"], str)
            ):
                raise ValueError(f"La condición 'when' no es válida en '{tabla}.{campo}'.")

        for columna, referencia in TABLE_KEYS[tabla].items():
            if campos.get(columna) != referencia:
                raise ValueError(
                    f"'{tabla}.{columna}' debe conservar la referencia estructural "
                    f"'{referencia}'."
                )
        if tabla == "per_anon" and {"edad", "rango_edad"} & set(campos):
            raise ValueError(
                "No defina 'edad' ni 'rango_edad' en 'per_anon'; "
                "se generan según 'modo_edad_personas'."
            )
    return esquema


def cargar_esquemas(ruta: Path, cantidad_assets: int) -> list[dict]:
    configuracion = cargar_configuracion(ruta)
    base = configuracion.get("schema")
    if not isinstance(base, dict):
        raise ValueError("El archivo de datos requiere el objeto 'schema'.")
    overrides = configuracion.get("asset_overrides", [])
    if not isinstance(overrides, list):
        raise ValueError("'asset_overrides' debe ser una lista.")
    if len(overrides) > cantidad_assets:
        extras = overrides[cantidad_assets:]
        if any(extras):
            raise ValueError(
                f"'asset_overrides' tiene {len(overrides)} elementos, pero settings contiene "
                f"{cantidad_assets} UUID. Quite los overrides que no correspondan a un UUID."
            )
        overrides = overrides[:cantidad_assets]
    if len(overrides) < cantidad_assets:
        overrides.extend({} for _ in range(cantidad_assets - len(overrides)))

    esquemas = []
    for posicion, override in enumerate(overrides, start=1):
        if not isinstance(override, dict):
            raise ValueError(f"El override del formulario {posicion:02d} debe ser un objeto.")
        esquemas.append(validar_esquema(combinar_configuracion(base, override), posicion))

    columnas_base = {
        tabla: set(esquemas[0]["tables"][tabla])
        for tabla in TABLES
    }
    for posicion, esquema in enumerate(esquemas[1:], start=2):
        for tabla in TABLES:
            if set(esquema["tables"][tabla]) != columnas_base[tabla]:
                raise ValueError(
                    f"El formulario {posicion:02d} define columnas de salida distintas en "
                    f"'{tabla}'. Mapee los nombres de origen a las mismas columnas de salida."
                )
    for esquema in esquemas:
        columna_edad = esquema.get("age_column_after")
        if columna_edad is not None and not isinstance(columna_edad, str):
            raise ValueError("'age_column_after' debe ser texto.")
    return esquemas


def guardar_csv_encriptado(df: pd.DataFrame, ruta_salida: Path, fernet: Fernet) -> None:
    csv_bytes = df.to_csv(index=False).encode("utf-8-sig")
    ruta_salida.write_bytes(fernet.encrypt(csv_bytes))


def crear_llave(valor_crudo: str, secret_salt: str, namespace: str = "") -> str:
    """Genera un identificador HMAC; el namespace separa formularios distintos."""
    valor = f"{namespace}_{valor_crudo}" if namespace else valor_crudo
    return hmac.new(
        secret_salt.encode("utf-8"),
        str(valor).encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()[:16]


def get_val(diccionario: Any, nombre_campo: str, default: Any = None) -> Any:
    if not isinstance(diccionario, dict):
        return default
    if nombre_campo in diccionario:
        return diccionario[nombre_campo]
    sufijo = f"/{nombre_campo}"
    for clave, valor in diccionario.items():
        if isinstance(clave, str) and clave.endswith(sufijo):
            return valor
    return default


def evaluar_campo(
    registro: dict,
    especificacion: str | dict,
    contexto: dict[str, Any],
    registros: dict[str, dict] | None = None,
) -> Any:
    if isinstance(especificacion, str):
        if especificacion.startswith("$"):
            return contexto[especificacion[1:]]
        return get_val(registro, especificacion)

    registro_origen = registro
    nombre_registro = especificacion.get("record")
    if nombre_registro:
        if registros is None or nombre_registro not in registros:
            raise ValueError(f"No está disponible el registro de origen '{nombre_registro}'.")
        registro_origen = registros[nombre_registro]

    condicion = especificacion.get("when")
    if condicion and get_val(registro_origen, condicion["field"]) != condicion["equals"]:
        return None

    valor = get_val(registro_origen, especificacion["field"])
    if not valor:
        if especificacion.get("fallback_field"):
            valor = get_val(registro_origen, especificacion["fallback_field"])
        elif especificacion.get("fallback_context"):
            valor = contexto[especificacion["fallback_context"]]

    if especificacion.get("transform") == "date":
        return str(valor or "")[:10]
    return valor


def construir_registro(
    registro: dict,
    campos: dict[str, str | dict],
    contexto: dict[str, Any],
    registros: dict[str, dict] | None = None,
) -> dict[str, Any]:
    return {
        salida: evaluar_campo(registro, especificacion, contexto, registros)
        for salida, especificacion in campos.items()
    }


def dataframe_de_salida(
    registros: list[dict],
    tabla: str,
    esquema: dict,
    modo_edad: str,
) -> pd.DataFrame:
    columnas = list(esquema["tables"][tabla])
    if tabla == "per_anon":
        columna_edad = "edad" if modo_edad == "exacta" else "rango_edad"
        insertar_despues = esquema.get("age_column_after")
        if insertar_despues in columnas:
            columnas.insert(columnas.index(insertar_despues) + 1, columna_edad)
        else:
            columnas.append(columna_edad)
    return pd.DataFrame(registros, columns=columnas)


def agregar_datos_edad(
    registro: dict,
    edad: Any,
    modo: str,
    insertar_despues_de: str | None,
) -> dict:
    campos_edad = datos_edad_persona(edad, modo)
    resultado = {}
    for campo, valor in registro.items():
        resultado[campo] = valor
        if campo == insertar_despues_de:
            resultado.update(campos_edad)
    if not insertar_despues_de or insertar_despues_de not in registro:
        resultado.update(campos_edad)
    return resultado


def rango_humanitario(edad_val: Any) -> str:
    try:
        edad = int(float(edad_val))
    except (TypeError, ValueError):
        return "Sin dato"
    if edad < 5:
        return "0-4"
    if edad < 12:
        return "5-11"
    if edad < 18:
        return "12-17"
    if edad < 60:
        return "18-59"
    return "60+"


def datos_edad_persona(edad_val: Any, modo: str) -> dict[str, Any]:
    if modo == "exacta":
        return {"edad": edad_val}
    if modo == "rangos":
        return {"rango_edad": rango_humanitario(edad_val)}
    raise ValueError("'modo_edad_personas' debe ser 'exacta' o 'rangos'.")


def descargar_todos_los_envios(server: str, asset_uid: str, token: str) -> list[dict]:
    headers = {"Authorization": f"Token {token}"}
    url = f"{server}/api/v2/assets/{asset_uid}/data.json?limit=1000"
    resultados = []
    while url:
        respuesta = requests.get(url, headers=headers, timeout=60)
        respuesta.raise_for_status()
        datos = respuesta.json()
        resultados.extend(datos.get("results", []))
        url = datos.get("next")
    return resultados


def transformar_envios(
    submissions: list[dict],
    esquema: dict,
    secret_salt: str,
    modo_edad: str,
    llaves_publicas: LlavesPublicas,
    namespace: str = "",
) -> dict[str, list[dict]]:
    salidas = {tabla: [] for tabla in TABLES}
    tablas = esquema["tables"]

    for submission in submissions:
        if not isinstance(submission, dict):
            raise ValueError("Kobo devolvió un envío que no es un objeto.")
        raw_hh_id = get_val(submission, "_uuid") or get_val(submission, "_id")
        hh_key = crear_llave(f"HH_{raw_hh_id}", secret_salt, namespace)
        hh_key_publica = llaves_publicas.hogar(hh_key)
        familias = get_val(submission, esquema["families_field"], []) or []
        if not isinstance(familias, list):
            raise ValueError(
                f"El campo '{esquema['families_field']}' debe ser una lista de familias."
            )

        contexto_hogar = {
            "hh_key": hh_key,
            "hh_key_public": hh_key_publica,
            "family_count": len(familias),
        }
        salidas["hh_pii"].append(
            construir_registro(
                submission,
                tablas["hh_pii"],
                contexto_hogar,
                {"household": submission},
            )
        )
        salidas["hh_anon"].append(
            construir_registro(
                submission,
                tablas["hh_anon"],
                contexto_hogar,
                {"household": submission},
            )
        )

        for indice_familia, familia in enumerate(familias):
            if not isinstance(familia, dict):
                raise ValueError("Kobo devolvió un registro de familia que no es un objeto.")
            fam_key = crear_llave(
                f"FAM_{raw_hh_id}_{indice_familia}",
                secret_salt,
                namespace,
            )
            fam_key_publica = llaves_publicas.familia(fam_key)
            integrantes = get_val(familia, esquema["people_field"], []) or []
            if not isinstance(integrantes, list):
                raise ValueError(
                    f"El campo '{esquema['people_field']}' debe ser una lista de personas."
                )

            contexto_familia = {
                **contexto_hogar,
                "fam_key": fam_key,
                "fam_key_public": fam_key_publica,
                "family_index": indice_familia + 1,
                "person_count": len(integrantes),
            }
            salidas["fam_pii"].append(
                construir_registro(
                    familia,
                    tablas["fam_pii"],
                    contexto_familia,
                    {"household": submission, "family": familia},
                )
            )
            salidas["fam_anon"].append(
                construir_registro(
                    familia,
                    tablas["fam_anon"],
                    contexto_familia,
                    {"household": submission, "family": familia},
                )
            )

            for indice_persona, persona in enumerate(integrantes):
                if not isinstance(persona, dict):
                    raise ValueError("Kobo devolvió un registro de persona que no es un objeto.")
                person_key = crear_llave(
                    f"PER_{raw_hh_id}_{indice_familia}_{indice_persona}",
                    secret_salt,
                    namespace,
                )
                contexto_persona = {
                    **contexto_familia,
                    "person_key": person_key,
                    "person_key_public": llaves_publicas.persona(person_key),
                    "person_index": indice_persona + 1,
                }
                salidas["per_pii"].append(
                    construir_registro(
                        persona,
                        tablas["per_pii"],
                        contexto_persona,
                        {
                            "household": submission,
                            "family": familia,
                            "person": persona,
                        },
                    )
                )
                registro_persona = construir_registro(
                    persona,
                    tablas["per_anon"],
                    contexto_persona,
                )
                salidas["per_anon"].append(
                    agregar_datos_edad(
                        registro_persona,
                        get_val(persona, esquema["age_field"]),
                        modo_edad,
                        esquema.get("age_column_after"),
                    )
                )
    return salidas


def nombre_base(valor: Any, campo: str) -> str:
    if not isinstance(valor, str) or not valor.strip():
        raise ValueError(f"'{campo}' debe ser un nombre de archivo sin extensión.")
    valor = valor.strip()
    if Path(valor).name != valor or Path(valor).suffix:
        raise ValueError(f"'{campo}' debe ser un nombre base, sin directorios ni extensión.")
    return re.sub(r"_\d+$", "", valor)


def main(argv: list[str] | None = None) -> int:
    args = construir_parser().parse_args(argv)
    try:
        configuracion = cargar_configuracion(args.settings)
        assets = normalizar_asset_uuids(
            configuracion.get("asset_uuid", configuracion.get("asset_uid"))
        )
        esquemas = cargar_esquemas(args.data_config, len(assets))
        salt = configuracion["secret_salt"]
        clave_cifrado = configuracion["encryption_key"]
        if not isinstance(salt, str) or not isinstance(clave_cifrado, str):
            raise ValueError("'secret_salt' y 'encryption_key' deben ser texto.")

        modo_edad = configuracion.get("modo_edad_personas", "rangos")
        if modo_edad not in {"exacta", "rangos"}:
            raise ValueError("'modo_edad_personas' debe ser 'exacta' o 'rangos'.")

        dir_pii = Path(configuracion.get("dir_zona1_pii", "zona1_pii_restringida"))
        dir_publica = Path(configuracion.get("dir_zona2_anon", "zona2_dashboard_anon"))
        dir_publica_salida = (
            dir_publica / "desvinculados"
            if args.desvincular_publicos
            else dir_publica
        )
        nombres_base = {
            tabla: nombre_base(configuracion.get(campo, predeterminado), campo)
            for tabla, campo, predeterminado in (
                ("hogares", "households_filename", "hogares"),
                ("familias", "families_filename", "familias"),
                ("personas", "people_filename", "personas"),
            )
        }
        token = configuracion["api_token"]
        servidor = configuracion["kobo_server"].rstrip("/")
        if not isinstance(token, str) or not isinstance(servidor, str):
            raise ValueError("'api_token' y 'kobo_server' deben ser texto.")

        dir_pii.mkdir(parents=True, exist_ok=True)
        dir_publica_salida.mkdir(parents=True, exist_ok=True)
        fernet = obtener_fernet(clave_cifrado, salt)
        llaves_publicas = LlavesPublicas(desvincular=args.desvincular_publicos)
        publicos_consolidados = {tabla: [] for tabla in ("hh_anon", "fam_anon", "per_anon")}
        totales = {"hh_anon": 0, "fam_anon": 0, "per_anon": 0}

        for indice, (asset_uid, esquema) in enumerate(zip(assets, esquemas), start=1):
            envios = descargar_todos_los_envios(servidor, asset_uid, token)
            namespace = asset_uid if len(assets) > 1 else ""
            salidas = transformar_envios(
                envios,
                esquema,
                salt,
                modo_edad,
                llaves_publicas,
                namespace,
            )
            totales["hh_anon"] += len(salidas["hh_anon"])
            totales["fam_anon"] += len(salidas["fam_anon"])
            totales["per_anon"] += len(salidas["per_anon"])

            for tipo, tabla in (
                ("hh_pii", "hogares"),
                ("fam_pii", "familias"),
                ("per_pii", "personas"),
            ):
                archivo = dir_pii / f"{nombres_base[tabla]}_{indice:02d}_pii.csv.enc"
                guardar_csv_encriptado(
                    dataframe_de_salida(salidas[tipo], tipo, esquema, modo_edad),
                    archivo,
                    fernet,
                )

            if args.desvincular_publicos:
                for tipo in publicos_consolidados:
                    publicos_consolidados[tipo].extend(salidas[tipo])
            else:
                for tipo, tabla in (
                    ("hh_anon", "hogares"),
                    ("fam_anon", "familias"),
                    ("per_anon", "personas"),
                ):
                    archivo = dir_publica_salida / f"{nombres_base[tabla]}_{indice:02d}.csv"
                    dataframe_de_salida(salidas[tipo], tipo, esquema, modo_edad).to_csv(
                        archivo,
                        index=False,
                        encoding="utf-8-sig",
                    )

        if args.desvincular_publicos:
            for tipo, tabla in (
                ("hh_anon", "hogares"),
                ("fam_anon", "familias"),
                ("per_anon", "personas"),
            ):
                archivo = dir_publica_salida / f"{nombres_base[tabla]}.csv"
                dataframe_de_salida(
                    publicos_consolidados[tipo],
                    tipo,
                    esquemas[0],
                    modo_edad,
                ).to_csv(
                    archivo,
                    index=False,
                    encoding="utf-8-sig",
                )

        print(
            "ETL finalizado: "
            f"{totales['hh_anon']} hogares, {totales['fam_anon']} familias, "
            f"{totales['per_anon']} personas en {len(assets)} formulario(s)."
        )
        print(f"PII encriptados en: {dir_pii}/")
        print(f"Datos anonimizados en: {dir_publica_salida}/")
    except (
        OSError,
        KeyError,
        TypeError,
        ValueError,
        requests.RequestException,
    ) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0
