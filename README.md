# censo-emergencia-etl

## Configuración

En `settings.json`, `modo_edad_personas` define el detalle de edad exportado en `personas.csv`:

- `"rangos"` (predeterminado): genera `rango_edad` con tramos humanitarios.
- `"exacta"`: genera `edad` con el valor exacto recibido de Kobo.

Los dos modos son excluyentes. El UID del formulario puede configurarse como `asset_uuid` o `asset_uid`.
Los campos `enc_nombre` y `enc_celular` se incluyen en `personas_pii.csv.enc`, junto a los datos personales.

## Desencriptar archivos PII

Los archivos `.csv.enc` de `dir_zona1_pii` se pueden desencriptar con `desencriptar_pii.py`.
Por defecto, usa `settings.json`, procesa todos los `.csv.enc` del directorio configurado
y guarda los CSV en un directorio separado con el sufijo `_desencriptada`.

```powershell
python desencriptar_pii.py --help
python desencriptar_pii.py
python desencriptar_pii.py --settings settings.json --input-dir zona_restringida --output-dir zona_restringida_clara --files personas_pii.csv.enc
```

La ayuda también está disponible con `-h` o `--ayuda`. Se pueden pasar `--input-dir`,
`--output-dir`, `--settings` y `--files` según se necesite.
Si el destino ya existe, el script se detiene; use `--overwrite` solo si desea reemplazarlo.
Los CSV desencriptados contienen datos personales en texto claro y deben mantenerse en una ubicación
con acceso restringido. Los CSV anonimizados de zona 2 ya se guardan sin cifrar y no requieren
desencriptado.

Los CSV se escriben como UTF-8 con BOM (`utf-8-sig`) para que Excel en Windows interprete
correctamente caracteres como `ñ` y tildes. Si Excel muestra `####` en una fecha, amplíe el ancho
de esa columna; no es un problema de codificación.

## Consolidar bases públicas

`combinar_bases_publicas.py` reúne los archivos `hogares_*.csv`, `familias_*.csv` y
`personas_*.csv` de `zona_publica` en un solo archivo SQLite o Excel. Concatena las partes de
cada entidad en tablas u hojas separadas (`hogares`, `familias` y `personas`) y conserva sus
claves para análisis relacional; no aplana las tablas ni duplica hogares por cada persona.

```powershell
python combinar_bases_publicas.py --help
python combinar_bases_publicas.py
python combinar_bases_publicas.py --format sqlite
python combinar_bases_publicas.py --format excel
```

SQLite es el formato predeterminado y genera `zona_publica/analisis_publica.sqlite3`;
`--format excel` o `--formato excel` genera `zona_publica/analisis_publica.xlsx` con tres hojas.
También se puede elegir la ubicación con `--output`. Si la salida ya existe, se debe indicar
`--overwrite` para reemplazarla. Los CSV de entrada deben compartir encabezados dentro de cada
entidad; sus valores se conservan como texto. Instale las dependencias con
`python -m pip install -r requirements.txt`.