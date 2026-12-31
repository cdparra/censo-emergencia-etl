import csv
import json
import os
import re
import tempfile
import unicodedata
import warnings
from datetime import date
from pathlib import Path

from workflow_integrations import configured_public_directory, public_csv_files


OUTPUT_NAME = "reporte_nna.xlsx"
SHELTER_DATA_DIRECTORY = Path(__file__).resolve().parent

PERSON_COLUMNS = {
    "fam_key",
    "sexo",
    "tiene_ci",
    "tramo_bebe",
    "indigena",
    "embarazada",
    "escolar",
    "actividades_nna",
}
FAMILY_COLUMNS = {
    "fam_key",
    "hh_key",
    "nna_separados",
    "riesgo",
    "seguro",
    "necesidades",
    "sint_fam",
    "hay_discap",
    "hay_enf",
    "perdio_ingreso",
    "apoyo_estado",
}
HOUSEHOLD_COLUMNS = {"hh_key", "albergue"}

NNA_HEADERS = [
    "name",
    "label",
    "Latitud",
    "Longitud",
    "Mapa",
    "NNA (0-17)",
    "Niñas",
    "Niños",
    "Recién nacidos (marcados)",
    "Menores de 1 año",
    "1 a 4",
    "5 a 11",
    "12 a 17",
    "Asiste (3-17)",
    "No asiste 3-4",
    "No asiste 5-11",
    "No asiste 12-17",
    "Sin CI",
    "Trabaja o ayuda en trabajo",
    "Cuida familiares o hace tareas de casa",
    "Adolescentes embarazadas",
    "Jefe/a de hogar menor",
    "Indígena",
]

FAMILY_HEADERS = [
    "name",
    "label",
    "Latitud",
    "Longitud",
    "Mapa",
    "Familias con NNA",
    "Con menores de 5",
    "Con embarazada",
    "NNA separados de la familia",
    "Hogar solo con menores",
    "Pide alimentos",
    "Pide agua potable",
    "Pide ropa para niños",
    "Pide ropa para niñas",
    "Pide pañales bebé",
    "Pide leche o fórmula (solo 12-13/12)",
    "Pide medicamentos",
    "Pide atención médica",
    "Pide colchones/frazadas",
    "Pide apoyo psicosocial",
    "Diarrea",
    "Fiebre",
    "Alguien con discapacidad",
    "Alguien con enfermedad de base",
    "Reporta riesgo o violencia",
    "No se siente seguro/a",
    "Perdió ingresos",
    "Recibe Tekoporã",
    "Recibe Abrazo",
    "Sin apoyo del Estado",
]

FAMILY_METRICS = [
    ("Con menores de 5", "under_five"),
    ("Con embarazada", "pregnant"),
    ("NNA separados de la familia", "separated"),
    ("Hogar solo con menores", "only_minors"),
    ("Pide alimentos", "food"),
    ("Pide agua potable", "water"),
    ("Pide ropa para niños", "clothes_boys"),
    ("Pide ropa para niñas", "clothes_girls"),
    ("Pide pañales bebé", "diapers"),
    ("Pide leche o fórmula (solo 12-13/12)", "formula"),
    ("Pide medicamentos", "medicine"),
    ("Pide atención médica", "medical_care"),
    ("Pide colchones/frazadas", "bedding"),
    ("Pide apoyo psicosocial", "psychosocial"),
    ("Diarrea", "diarrhea"),
    ("Fiebre", "fever"),
    ("Alguien con discapacidad", "disability"),
    ("Alguien con enfermedad de base", "chronic_illness"),
    ("Reporta riesgo o violencia", "risk"),
    ("No se siente seguro/a", "unsafe"),
    ("Perdió ingresos", "lost_income"),
    ("Recibe Tekoporã", "tekopora"),
    ("Recibe Abrazo", "abrazo"),
    ("Sin apoyo del Estado", "no_state_support"),
]


def _normalize(value) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(character for character in text if not unicodedata.combining(character))
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _number(value):
    try:
        number = float(str(value).strip().replace(",", "."))
    except (TypeError, ValueError):
        return None
    return number


def _is_yes(value) -> bool:
    return _normalize(value) in {
        "1",
        "si",
        "si tiene",
        "yes",
        "true",
        "verdadero",
        "marcado",
        "asiste",
    }


def _is_no(value) -> bool:
    normalized = _normalize(value)
    return normalized in {"0", "no", "no tiene", "false", "falso"} or normalized.startswith(
        "no "
    )


def _contains(value, *phrases: str) -> bool:
    normalized = f" {_normalize(value)} "
    return any(f" {_normalize(phrase)} " in normalized for phrase in phrases)


def _has_reported_value(value) -> bool:
    normalized = _normalize(value)
    return bool(normalized) and normalized not in {
        "0",
        "no",
        "nr",
        "no responde",
        "sin dato",
        "ninguno",
        "ninguna",
    } and not normalized.startswith("no ")


def _age_info(person: dict) -> tuple[float | None, bool]:
    age = _number(person.get("edad"))
    if age is not None:
        return age, 0 <= age < 18
    age_range = _normalize(person.get("rango_edad"))
    if age_range in {"0 4", "0 a 4"}:
        return None, True
    if age_range in {"5 11", "5 a 11"}:
        return 5, True
    if age_range in {"12 17", "12 a 17"}:
        return 12, True
    if age_range in {"18 59", "18 a 59"}:
        return 18, False
    if age_range in {"60", "60 mas"}:
        return 60, False
    return None, False


def _shelter_name(household: dict | None) -> str:
    if household:
        shelter = str(household.get("albergue", "") or "").strip()
        other = str(household.get("albergue_otro", "") or "").strip()
        if other and _contains(shelter, "otro"):
            shelter = other
        if shelter:
            return shelter
    return "Sin albergue identificado"


def _read_shelter_catalog() -> tuple[dict[str, dict], dict[str, str]]:
    official_path = next(
        (
            SHELTER_DATA_DIRECTORY / filename
            for filename in ("refugios_unificado.json", "refugios_unificados.json")
            if (SHELTER_DATA_DIRECTORY / filename).is_file()
        ),
        None,
    )
    if official_path is None:
        raise FileNotFoundError(
            "No se encontró refugios_unificado.json ni refugios_unificados.json."
        )
    aliases_path = SHELTER_DATA_DIRECTORY / "refugios_otros.json"
    if not aliases_path.is_file():
        raise FileNotFoundError(f"No se encontró el archivo de equivalencias: {aliases_path}")

    with official_path.open("r", encoding="utf-8-sig") as source:
        official_rows = json.load(source)
    with aliases_path.open("r", encoding="utf-8-sig") as source:
        alias_rows = json.load(source)
    if not isinstance(official_rows, list) or not isinstance(alias_rows, dict):
        raise ValueError("Los archivos de refugios tienen una estructura JSON inválida.")

    catalog = {}
    for row in official_rows:
        if not isinstance(row, dict):
            raise ValueError("Cada refugio oficial debe ser un objeto JSON.")
        name = str(row.get("name_kobo", "") or "").strip()
        label = str(row.get("label_kobo", "") or "").strip()
        if not name or not label:
            raise ValueError("Cada refugio oficial debe incluir name_kobo y label_kobo.")
        key = _normalize(name)
        if key in catalog:
            raise ValueError(f"El nombre oficial de refugio está duplicado: {name}.")
        catalog[key] = {
            "name": name,
            "label": label,
            "lat": row.get("lat"),
            "lon": row.get("lon"),
            "map": str(row.get("link_asu") or row.get("link_sen") or "").strip(),
        }

    aliases = {}
    for alias, target in alias_rows.items():
        alias_key = _normalize(alias)
        target_key = _normalize(target)
        if not alias_key:
            warnings.warn(
                f"Se omitió una equivalencia de refugio con nombre alternativo vacío.",
                RuntimeWarning,
                stacklevel=2,
            )
            continue
        if target_key not in catalog:
            warnings.warn(
                f"La equivalencia del refugio '{alias}' apunta a un nombre oficial inexistente: "
                f"'{target}'; se conservará como refugio no catalogado.",
                RuntimeWarning,
                stacklevel=2,
            )
            continue
        official_name = catalog[target_key]["name"]
        if alias_key in aliases and aliases[alias_key] != official_name:
            warnings.warn(
                f"El nombre alternativo '{alias}' tiene equivalencias ambiguas y se omitió.",
                RuntimeWarning,
                stacklevel=2,
            )
            continue
        aliases[alias_key] = official_name
    return catalog, aliases


def _canonical_shelter_name(
    shelter: str, catalog: dict[str, dict], aliases: dict[str, str]
) -> str:
    key = _normalize(shelter)
    if key in catalog:
        return catalog[key]["name"]
    if key in aliases:
        return aliases[key]
    return shelter


def _shelter_report_metadata(shelter: str, catalog: dict[str, dict]) -> list:
    metadata = catalog.get(_normalize(shelter))
    if metadata is None:
        return [shelter, shelter, None, None, None]
    return [
        metadata["name"],
        metadata["label"],
        metadata["lat"],
        metadata["lon"],
        metadata["map"] or None,
    ]


def _read_csv(paths: list[Path], required: set[str], label: str) -> list[dict]:
    rows = []
    for path in paths:
        with path.open("r", encoding="utf-8-sig", newline="") as source:
            reader = csv.DictReader(source)
            columns = set(reader.fieldnames or [])
            missing = required - columns
            if missing:
                raise ValueError(
                    f"El CSV de {label} no contiene las columnas necesarias: "
                    f"{', '.join(sorted(missing))}."
                )
            rows.extend(reader)
    return rows


def _person_metrics() -> dict:
    return {
        "children": 0,
        "girls": 0,
        "boys": 0,
        "newborns": 0,
        "under_one": 0,
        "ages_1_4": 0,
        "ages_5_11": 0,
        "ages_12_17": 0,
        "school_attendance": 0,
        "not_attending_3_4": 0,
        "not_attending_5_11": 0,
        "not_attending_12_17": 0,
        "no_id": 0,
        "working": 0,
        "care_tasks": 0,
        "pregnant": 0,
        "minor_head": 0,
        "indigenous": 0,
        "under_five": 0,
        "adult": 0,
        "unknown_age": 0,
    }


def _add_person(metrics: dict, person: dict):
    age, is_child = _age_info(person)
    if not is_child:
        if age is not None and age >= 18:
            metrics["adult"] += 1
        elif age is None or age < 0:
            metrics["unknown_age"] += 1
        return

    metrics["children"] += 1
    if age is not None:
        if age < 1:
            metrics["under_one"] += 1
        elif age < 5:
            metrics["ages_1_4"] += 1
        elif age < 12:
            metrics["ages_5_11"] += 1
        else:
            metrics["ages_12_17"] += 1
        if age < 5:
            metrics["under_five"] += 1
    elif _normalize(person.get("rango_edad")) in {"0 4", "0 a 4"}:
        metrics["under_five"] += 1

    sex = _normalize(person.get("sexo"))
    if sex in {"f", "femenino", "mujer", "nina"}:
        metrics["girls"] += 1
    elif sex in {"m", "masculino", "hombre", "nino"}:
        metrics["boys"] += 1

    if _is_yes(person.get("tramo_bebe")) or _is_yes(person.get("frn")):
        metrics["newborns"] += 1
    if _is_no(person.get("tiene_ci")):
        metrics["no_id"] += 1
    if _is_yes(person.get("embarazada")):
        metrics["pregnant"] += 1
    if _has_reported_value(person.get("indigena")):
        metrics["indigenous"] += 1
    activities = person.get("actividades_nna", "")
    if _contains(activities, "trabajo", "trabaja", "ayuda en trabajo", "ayuda trabajo") and not _contains(
        activities, "no trabaja", "no ayuda"
    ):
        metrics["working"] += 1
    if _contains(activities, "cuida", "tareas de casa", "tarea domestica"):
        metrics["care_tasks"] += 1
    if _is_yes(person.get("fjefemenor")) or _contains(
        person.get("relacion_jefe"), "jefe", "jefa"
    ):
        metrics["minor_head"] += 1

    if age is None or age < 3:
        return
    schooling = person.get("escolar")
    if _is_yes(schooling):
        metrics["school_attendance"] += 1
    elif _is_no(schooling):
        if age < 5:
            metrics["not_attending_3_4"] += 1
        elif age < 12:
            metrics["not_attending_5_11"] += 1
        else:
            metrics["not_attending_12_17"] += 1


def _family_metric_values(family: dict, people: list[dict], counts: dict) -> dict:
    needs = family.get("necesidades", "")
    symptoms = family.get("sint_fam", "")
    support = family.get("apoyo_estado", "")
    separated = family.get("nna_separados")
    if not _has_reported_value(separated):
        separated = family.get("separados")
    unsafe = _is_no(family.get("seguro")) or _contains(
        family.get("seguro"), "inseguro", "no se siente seguro"
    )
    family_values = {
        "under_five": counts["under_five"] > 0,
        "pregnant": any(_is_yes(person.get("embarazada")) for person in people),
        "separated": _is_yes(separated) or ((_number(separated) or 0) > 0),
        "only_minors": (
            counts["children"] > 0
            and counts["adult"] == 0
            and counts["unknown_age"] == 0
        ),
        "food": _contains(needs, "alimentos", "comida"),
        "water": _contains(needs, "agua"),
        "clothes_boys": _contains(needs, "ropa ninos", "ropa para ninos", "ropa nino"),
        "clothes_girls": _contains(needs, "ropa ninas", "ropa para ninas", "ropa nina"),
        "diapers": _contains(needs, "panales", "panal bebe"),
        "formula": _contains(needs, "leche", "formula"),
        "medicine": _contains(needs, "medicamentos", "medicina"),
        "medical_care": _contains(needs, "atencion medica", "consulta medica"),
        "bedding": _contains(needs, "colchones", "frazadas"),
        "psychosocial": _contains(needs, "apoyo psicosocial", "apoyo psicologico"),
        "diarrhea": _contains(symptoms, "diarrea"),
        "fever": _contains(symptoms, "fiebre"),
        "disability": _is_yes(family.get("hay_discap")),
        "chronic_illness": _is_yes(family.get("hay_enf")),
        "risk": _is_yes(family.get("riesgo")),
        "unsafe": unsafe,
        "lost_income": _is_yes(family.get("perdio_ingreso")),
        "tekopora": _contains(support, "tekopora"),
        "abrazo": _contains(support, "abrazo"),
        "no_state_support": _contains(
            support,
            "sin apoyo del estado",
            "sin apoyo estado",
            "no recibe apoyo",
            "ningun apoyo",
            "ninguno",
            "ninguna",
        ),
    }
    return family_values


def _family_metrics() -> dict:
    return {key: 0 for _, key in FAMILY_METRICS}


def _write_rows(worksheet, start_row: int, headers: list[str], rows: list[list]):
    for column, header in enumerate(headers, start=1):
        worksheet.cell(start_row, column, header)
    for row_number, values in enumerate(rows, start=start_row + 1):
        for column, value in enumerate(values, start=1):
            worksheet.cell(row_number, column, value)


def _style_sheet(worksheet, title_row: int, subtitle_row: int, header_row: int, total_row=None):
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    last_column = worksheet.max_column
    title_fill = PatternFill("solid", fgColor="075277")
    header_fill = PatternFill("solid", fgColor="0876A8")
    worksheet.cell(title_row, 1).font = Font(bold=True, size=16, color="FFFFFF")
    worksheet.cell(title_row, 1).fill = title_fill
    worksheet.merge_cells(
        start_row=title_row,
        start_column=1,
        end_row=title_row,
        end_column=last_column,
    )
    for cell in worksheet[title_row]:
        cell.fill = title_fill
    if subtitle_row:
        worksheet.cell(subtitle_row, 1).font = Font(italic=True, color="536E7E")
        worksheet.cell(subtitle_row, 1).alignment = Alignment(wrap_text=True)
        if last_column > 1:
            worksheet.merge_cells(
                start_row=subtitle_row,
                start_column=1,
                end_row=subtitle_row,
                end_column=last_column,
            )
    if header_row:
        for cell in worksheet[header_row]:
            cell.fill = header_fill
            cell.font = Font(bold=True, color="FFFFFF")
            cell.alignment = Alignment(wrap_text=True, vertical="center")
    if total_row:
        for cell in worksheet[total_row]:
            cell.font = Font(bold=True)
            cell.border = Border(top=Side(style="thin", color="075277"))
    worksheet.freeze_panes = f"A{header_row + 1}" if header_row else "A3"
    if header_row:
        worksheet.auto_filter.ref = (
            f"A{header_row}:{get_column_letter(last_column)}{worksheet.max_row}"
        )
    for column in range(1, last_column + 1):
        values = [
            str(worksheet.cell(row, column).value or "")
            for row in range(1, worksheet.max_row + 1)
        ]
        width = min(max(max((len(value) for value in values), default=0) + 2, 12), 38)
        worksheet.column_dimensions[get_column_letter(column)].width = width
    if header_row:
        worksheet.row_dimensions[header_row].height = 48


def _build_workbook(
    output_path: Path,
    nna_by_shelter: dict[str, dict],
    families_by_shelter: dict[str, dict],
    shelter_catalog: dict[str, dict],
    generated_date: str,
):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    workbook = Workbook()
    summary = workbook.active
    summary.title = "Resumen"
    summary.cell(1, 1, "Niñez y adolescencia en los albergues")
    summary.cell(
        2,
        1,
        f"Datos públicos generados el {generated_date}, sin nombres, CI ni identificadores.",
    )

    nna_total = _person_metrics()
    for metrics in nna_by_shelter.values():
        for key in nna_total:
            nna_total[key] += metrics[key]
    family_total = {"families_with_children": 0, **_family_metrics()}
    for metrics in families_by_shelter.values():
        for key in family_total:
            family_total[key] += metrics.get(key, 0)

    sections = [
        (3, "Niñas, niños y adolescentes", [
            ("NNA (0-17)", nna_total["children"]),
            ("Niñas", nna_total["girls"]),
            ("Niños", nna_total["boys"]),
            ("Recién nacidos (marcados)", nna_total["newborns"]),
        ]),
        (10, "Grupos de edad", [
            ("Menores de 1 año", nna_total["under_one"]),
            ("1 a 4", nna_total["ages_1_4"]),
            ("5 a 11", nna_total["ages_5_11"]),
            ("12 a 17", nna_total["ages_12_17"]),
        ]),
        (25, "Escuela", [
            ("Asiste (3-17)", nna_total["school_attendance"]),
            ("No asiste 3-4", nna_total["not_attending_3_4"]),
            ("No asiste 5-11", nna_total["not_attending_5_11"]),
            ("No asiste 12-17", nna_total["not_attending_12_17"]),
        ]),
        (40, "Protección (personas)", [
            ("Sin CI", nna_total["no_id"]),
            ("Trabaja o ayuda en trabajo", nna_total["working"]),
            ("Cuida familiares o hace tareas de casa", nna_total["care_tasks"]),
            ("Adolescentes embarazadas", nna_total["pregnant"]),
            ("Jefe/a de hogar menor", nna_total["minor_head"]),
            ("Indígena", nna_total["indigenous"]),
        ]),
        (57, "Protección (familias)", [
            ("Familias con NNA", family_total["families_with_children"]),
            ("NNA separados de la familia", family_total["separated"]),
            ("Hogar solo con menores", family_total["only_minors"]),
            ("Reporta riesgo o violencia", family_total["risk"]),
            ("No se siente seguro/a", family_total["unsafe"]),
        ]),
        (72, "Necesidades (familias con NNA)", [
            (label, family_total[key])
            for label, key in FAMILY_METRICS[4:14]
        ]),
        (95, "Salud y situación (familias con NNA)", [
            (label, family_total[key])
            for label, key in FAMILY_METRICS[14:]
        ]),
    ]
    for row, title, values in sections:
        summary.cell(row, 1, title)
        summary.cell(row, 2, "Cantidad")
        for offset, (label, amount) in enumerate(values, start=1):
            summary.cell(row + offset, 1, label)
            summary.cell(row + offset, 2, amount)
        for cell in summary[row]:
            cell.fill = PatternFill("solid", fgColor="0876A8")
            cell.font = Font(bold=True, color="FFFFFF")
    _style_sheet(summary, 1, 2, None)

    family_order = sorted(
        families_by_shelter,
        key=lambda shelter: (-families_by_shelter[shelter]["families_with_children"], shelter.lower()),
    )
    family_rows = []
    for shelter in family_order:
        counts = families_by_shelter[shelter]
        family_rows.append(
            [
                *_shelter_report_metadata(shelter, shelter_catalog),
                counts["families_with_children"],
                *[counts[key] for _, key in FAMILY_METRICS],
            ]
        )
    family_rows.append(
        [
            "TOTAL",
            "",
            None,
            None,
            None,
            family_total["families_with_children"],
            *[family_total[key] for _, key in FAMILY_METRICS],
        ]
    )
    shelter_families = workbook.create_sheet("Familias con NNA")
    shelter_families.cell(1, 1, "Familias con NNA por albergue")
    shelter_families.cell(
        2,
        1,
        "Cantidad de familias. Necesidades y síntomas son de la familia, no necesariamente del niño o niña.",
    )
    _write_rows(shelter_families, 4, FAMILY_HEADERS, family_rows)
    _style_sheet(shelter_families, 1, 2, 4, shelter_families.max_row)

    nna_order = sorted(
        nna_by_shelter,
        key=lambda shelter: (-nna_by_shelter[shelter]["children"], shelter.lower()),
    )
    nna_rows = []
    for shelter in nna_order:
        counts = nna_by_shelter[shelter]
        nna_rows.append(
            [
                *_shelter_report_metadata(shelter, shelter_catalog),
                counts["children"],
                counts["girls"],
                counts["boys"],
                counts["newborns"],
                counts["under_one"],
                counts["ages_1_4"],
                counts["ages_5_11"],
                counts["ages_12_17"],
                counts["school_attendance"],
                counts["not_attending_3_4"],
                counts["not_attending_5_11"],
                counts["not_attending_12_17"],
                counts["no_id"],
                counts["working"],
                counts["care_tasks"],
                counts["pregnant"],
                counts["minor_head"],
                counts["indigenous"],
            ]
        )
    nna_rows.append(
        [
            "TOTAL",
            "",
            None,
            None,
            None,
            *[
                nna_total[key]
                for key in (
                    "children",
                    "girls",
                    "boys",
                    "newborns",
                    "under_one",
                    "ages_1_4",
                    "ages_5_11",
                    "ages_12_17",
                    "school_attendance",
                    "not_attending_3_4",
                    "not_attending_5_11",
                    "not_attending_12_17",
                    "no_id",
                    "working",
                    "care_tasks",
                    "pregnant",
                    "minor_head",
                    "indigenous",
                )
            ],
        ]
    )
    children_by_shelter = workbook.create_sheet("NNA por albergue")
    children_by_shelter.cell(1, 1, "Niños, niñas y adolescentes por albergue")
    children_by_shelter.cell(
        2,
        1,
        "Personas de 0 a 17 años. Edad aproximada, calculada por año de nacimiento.",
    )
    _write_rows(children_by_shelter, 4, NNA_HEADERS, nna_rows)
    _style_sheet(children_by_shelter, 1, 2, 4, children_by_shelter.max_row)
    for worksheet in (shelter_families, children_by_shelter):
        for row in range(5, worksheet.max_row):
            map_cell = worksheet.cell(row, 5)
            if map_cell.value:
                map_cell.hyperlink = map_cell.value
                map_cell.value = "Abrir mapa"
                map_cell.style = "Hyperlink"

    actions = workbook.create_sheet("Qué hacer")
    actions.cell(1, 1, "Qué hacer con la niñez y adolescencia")
    actions.cell(2, 1, "Propuesta a validar con CODENI, MSPBS, MEC y MINNA.")
    _write_rows(
        actions,
        4,
        ["Plazo", "Acción", "Responsable sugerido", "Cómo ubicar los casos"],
        [
            [
                "Inmediato",
                "Verificar y proteger a NNA separados y hogares solo con menores (confidencial)",
                "CODENI + MINNA",
                "Lista familias con NNA: filtros de separados / hogar solo",
            ],
            [
                "Inmediato",
                "Control de recién nacidos y menores de 1 año: lactancia, peso, vacunas",
                "MSPBS (USF)",
                "Lista NNA: recién nacidos, menores de 1 año",
            ],
            [
                "Inmediato",
                "Control prenatal y protocolo de protección para adolescentes embarazadas (descartar abuso)",
                "MSPBS + CODENI",
                "Lista NNA: adolescentes embarazadas",
            ],
            [
                "Inmediato",
                "Alimentos, agua segura, pañales, ropa y colchones",
                "Municipalidad + SEN",
                'Lista familias con NNA: columnas "Pide"',
            ],
            [
                "0-30 días",
                "Espacios seguros y de juego, iluminación y baños separados",
                "Municipalidad + organizaciones",
                "Hoja Familias con NNA por albergue",
            ],
            [
                "1-2 meses",
                "Cedulación de NNA sin CI",
                "Dpto. de Identificaciones",
                "Lista NNA: sin CI",
            ],
            [
                "Antes del 2 de marzo",
                "Matrícula, kits escolares y transporte; revisar quienes no asisten",
                "MEC + Municipalidad",
                "Lista NNA: no asiste",
            ],
            [
                "1-6 meses",
                "Prevención del trabajo infantil y apoyo a las familias",
                "CODENI + MDS + MTESS",
                "Lista NNA: trabaja o ayuda en trabajo",
            ],
        ],
    )
    actions.cell(14, 1, "• El formulario no pregunta por vacunas, peso/talla ni lactancia: hay que relevarlo en terreno.")
    actions.cell(15, 1, "• En las fichas del censo, salud y discapacidad se preguntan por familia, no por niño o niña.")
    actions.cell(16, 1, "• Puede haber NNA no contados si no tienen edad registrada.")
    actions.cell(17, 1, '• "Recién nacidos" es la marca del formulario (menos de 28 días); "menores de 1 año" usa la edad aproximada.')
    actions.cell(18, 1, '• La pregunta de asistencia se hizo en diciembre; verificar si "no asiste" se debe a las vacaciones.')
    _style_sheet(actions, 1, 2, 4)
    actions.auto_filter.ref = "A4:D12"
    for row in range(5, 13):
        for cell in actions[row]:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    for row in range(14, 19):
        actions.cell(row, 1).font = Font(italic=True, color="536E7E")
        actions.merge_cells(start_row=row, start_column=1, end_row=row, end_column=4)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f"{output_path.stem}.",
        suffix=".xlsx",
        dir=output_path.parent,
    )
    os.close(descriptor)
    temporary_path = Path(temporary_name)
    try:
        workbook.save(temporary_path)
        os.replace(temporary_path, output_path)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()


def create_nna_report(config: dict, unlinked: bool) -> Path:
    shelter_catalog, shelter_aliases = _read_shelter_catalog()
    _, files_by_table = public_csv_files(config, unlinked)
    households = _read_csv(
        files_by_table["hogares"], HOUSEHOLD_COLUMNS, "hogares"
    )
    families = _read_csv(files_by_table["familias"], FAMILY_COLUMNS, "familias")
    people_required = set(PERSON_COLUMNS)
    people_required.add("rango_edad")
    people_rows = []
    for path in files_by_table["personas"]:
        with path.open("r", encoding="utf-8-sig", newline="") as source:
            reader = csv.DictReader(source)
            columns = set(reader.fieldnames or [])
            missing = people_required - columns
            missing.discard("rango_edad")
            if "edad" not in columns and "rango_edad" not in columns:
                missing.add("edad o rango_edad")
            if missing:
                raise ValueError(
                    "El CSV de personas no contiene las columnas necesarias: "
                    f"{', '.join(sorted(missing))}."
                )
            people_rows.extend(reader)

    household_by_key = {}
    for household in households:
        key = household.get("hh_key")
        if key:
            household_by_key[key] = household

    people_by_family: dict[str, list[dict]] = {}
    for person in people_rows:
        family_key = person.get("fam_key")
        if family_key:
            people_by_family.setdefault(family_key, []).append(person)

    nna_by_shelter: dict[str, dict] = {}
    families_by_shelter: dict[str, dict] = {}
    for family in families:
        family_key = family.get("fam_key")
        if not family_key:
            continue
        people = people_by_family.get(family_key, [])
        person_counts = _person_metrics()
        for person in people:
            _add_person(person_counts, person)
        if person_counts["children"] == 0:
            continue
        shelter = _canonical_shelter_name(
            _shelter_name(household_by_key.get(family.get("hh_key"))),
            shelter_catalog,
            shelter_aliases,
        )
        nna_metrics = nna_by_shelter.setdefault(shelter, _person_metrics())
        for key in nna_metrics:
            nna_metrics[key] += person_counts[key]
        family_metrics = families_by_shelter.setdefault(
            shelter,
            {
                "families_with_children": 0,
                **_family_metrics(),
            },
        )
        family_metrics["families_with_children"] += 1
        family_values = _family_metric_values(family, people, person_counts)
        for key, value in family_values.items():
            family_metrics[key] += int(value)

    generated_date = date.today().strftime("%d/%m/%Y")
    output_path = configured_public_directory(config) / OUTPUT_NAME
    _build_workbook(
        output_path,
        nna_by_shelter,
        families_by_shelter,
        shelter_catalog,
        generated_date,
    )
    return output_path
