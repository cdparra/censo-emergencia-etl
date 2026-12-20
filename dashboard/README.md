# Dashboard local del censo

Abre `dashboard.html` directamente en una versión reciente de Chrome o Edge. No necesita instalar
paquetes ni iniciar un servidor. El mapa base requiere conexión a internet.

1. Pulsa **Elegir carpeta zona_publica** y selecciona la carpeta pública. Se admiten los tríos
   numerados de CSV (`hogares_01.csv`, `familias_01.csv`, `personas_01.csv`, etc.) o los tres
   consolidados (`hogares.csv`, `familias.csv` y `personas.csv`). Puede haber cualquier cantidad
   de tríos; todos deben compartir los mismos sufijos y encabezados. Si hay CSV consolidados,
   deben estar los tres; el dashboard no mezcla conjuntos incompletos con otros CSV. El modo
   `--desvincular-publicos` escribe un conjunto consolidado en `desvinculados`.
2. O pulsa **Elegir Excel (.xlsx)** y carga un libro con las hojas `hogares`, `familias` y
   `personas` (no importa si los nombres están en mayúsculas).
3. Usa los filtros para explorar los indicadores, ingresos, empleo, seguridad, medios de vida,
   apoyos y ubicaciones de hogares.

La marca **Última actualización** muestra la fecha `fecha_envio` más reciente de la hoja `Hogares`.
Si el campo no está disponible o no tiene fechas válidas, el dashboard lo indica.

En los resúmenes de ingresos por familia y hogar se suman montos representativos de cada integrante
(i1=500.000, i2=1.500.000, i3=2.500.000, i4=4.000.000 e i5=5.000.000 Gs como mínimo) y cada
entidad se clasifica una sola vez. `sin_ingresos` cuenta como 0; NR y datos faltantes se excluyen
cuando hay otros montos. Si no hay montos, se usa «No quiso responder» si todos respondieron NR y
«Sin dato» en los demás casos. Así, cada total coincide con las familias u hogares incluidos en
los filtros.

Los archivos se procesan localmente y no se envían a ningún servidor. Para incluir `trab_otro` y
los detalles adicionales de apoyos en los datos públicos, vuelve a generar los CSV con el ETL y
actualiza el Excel consolidado. Si un archivo antiguo no contiene alguna de esas columnas, el
dashboard lo indicará en el gráfico correspondiente.

El mapa usa Leaflet y teselas públicas de Esri World Street Map, sin requerir una clave de API.
El selector permite ver un punto individual por cada hogar con coordenadas válidas de
`bg_location` o `start_geopoint`; las opciones que no existen en los datos se deshabilitan.
Puntos con coordenadas idénticas pueden superponerse. Puedes arrastrar, acercar y alejar. Requiere
conexión a internet para cargar Leaflet y el mapa base. El reporte no incluye
`pueblo_indigena` ni `org_base_cual`. No selecciones archivos de `zona_restringida` ni de
`zona_restringida_desencriptada`.

## Supervisión de submissions Kobo

Ejecuta `iniciar_supervision.bat` para iniciar la interfaz con el modo **Servidor local Python**.
El servicio lee `settings.json`, consulta Kobo desde el equipo y no requiere CORS. Solo escucha en
`127.0.0.1`, y no envía el token al navegador.
Los submissions se presentan en una tabla con una fila por envío; los números de vivienda aparecen
en una columna, sin necesidad de desplegar detalles.

En la lista **Conexión a Kobo** también puedes elegir **HTML standalone**. Abre `supervision.html`
directamente y selecciona `settings.json`; este modo consulta desde JavaScript, requiere que Kobo
permita CORS y mantiene el token en la memoria del navegador. Si CORS no está disponible, utiliza el
modo Python. El navegador no puede leer por sí solo el archivo junto al HTML, por eso se selecciona
manualmente en standalone.

El mapeo de campos de supervisión está en `FORM_SCHEMAS` en `supervision.html`, en el mismo orden que
`asset_uuid`. Para el modo Python, este se apoya en `datos_a_descargar.json`.
