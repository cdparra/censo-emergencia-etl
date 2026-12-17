# Dashboard local del censo

Abre `index.html` directamente en una versión reciente de Chrome o Edge. No necesita instalar
paquetes ni iniciar un servidor. La capa de OpenStreetMap sí requiere conexión a internet.

1. Pulsa **Elegir carpeta zona_publica** y selecciona la carpeta `zona_publica` del proyecto;
   también puedes cargar un archivo `.xlsx` con las hojas `hogares`, `familias` y `personas`.
   Si el navegador no ofrece selección de carpetas, pulsa **Elegir 6 CSV** y selecciona
   `hogares_01.csv`, `hogares_02.csv`, `familias_01.csv`, `familias_02.csv`,
   `personas_01.csv` y `personas_02.csv`.
2. Usa los filtros para explorar los indicadores, distribuciones, necesidades y ubicaciones
   agregadas.

El navegador solicita permiso para leer los archivos que selecciones. Los CSV públicos se
procesan localmente y no se envían a ningún servidor. El Excel se lee en el navegador; sus hojas
deben conservar las columnas del conjunto público. El mapa usa la vista incrustada oficial de
OpenStreetMap para que las teselas las cargue el propio sitio y evitar bloqueos de uso desde
`file://`. OpenStreetMap recibe el área aproximada mostrada, pero no los archivos de datos. No
selecciones archivos de `zona_restringida` ni de `zona_restringida_desencriptada`.
