import base64
import hashlib
import json
import re
from pathlib import Path

from cryptography.fernet import Fernet


def cargar_configuracion(ruta):
    """Carga settings.json y permite comentarios de línea completos con //."""
    contenido = Path(ruta).read_text(encoding="utf-8")
    contenido = re.sub(r"(?m)^[ \t]*//[^\r\n]*(?:\r?\n|$)", "", contenido)
    configuracion = json.loads(contenido)
    if not isinstance(configuracion, dict):
        raise ValueError("La configuración debe ser un objeto JSON.")
    return configuracion


def obtener_fernet(clave_texto: str, salt_texto: str) -> Fernet:
    """Deriva la clave Fernet usada por el ETL."""
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        clave_texto.encode("utf-8"),
        salt_texto.encode("utf-8"),
        200_000,
        dklen=32,
    )
    return Fernet(base64.urlsafe_b64encode(dk))
