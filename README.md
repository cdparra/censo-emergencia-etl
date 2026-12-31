# censo-emergencia-etl

## Configuración

En `settings.json`, `asset_uuid` es una lista ordenada con los UUID de los formularios Kobo. El
ETL descarga cada UUID y usa su posición para numerar los archivos (`_01`, `_02`, etc.). Los
campos `households_filename`, `families_filename` y `people_filename` son nombres base, sin
sufijo numérico ni extensión. `modo_edad_personas` define el detalle de edad exportado:

- `"rangos"` (predeterminado): genera `rango_edad` con tramos humanitarios.
- `"exacta"`: genera `edad` con el valor exacto recibido de Kobo.

Los dos modos son excluyentes. `asset_uid` todavía se acepta como alternativa antigua de un solo
UUID. Los campos personales se guardan en la zona PII cifrada.

## Configuración de campos del formulario

`datos_a_descargar.json` contiene las definiciones de `hh_pii`, `hh_anon`, `fam_pii`, `fam_anon`,
`per_pii` y `per_anon`. Cada propiedad de esas tablas es una columna de salida y su valor indica
el nombre del campo de Kobo. El objeto `schema` define la estructura compartida; `asset_overrides`,
cuando se usa, sigue el orden de `asset_uuid` para cambiar nombres de grupos o campos que difieren
entre versiones. Los overrides se combinan con el esquema base.
Si el campo del segundo formulario difiere, conserve la columna de salida y cambie su fuente;
use `{}` en una posición sin cambios. Los overrides vacíos al final de la lista son opcionales.

Por ejemplo, para mapear una columna pública `albergue` a un campo distinto en el segundo
formulario, agregue `"tables": {"hh_anon": {"albergue": "nombre_del_campo_v2"}}` al segundo
elemento de `asset_overrides`. Las referencias `$hh_key`, `$fam_key` y `$person_key` (y sus
variantes públicas) reservan los identificadores relacionales generados por el ETL. Los objetos
de campo permiten configurar campos alternativos, el registro de origen (`household`, `family` o
`person`), valores de respaldo, condiciones y la fecha de envío; vea las definiciones iniciales
como referencia.

El ETL acepta `--settings` y `--data-config` para seleccionar archivos de configuración alternativos.
Los CSV públicos se consolidan entre todos los formularios en tres archivos (`hogares.csv`,
`familias.csv` y `personas.csv`). Los archivos PII también se consolidan y cifran en
`hogares_pii.csv.enc`, `familias_pii.csv.enc` y `personas_pii.csv.enc`. Al completar una ejecución,
el ETL elimina los archivos PII numerados anteriores que coincidan con los nombres configurados.

## Generar claves públicas desvinculadas

Ejecute `python censo-emergencia-etl.py --desvincular-publicos` para que las columnas `hh_key`,
`fam_key` y `person_key` de los CSV públicos usen claves aleatorias independientes de las claves
incluidas en los CSV PII cifrados. Las claves públicas permiten relacionar localmente hogares,
familias y personas entre sus tablas; el mapeo se mantiene solo en memoria durante esa ejecución
y nunca se guarda. Cada nueva ejecución genera claves diferentes. Sin esta opción, se conserva
el comportamiento anterior con las claves HMAC.

Este modo escribe un conjunto de tres archivos (`hogares.csv`, `familias.csv`, `personas.csv`) en
`dir_zona2_anon/desvinculados`. Los archivos de la carpeta pública original quedan intactos; para
compartir o configurar Power Query en este modo, use solamente esa subcarpeta.

En el flujo local, la opción **Desvincular los identificadores públicos** está activada por defecto.
Al desactivarla, los CSV públicos conservan las claves vinculadas a la zona restringida. Esto evita
el vínculo directo por identificador, pero no descarta posibles riesgos de reidentificación por
otros atributos de los datos.

## Flujo local paso a paso

Ejecute `iniciar_flujo_local.bat` y use la página local para realizar las operaciones:

1. **Descarga y cifrado** ejecuta el ETL de Kobo. Los CSV personales se guardan cifrados. El checkbox
   controla si los identificadores públicos quedan desvinculados; por defecto está activado.
2. **Copia a Google Drive** sube o actualiza únicamente los CSV públicos en la carpeta indicada por
   `google_drive_folder_id` en `settings.json`. No se cambian permisos ni se publica la carpeta.
   Reemplaza el valor de ejemplo por el ID de la carpeta de Drive (el segmento final de la URL).
   En la primera copia, se necesita configurar la API de Google Drive y un cliente OAuth de tipo
   **Aplicación de escritorio**. Descargue el JSON del cliente y guárdelo como
   `google_oauth_client.json` en la raíz del proyecto. La primera autorización abre el navegador y
   crea `google_drive_token.json` localmente; ambos archivos están excluidos de Git. La autorización
   usa el permiso amplio de Drive necesario para agregar y actualizar archivos en una carpeta
   existente por ID; considera autorizar una cuenta dedicada a este flujo.
3. **Consolidación en Excel** crea `censo_datos_publicos_unificados.xlsx` con consultas Power Query
   cargadas en hojas separadas. Requiere Microsoft Excel de escritorio en Windows y las dependencias
   del proyecto (`python -m pip install -r requirements.txt`). Las consultas se actualizan desde
   los CSV de la carpeta local del ETL; no requieren una URL pública de Drive. Si el libro existe,
   se pide confirmación antes de reemplazarlo.
4. **Copia del Excel a Google Drive** actualiza `censo_datos_publicos_unificados.xlsx` en la misma
   carpeta de Drive usada para los CSV.
5. **Paquete de despliegue** genera un ZIP de la aplicación con el código, las interfaces, las
   dependencias y `settings.json.sample`. No incluye CSV/Excel del censo, `settings.json`, archivos
   OAuth, tokens ni datos restringidos. En otra computadora, instala Python y los requisitos, copia
   `settings.json.sample` a `settings.json`, configura sus credenciales locales y ejecuta
   `iniciar_flujo_local.bat`.
6. **Dashboard** abre la página local y carga el libro generado. También se puede abrir
   `dashboard/dashboard.html` directamente y seleccionar los datos manualmente.
7. **Reporte NNA** genera `reporte_nna.xlsx` con las hojas Resumen, NNA por albergue,
   Familias con NNA y Qué hacer. Incluye conteos agregados, no nombres, CI ni identificadores.
   Los desgloses identifican cada refugio con `name` y `label` del catálogo local
   `refugios_unificados.json` (o `refugios_unificado.json`), sus coordenadas y el enlace al mapa.
   Los nombres alternativos de `refugios_otros.json` se suman al refugio oficial indicado.

El dashboard y el reporte NNA quedan disponibles inmediatamente después de crear el Excel
unificado, sin esperar la copia a Drive ni el paquete de despliegue. El reporte se genera desde los
CSV públicos locales y se puede volver a generar para actualizarlo.

El servicio solo escucha en `127.0.0.1`. En modo vinculado, la página advierte antes de enviar CSV a
Drive, porque sus identificadores permiten relacionarlos con datos restringidos. No guarde el
cliente OAuth ni el token de acceso en el repositorio ni los comparta.

## Supervisión local de submissions

Ejecute `iniciar_supervision.bat` para abrir la interfaz en modo **Servidor local Python**. Este modo
consulta Kobo desde Python usando las credenciales de `settings.json` y no depende de CORS. El servicio
solo escucha en `127.0.0.1`; el token no se entrega al navegador.

Busque por nombre o teléfono, o seleccione un albergue. Los resultados se muestran en una tabla con
fecha de envío, encuestador, teléfono, albergue, número(s) de vivienda y formulario.
El botón **Actualizar Kobo** vuelve a descargar los datos; la caché local dura cinco minutos.

La interfaz también ofrece **HTML standalone**, que consulta Kobo directamente desde JavaScript.
Para usarlo, abra `dashboard/supervision.html`, seleccione `settings.json` y asegúrese de que Kobo
permita CORS para el origen de la página y el encabezado `Authorization`. Si CORS no está habilitado,
use el modo Python. En el modo standalone, el token queda en memoria del navegador mientras la página
está abierta; úselo únicamente en una computadora confiable.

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
El mapa base requiere conexión; los datos del censo se procesan localmente.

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

## Paquete de despliegue local

El botón **Generar ZIP de despliegue** crea `distribucion_local/censo_local_despliegue.zip`.
El paquete contiene solo los archivos de aplicación incluidos en la lista de despliegue; no incluye
datos generados ni credenciales locales. Descárgalo desde la interfaz, extráelo en otra computadora
Windows, configura `settings.json` a partir de `settings.json.sample` y guarda allí las credenciales
OAuth de esa computadora. Instala Python, Microsoft Excel de escritorio (para crear/refrescar el
libro) y las dependencias con `py -3 -m pip install -r requirements.txt`, y luego inicia
`iniciar_flujo_local.bat`.