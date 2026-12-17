# Dashboard local del censo

Abre `dashboard.html` directamente en una versión reciente de Chrome o Edge. No necesita instalar
paquetes ni iniciar un servidor. La capa de OpenStreetMap sí requiere conexión a internet.

1. Pulsa **Elegir carpeta zona_publica** y selecciona la carpeta `zona_publica` con los seis CSV.
2. O pulsa **Elegir Excel (.xlsx)** y carga un libro con las hojas `hogares`, `familias` y
   `personas` (no importa si los nombres están en mayúsculas).
3. Usa los filtros para explorar los indicadores, ingresos, empleo, seguridad, medios de vida,
   apoyos y ubicaciones agregadas.

La marca **Última actualización** muestra la fecha `fecha_envio` más reciente de la hoja `Hogares`.
Si el campo no está disponible o no tiene fechas válidas, el dashboard lo indica.

Los archivos se procesan localmente y no se envían a ningún servidor. Para incluir `trab_otro` y
los detalles adicionales de apoyos en los datos públicos, vuelve a generar los CSV con el ETL y
actualiza el Excel consolidado. Si un archivo antiguo no contiene alguna de esas columnas, el
dashboard lo indicará en el gráfico correspondiente.

El mapa usa la vista incrustada oficial de OpenStreetMap y envía al servicio el área aproximada
mostrada, no el archivo de datos. El reporte no incluye `pueblo_indigena` ni `org_base_cual`.
No selecciones archivos de `zona_restringida` ni de `zona_restringida_desencriptada`.
