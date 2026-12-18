import argparse
import os
import hmac
import hashlib
import requests
import pandas as pd
from cryptography.fernet import Fernet
from claves_publicas import LlavesPublicas
from proteccion_datos import cargar_configuracion, obtener_fernet

parser = argparse.ArgumentParser(description="Descarga y anonimiza los datos del censo.")
parser.add_argument(
    "--desvincular-publicos",
    action="store_true",
    help=(
        "Genera claves aleatorias para relacionar las tablas públicas entre sí, "
        "sin reutilizar las claves de los archivos PII cifrados. Escribe hogares.csv, "
        "familias.csv y personas.csv en la subcarpeta desvinculados."
    ),
)
ARGS = parser.parse_args()
LLAVES_PUBLICAS = LlavesPublicas(desvincular=ARGS.desvincular_publicos)

# ==========================================
# 1. CARGAR CONFIGURACIÓN DESDE settings.json
# ==========================================
CFG = cargar_configuracion("settings.json")

KOBO_SERVER = CFG["kobo_server"].rstrip("/")
ASSET_UID = CFG.get("asset_uid") or CFG["asset_uuid"]
API_TOKEN = CFG["api_token"]
SECRET_SALT = CFG["secret_salt"]
ENCRYPTION_KEY = CFG["encryption_key"]
MODO_EDAD_PERSONAS = CFG.get("modo_edad_personas", "rangos")
if MODO_EDAD_PERSONAS not in {"exacta", "rangos"}:
    raise ValueError("'modo_edad_personas' debe ser 'exacta' o 'rangos'.")
DIR_ZONA1_PII = CFG.get("dir_zona1_pii", "zona1_pii_restringida")
DIR_ZONA2_ANON = CFG.get("dir_zona2_anon", "zona2_dashboard_anon")
HOUSEHOLDS_FILENAME = CFG.get("households_filename", "hogares")
FAMILIES_FILENAME = CFG.get("families_filename", "familias")
PEOPLE_FILENAME = CFG.get("people_filename", "personas")
DIR_ZONA2_SALIDA = (
    os.path.join(DIR_ZONA2_ANON, "desvinculados")
    if ARGS.desvincular_publicos
    else DIR_ZONA2_ANON
)
HOUSEHOLDS_PUBLIC_FILENAME = HOUSEHOLDS_FILENAME
FAMILIES_PUBLIC_FILENAME = FAMILIES_FILENAME
PEOPLE_PUBLIC_FILENAME = PEOPLE_FILENAME

# ==========================================
# 2. FUNCIONES DE ENCRIPTACIÓN Y ANONIMIZACIÓN
# ==========================================
def guardar_csv_encriptado(df: pd.DataFrame, ruta_salida: str, fernet: Fernet):
    """Convierte el DataFrame a CSV en memoria y escribe solo el contenido encriptado."""
    csv_bytes = df.to_csv(index=False).encode("utf-8-sig")
    token_encriptado = fernet.encrypt(csv_bytes)
    with open(ruta_salida, "wb") as f:
        f.write(token_encriptado)

def crear_llave(valor_crudo: str) -> str:
    """Genera un ID determinístico e irreversible sin exponer el _uuid de Kobo."""
    return hmac.new(
        SECRET_SALT.encode("utf-8"),
        str(valor_crudo).encode("utf-8"),
        hashlib.sha256
    ).hexdigest()[:16]

def get_val(diccionario: dict, nombre_campo: str, default=None):
    """Busca un campo por nombre exacto o sufijo (ej. 'g_datos/g_reg/albergue')."""
    if not isinstance(diccionario, dict):
        return default
    if nombre_campo in diccionario:
        return diccionario[nombre_campo]
    sufijo = f"/{nombre_campo}"
    for k, v in diccionario.items():
        if k.endswith(sufijo):
            return v
    return default

def rango_humanitario(edad_val) -> str:
    """Agrupa la edad en tramos estándar para evitar identificación por año exacto."""
    try:
        edad = int(float(edad_val))
    except (TypeError, ValueError):
        return "Sin dato"
    if edad < 5: return "0-4"
    if edad < 12: return "5-11"
    if edad < 18: return "12-17"
    if edad < 60: return "18-59"
    return "60+"

def datos_edad_persona(edad_val, modo: str) -> dict:
    """Devuelve la edad exacta o agrupada según el modo de exportación configurado."""
    if modo == "exacta":
        return {"edad": edad_val}
    if modo == "rangos":
        return {"rango_edad": rango_humanitario(edad_val)}
    raise ValueError("'modo_edad_personas' debe ser 'exacta' o 'rangos'.")

def descargar_todos_los_envios(server: str, asset_uid: str, token: str) -> list:
    """Descarga todos los registros manejando paginación automáticamente."""
    headers = {"Authorization": f"Token {token}"}
    url = f"{server}/api/v2/assets/{asset_uid}/data.json?limit=1000"
    resultados = []
    while url:
        resp = requests.get(url, headers=headers, timeout=60)
        resp.raise_for_status()
        data = resp.json()
        resultados.extend(data.get("results", []))
        url = data.get("next")
    return resultados

# ==========================================
# 3. EXTRACCIÓN DESDE KOBOTOOLBOX API v2
# ==========================================
submissions = descargar_todos_los_envios(KOBO_SERVER, ASSET_UID, API_TOKEN)

hh_pii, fam_pii, per_pii = [], [], []
hh_anon, fam_anon, per_anon = [], [], []

# ==========================================
# 4. TRANSFORMACIÓN, ARMONIZACIÓN V1/V2 Y SEPARACIÓN
# ==========================================
for sub in submissions:
    raw_hh_id = sub.get("_uuid") or sub.get("_id")
    hh_key = crear_llave(f"HH_{raw_hh_id}")
    hh_key_publica = LLAVES_PUBLICAS.hogar(hh_key)

    albergue = get_val(sub, "albergue")
    # Armonización V1 -> V2: limpiar Zonas_RI14 y Sub_Zona_RI14 si no es RI14
    es_ri14 = (albergue == "ri_2_de_mayo_ri14")
    zonas_ri14 = get_val(sub, "Zonas_RI14") if es_ri14 else None
    sub_zona_ri14 = get_val(sub, "Sub_Zona_RI14") if es_ri14 else None

    # --- NIVEL 1: HOGAR / REGISTRO ---
    hh_pii.append({
        "hh_key": hh_key,
        "kobo_uuid": raw_hh_id,
        "enc_nombre": get_val(sub, "enc_nombre"),
        "enc_celular": get_val(sub, "enc_celular"),
        "observaciones": get_val(sub, "observaciones"),
    })

    familias = get_val(sub, "familias", []) or []

    hh_anon.append({
        "hh_key": hh_key_publica,
        "fecha_envio": str(sub.get("_submission_time", ""))[:10],
        "fecha_ingreso": get_val(sub, "fecha"),
        "consent": get_val(sub, "consent"),
        "enc_institucion": get_val(sub, "enc_institucion"),
        "albergue": albergue,
        "albergue_otro": get_val(sub, "albergue_otro"),
        "Zonas_RI14": zonas_ri14,
        "Sub_Zona_RI14": sub_zona_ri14,
        "se_mudo": get_val(sub, "se_mudo"),
        "n_fam_total": get_val(sub, "n_fam_total") or len(familias),
        "cont_a": get_val(sub, "cont_a"),
        "start_geopoint": get_val(sub, "start-geopoint"),
        "bg_location": get_val(sub, "bg_location"),          
    })

    # --- NIVEL 2: FAMILIAS ---
    for i, fam in enumerate(familias):
        fam_key = crear_llave(f"FAM_{raw_hh_id}_{i}")
        fam_key_publica = LLAVES_PUBLICAS.familia(fam_key)

        fam_pii.append({
            "fam_key": fam_key,
            "hh_key": hh_key,
            "cod_familia": get_val(fam, "cod_familia"),
            "mud_ci": get_val(fam, "mud_ci"),
            "nro_vivienda": get_val(fam, "nro_vivienda"),
            "telefono": get_val(fam, "telefono"),
            "contacto_nombre": get_val(fam, "contacto_nombre"),
            "contacto_tel": get_val(fam, "contacto_tel"),
            "separados_donde": get_val(fam, "separados_donde"),
            "nna_separados_donde_con_quien": get_val(fam, "nna_separados_donde_con_quien"),
            "apoyos_discap": get_val(fam, "apoyos_discap"),
            "org_base_cual": get_val(fam, "org_base_cual"),
        })

        integrantes = get_val(fam, "integrantes", []) or []

        fam_anon.append({
            "fam_key": fam_key_publica,
            "hh_key": hh_key_publica,
            "fam_num": get_val(fam, "fam_num") or (i + 1),
            "tipo_registro": get_val(fam, "tipo_registro"),
            "reg_completo": get_val(fam, "reg_completo"),
            "censado_prev": get_val(fam, "censado_prev"),
            # Origen
            "barrio": get_val(fam, "barrio"),
            "barrio_otro": get_val(fam, "barrio_otro"),
            "Zona": get_val(fam, "Zona"),
            "estado_viv": get_val(fam, "estado_viv"),
            "cuando_salio": get_val(fam, "cuando_salio"),
            "cuando_salio_dias": get_val(fam, "cuando_salio_dias"),
            "negocio": get_val(fam, "negocio"),
            "negocio_traslado": get_val(fam, "negocio_traslado"),
            # Composición y procedencia
            "n_integrantes": get_val(fam, "n_integrantes") or len(integrantes),
            "anios_aqui": get_val(fam, "anios_aqui"),
            "procedencia": get_val(fam, "procedencia"),
            "depto_origen": get_val(fam, "depto_origen"),
            "pais_origen": get_val(fam, "pais_origen"),
            # Salud y discapacidad
            "discapacidad": get_val(fam, "discapacidad"),
            "tipo_discap": get_val(fam, "tipo_discap"),
            "tea": get_val(fam, "tea"),
            "cert_discap": get_val(fam, "cert_discap"),
            "trat_discap": get_val(fam, "trat_discap"),
            "enf_fam": get_val(fam, "enf_fam"),
            "condicion": get_val(fam, "condicion"),
            "medicacion": get_val(fam, "medicacion"),
            "medic_tipo": get_val(fam, "medic_tipo"),
            "sint_fam": get_val(fam, "sint_fam"),
            "sint_fam_detalle": get_val(fam, "sint_fam_detalle"),
            "hay_discap": get_val(fam, "hay_discap"),
            "hay_enf": get_val(fam, "hay_enf"),
            "hay_med": get_val(fam, "hay_med"),
            "hay_sint": get_val(fam, "hay_sint"),
            # Protección y necesidades
            "necesidades": get_val(fam, "necesidades"),
            "necesidades_otro": get_val(fam, "necesidades_otro"),
            "acceso": get_val(fam, "acceso"),
            "mascotas": get_val(fam, "mascotas"),
            "separados": get_val(fam, "separados"),
            "n_separados": get_val(fam, "n_separados"),
            "nna_separados": get_val(fam, "nna_separados"),
            "seguro": get_val(fam, "seguro"),
            "riesgo": get_val(fam, "riesgo"),
            "org_base": get_val(fam, "org_base"),
            # Medios de vida y apoyos
            "perdio_ingreso": get_val(fam, "perdio_ingreso"),
            "apoyo_estado": get_val(fam, "apoyo_estado"),
            "apoyo_estado_otro": get_val(fam, "apoyo_estado_otro"),
            "apoyo_evac": get_val(fam, "apoyo_evac"),
            "apoyo_evac_tipo": get_val(fam, "apoyo_evac_tipo"),
            "apoyo_evac_otro": get_val(fam, "apoyo_evac_otro"),
            "apoyo_evac_quien": get_val(fam, "apoyo_evac_quien"),
            "apoyo_evac_quien_otra": get_val(fam, "apoyo_evac_quien_otra"),
            "destino": get_val(fam, "destino"),
            # Totales y alertas calculadas
            "t_total": get_val(fam, "t_total"),
            "t_18": get_val(fam, "t_18"),
            "t_60": get_val(fam, "t_60"),
            "t_5": get_val(fam, "t_5"),
            "t_emb": get_val(fam, "t_emb"),
            "t_rn": get_val(fam, "t_rn"),
            "t_sinci": get_val(fam, "t_sinci"),
            "t_noesc": get_val(fam, "t_noesc"),
            "t_jefemenor": get_val(fam, "t_jefemenor"),
            "n_alertas": get_val(fam, "n_alertas"),
            "fin_anticipado": get_val(fam, "fin_anticipado"),
        })

        # --- NIVEL 3: INTEGRANTES (PERSONAS) ---
        for j, per in enumerate(integrantes):
            person_key = crear_llave(f"PER_{raw_hh_id}_{i}_{j}")
            person_key_publica = LLAVES_PUBLICAS.persona(person_key)

            per_pii.append({
                "person_key": person_key,
                "fam_key": fam_key,
                "hh_key": hh_key,
                "enc_nombre": get_val(sub, "enc_nombre"),
                "enc_celular": get_val(sub, "enc_celular"),
                "nombres": get_val(per, "nombres"),
                "nro_ci": get_val(per, "nro_ci"),
                "anio_nac": get_val(per, "anio_nac"),
                "pueblo_indigena": get_val(per, "pueblo_indigena"),
                "actividades_nna_otra": get_val(per, "actividades_nna_otra"),
            })

            edad_calc = get_val(per, "edad")

            per_anon.append({
                "person_key": person_key_publica,
                "fam_key": fam_key_publica,
                "hh_key": hh_key_publica,
                "p_num": get_val(per, "p_num") or (j + 1),
                "relacion_jefe": get_val(per, "relacion_jefe"),
                "sexo": get_val(per, "sexo"),
                "tiene_ci": get_val(per, "tiene_ci"),
                "tramo_bebe": get_val(per, "tramo_bebe"),
                "rango_form": get_val(per, "rango"),
                **datos_edad_persona(edad_calc, MODO_EDAD_PERSONAS),
                "indigena": get_val(per, "indigena"),
                "nacionalidad": get_val(per, "nacionalidad"),
                "embarazada": get_val(per, "embarazada"),
                "escolar": get_val(per, "escolar"),
                "trab_principal": get_val(per, "trab_principal"),
                "trab_otro": get_val(per, "trab_otro"),
                "trab_rem": get_val(per, "trab_rem"),
                "ingreso": get_val(per, "ingreso"),
                "actividades_nna": get_val(per, "actividades_nna"),
                # Banderas binarias
                "f18": get_val(per, "f18"),
                "f60": get_val(per, "f60"),
                "f5": get_val(per, "f5"),
                "frn": get_val(per, "frn"),
                "femb": get_val(per, "femb"),
                "fsinci": get_val(per, "fsinci"),
                "fsinedad": get_val(per, "fsinedad"),
                "ftrab": get_val(per, "ftrab"),
                "fnoescolar": get_val(per, "fnoescolar"),
                "fjefemenor": get_val(per, "fjefemenor"),
            })

# ==========================================
# 5. CARGA EN ZONAS AISLADAS
# ==========================================
os.makedirs(DIR_ZONA1_PII, exist_ok=True)
os.makedirs(DIR_ZONA2_SALIDA, exist_ok=True)

fernet = obtener_fernet(ENCRYPTION_KEY, SECRET_SALT)

# Zona 1: Encriptada (.csv.enc)
guardar_csv_encriptado(pd.DataFrame(hh_pii), f"{DIR_ZONA1_PII}/{HOUSEHOLDS_FILENAME}_pii.csv.enc", fernet)
guardar_csv_encriptado(pd.DataFrame(fam_pii), f"{DIR_ZONA1_PII}/{FAMILIES_FILENAME}_pii.csv.enc", fernet)
guardar_csv_encriptado(pd.DataFrame(per_pii), f"{DIR_ZONA1_PII}/{PEOPLE_FILENAME}_pii.csv.enc", fernet)

# Zona 2: CSV planos anonimizados para el Dashboard
pd.DataFrame(hh_anon).to_csv(
    f"{DIR_ZONA2_SALIDA}/{HOUSEHOLDS_PUBLIC_FILENAME}.csv", index=False, encoding="utf-8-sig"
)
pd.DataFrame(fam_anon).to_csv(
    f"{DIR_ZONA2_SALIDA}/{FAMILIES_PUBLIC_FILENAME}.csv", index=False, encoding="utf-8-sig"
)
pd.DataFrame(per_anon).to_csv(
    f"{DIR_ZONA2_SALIDA}/{PEOPLE_PUBLIC_FILENAME}.csv", index=False, encoding="utf-8-sig"
)

print(f"ETL finalizado: {len(hh_anon)} hogares, {len(fam_anon)} familias, {len(per_anon)} personas.")
print(f"PII encriptados en: {DIR_ZONA1_PII}/")
print(f"Datos anonimizados en: {DIR_ZONA2_SALIDA}/")