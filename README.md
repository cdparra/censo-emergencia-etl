# censo-emergencia-etl

## Configuración

En `settings.json`, `modo_edad_personas` define el detalle de edad exportado en `personas.csv`:

- `"rangos"` (predeterminado): genera `rango_edad` con tramos humanitarios.
- `"exacta"`: genera `edad` con el valor exacto recibido de Kobo.

Los dos modos son excluyentes. El UID del formulario puede configurarse como `asset_uuid` o `asset_uid`.
Los campos `enc_nombre` y `enc_celular` se incluyen en `personas_pii.csv.enc`, junto a los datos personales.