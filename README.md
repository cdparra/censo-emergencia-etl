# censo-emergencia-etl

## Configuración

En `settings.json`, `modo_edad_personas` define el detalle de edad exportado en `personas.csv`:

- `"rangos"` (predeterminado): genera `rango_edad` con tramos humanitarios.
- `"exacta"`: genera `edad` con el valor exacto recibido de Kobo.

Los dos modos son excluyentes. El UID del formulario puede configurarse como `asset_uuid` o `asset_uid`.
Los campos `enc_nombre` y `enc_celular` se incluyen en `personas_pii.csv.enc`, junto a los datos personales.

## Generar claves públicas desvinculadas

Ejecute `python censo-emergencia-etl.py --desvincular-publicos` para que las columnas `hh_key`,
`fam_key` y `person_key` de los CSV públicos usen claves aleatorias independientes de las claves
incluidas en los CSV PII cifrados. Las claves públicas permiten relacionar localmente hogares,
familias y personas entre sus tablas; el mapeo se mantiene solo en memoria durante esa ejecución
y nunca se guarda. Cada nueva ejecución genera claves diferentes. Sin esta opción, se conserva
el comportamiento anterior con las claves HMAC.

Para no mezclar esos archivos con CSV anteriores, este modo escribe un conjunto nuevo de tres
archivos (`hogares.csv`, `familias.csv`, `personas.csv`) en `dir_zona2_anon/desvinculados`.
Los archivos de la carpeta pública original quedan intactos; para compartir o configurar Power
Query en este modo, use solamente esa subcarpeta.

El lanzador web `iniciar_flujo_local.bat` activa este modo automáticamente antes de consolidar el
Excel. Esto evita el vínculo directo entre las zonas por identificador, pero no descarta posibles
riesgos de reidentificación por otros atributos de los datos.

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

`combinar_bases_publicas.py` reúne los archivos consolidados (`hogares.csv`, `familias.csv` y
`personas.csv`) o los archivos por partes (`hogares_*.csv`, `familias_*.csv` y `personas_*.csv`)
de la carpeta de entrada en un solo archivo SQLite o Excel. Si existen los tres archivos
consolidados, se usan en lugar de las partes; no se mezclan ambos formatos ni se aceptan conjuntos
consolidados incompletos. Las entidades se conservan en tablas u hojas separadas; no se aplana la
información ni se duplican hogares por cada persona.

```powershell
python combinar_bases_publicas.py --help
python combinar_bases_publicas.py
python combinar_bases_publicas.py --format sqlite
python combinar_bases_publicas.py --format excel
```

SQLite es el formato predeterminado y genera `zona_publica/analisis_publica.sqlite3`;
`--format excel` o `--formato excel` genera `zona_publica/analisis_publica.xlsx` con tres hojas.
Para consolidar el modo desvinculado, ejecute
`python combinar_bases_publicas.py --input-dir zona_publica/desvinculados --format excel`.
También se puede elegir la ubicación con `--output`. Si la salida ya existe, se debe indicar
`--overwrite` para reemplazarla. Los CSV de entrada deben compartir encabezados dentro de cada
entidad; sus valores se conservan como texto. Instale las dependencias con
`python -m pip install -r requirements.txt`.

## Dashboard local

Abre `dashboard/dashboard.html` directamente en Chrome o Edge, sin servidor. Carga la carpeta
`zona_publica` o el Excel consolidado con las hojas `hogares`, `familias` y `personas`.
OpenStreetMap requiere conexión; los datos del censo se procesan localmente.

El ETL incluye `trab_otro` y las respuestas de detalle de medios de vida y apoyos en las tablas
públicas para alimentar los gráficos. `pueblo_indigena` y `org_base_cual` permanecen en la zona
privada y no se incluyen en el reporte. Regenera los CSV/Excel públicos después de actualizar los
datos para ver las columnas nuevas.

## Power Query en Excel

El endpoint anónimo de Kobo puede devolver respuestas con datos personales. Por eso, el libro
compartido no consulta Kobo ni contiene el token o `secret_salt`: el ETL de Python sigue siendo
el límite de confianza y cifra los archivos privados con la configuración de `settings.json`.
El ETL conserva las claves HMAC históricas por defecto, o genera claves aleatorias solo para
relacionar las tablas públicas cuando se ejecuta con `--desvincular-publicos`.

El origen se configura en `PowerQuery/ConfiguracionFuentes.m`, mediante `Fuente`: `"Google Drive"`,
`"SharePoint"` o `"Local"`. Se consultan exclusivamente CSV anonimizados; no publique
`zona_restringida` ni los archivos privados.

- **Google Drive**: comparta solo los CSV anonimizados con permiso “Cualquier persona con el
  enlace”. Reemplace los IDs de ejemplo y, si el enlace contiene `resourcekey=`, copie ese valor
  también. En un enlace como `https://drive.google.com/file/d/ID_DEL_ARCHIVO/view`, el ID está
  entre `/d/` y `/view`. Agregue cada parte `_01`, `_02`, etc. a la lista correspondiente.
- **SharePoint**: configure `UrlSitio` y `RutaCarpeta` con la URL del sitio y la ruta exacta de
  la carpeta.
- **Local**: configure `RutaCarpeta` con la ruta local completa que contiene los CSV.

En Excel, cree consultas en blanco desde
**Datos > Obtener datos > Desde otras fuentes > Consulta en blanco** y pegue el contenido de los
archivos de `PowerQuery` en el Editor avanzado, creando estas consultas con estos nombres:

1. `ConfiguracionFuentes`: pegue `PowerQuery/ConfiguracionFuentes.m`.
2. `fxTablaPublica`: pegue `PowerQuery/fxTablaPublica.m`.
3. `Hogares`, `Familias` y `Personas`: pegue el archivo `.m` correspondiente a cada consulta.

Al actualizar, use credenciales anónimas para los archivos públicos de Google Drive y la cuenta
organizacional para SharePoint. La opción local usa la carpeta configurada en cada equipo. Las
consultas prefieren el CSV consolidado (`hogares.csv`) si existe; de lo contrario combinan los
CSV por partes. Comprueban que los encabezados coincidan y cargan cada entidad en una tabla
separada. El libro no contiene secretos de Kobo.

### Excel sin claves de vinculación

Para crear un libro de difusión que no contenga las claves explícitas que permiten relacionar las
tablas públicas con los registros PII cifrados, use las consultas de `PowerQuerySinVinculos` en
lugar de las consultas `Hogares`, `Familias` y `Personas` estándar. Mantenga las consultas
`ConfiguracionFuentes` y `fxTablaPublica` de `PowerQuery` y agregue `fxTablaPublicaSinVinculos`
desde su carpeta. Las consultas de salida eliminan y validan `hh_key`, `fam_key` y `person_key`.

En un libro nuevo, cargue solamente las salidas `Hogares`, `Familias` y `Personas` de
`PowerQuerySinVinculos`; no cargue también las consultas estándar, ya que conservan las claves
para el análisis relacional. Esto elimina vínculos directos por clave, pero no sustituye una
revisión de riesgo de reidentificación por atributos o combinaciones de datos antes de compartir
el libro.

## Ejecutar el flujo desde una interfaz web local

En Windows, inicie `iniciar_flujo_local.bat`. Abre una interfaz en el navegador y un servicio
ligado exclusivamente a `127.0.0.1`; mantenga abierta su ventana de terminal. El botón de flujo
completo ejecuta el ETL configurado en `settings.json` y, si termina correctamente, combina los
CSV anonimizados en `censo_datos_publicos_unificados.xlsx`. El Excel existente solo se reemplaza
después de confirmarlo en el navegador.

Este flujo usa `combinar_bases_publicas.py` para crear el libro; no ejecuta Power Query, que
requiere Excel Desktop. El servicio solo ofrece las páginas locales y acciones predefinidas, no
acepta comandos ni rutas desde el navegador. El dashboard separado puede seguir abriéndose
directamente como archivo local.