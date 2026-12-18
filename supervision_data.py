import re
import unicodedata
from pathlib import Path
from typing import Any

from etl_censo import (
    cargar_esquemas,
    descargar_todos_los_envios,
    evaluar_campo,
    get_val,
    normalizar_asset_uuids,
)


def texto(valor: Any) -> str:
    return "" if valor is None else str(valor).strip()


def normalizar_texto(valor: str) -> str:
    descompuesto = unicodedata.normalize("NFKD", valor.casefold())
    return "".join(caracter for caracter in descompuesto if not unicodedata.combining(caracter))


def solo_digitos(valor: str) -> str:
    return re.sub(r"\D", "", valor)


def obtener_campo(
    registro: dict,
    campos: dict,
    nombre: str,
    registros: dict[str, dict],
) -> Any:
    if nombre not in campos:
        raise ValueError(f"El esquema no define el campo necesario '{nombre}'.")
    return evaluar_campo(registro, campos[nombre], {}, registros)


def lista_numeros_vivienda(valor: Any) -> list[str]:
    valores = valor if isinstance(valor, list) else [valor]
    return [texto(item) for item in valores if texto(item)]


def cargar_registros_supervision(
    configuracion: dict,
    archivo_datos: Path,
) -> list[dict]:
    assets = normalizar_asset_uuids(
        configuracion.get("asset_uuid", configuracion.get("asset_uid"))
    )
    esquemas = cargar_esquemas(archivo_datos, len(assets))
    servidor = configuracion["kobo_server"]
    token = configuracion["api_token"]
    if not isinstance(servidor, str) or not isinstance(token, str):
        raise ValueError("'kobo_server' y 'api_token' deben ser texto.")
    servidor = servidor.rstrip("/")

    registros_supervision = []
    for indice, (asset_uid, esquema) in enumerate(zip(assets, esquemas), start=1):
        tablas = esquema["tables"]
        for tabla, campo in (
            ("hh_pii", "enc_nombre"),
            ("hh_pii", "enc_celular"),
            ("hh_anon", "albergue"),
            ("fam_pii", "nro_vivienda"),
        ):
            if campo not in tablas[tabla]:
                raise ValueError(f"El esquema requiere '{campo}' en '{tabla}'.")

        submissions = descargar_todos_los_envios(servidor, asset_uid, token)
        for submission in submissions:
            if not isinstance(submission, dict):
                raise ValueError("Kobo devolvió un envío que no es un objeto.")
            viviendas = get_val(submission, esquema["families_field"], []) or []
            if not isinstance(viviendas, list):
                raise ValueError(
                    f"El campo '{esquema['families_field']}' debe ser una lista de familias."
                )
            related_records = {"household": submission}
            numeracion = []
            for familia in viviendas:
                if not isinstance(familia, dict):
                    raise ValueError("Kobo devolvió un registro de familia que no es un objeto.")
                numeracion.extend(
                    lista_numeros_vivienda(
                        obtener_campo(
                            familia,
                            tablas["fam_pii"],
                            "nro_vivienda",
                            {**related_records, "family": familia},
                        )
                    )
                )

            registros_supervision.append(
                {
                    "submitted_at": texto(get_val(submission, "_submission_time")),
                    "enumerator": texto(
                        obtener_campo(
                            submission,
                            tablas["hh_pii"],
                            "enc_nombre",
                            related_records,
                        )
                    ),
                    "phone": texto(
                        obtener_campo(
                            submission,
                            tablas["hh_pii"],
                            "enc_celular",
                            related_records,
                        )
                    ),
                    "shelter": texto(
                        obtener_campo(
                            submission,
                            tablas["hh_anon"],
                            "albergue",
                            related_records,
                        )
                    ),
                    "housing_numbers": numeracion,
                    "form": f"Formulario {indice:02d}",
                }
            )
    return registros_supervision


def filtrar_registros(
    registros: list[dict],
    query: str,
    shelter: str,
) -> list[dict]:
    texto_busqueda = normalizar_texto(query.strip())
    telefono_busqueda = solo_digitos(query)
    shelter_busqueda = normalizar_texto(shelter.strip())
    filtrados = []

    for registro in registros:
        if shelter_busqueda and normalizar_texto(registro["shelter"]) != shelter_busqueda:
            continue
        if texto_busqueda:
            coincide_nombre = texto_busqueda in normalizar_texto(registro["enumerator"])
            coincide_telefono = bool(telefono_busqueda) and (
                telefono_busqueda in solo_digitos(registro["phone"])
            )
            if not coincide_nombre and not coincide_telefono:
                continue
        filtrados.append(registro)
    return sorted(filtrados, key=lambda registro: registro["submitted_at"], reverse=True)


def lista_albergues(registros: list[dict]) -> list[str]:
    valores = {registro["shelter"] for registro in registros if registro["shelter"]}
    return sorted(valores, key=normalizar_texto)
