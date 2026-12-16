# Pulso Austral

Plataforma de Estudio Albedo sobre la calidad del agua en Magallanes y la península antártica.

| Carpeta | Qué hay |
| --- | --- |
| `sitio/` | La página web que publica Netlify. El robot actualiza `datos.json` y los PNG. |
| `entrada/` | Tus datos semanales: `sitios.xlsx` + un GeoTIFF por variable. Ver `entrada/README.md`. |
| `plantillas/` | `sitios_plantilla.xlsx`, la planilla para rellenar cada semana. |
| `robot/` | `construir.py`: revisa los datos y genera los mapas. Corre solo en GitHub Actions. |
| `observaciones/` | Observaciones ciudadanas de la página /observa: revisión semanal con pull request. Ver `observaciones/README.md`. |

## Dos formas de preparar una semana

- **A. Desde ACOLITE (recomendado):** en tu computador, `python robot/parametros.py --semana 2026-S51 --acolite /ruta/salida_acolite` calcula FU, Secchi, Chl-a y el resto, y deja `entrada/2026-S51/` lista (planilla + recortes). También puedes subir los GeoTIFF de ACOLITE a `entrada/2026-S51/acolite/` y el robot lo hace en GitHub (archivos de menos de 25 MB cada uno). Métodos en `robot/METODOS.md`; calibración en `robot/calibracion.json`; polígonos en `entrada/poligonos.geojson`.
- **B. A mano:** rellenas `plantillas/sitios_plantilla.xlsx` y subes tus propios GeoTIFF.

## Publicar una semana

1. Copia `plantillas/sitios_plantilla.xlsx` como `sitios.xlsx` y rellénala.
2. En GitHub: `entrada/` → **Add file → Upload files** → arrastra la carpeta `2026-S51` con `sitios.xlsx` y los GeoTIFF.
3. Abajo elige **Create a new branch… and start a pull request** → **Propose changes** → **Create pull request**.
4. Espera 2–3 minutos: el robot revisa y genera los mapas (pestaña *Checks*). Netlify deja un enlace de vista previa en la conversación.
5. Si se ve bien, **Merge pull request**: la página real se actualiza en un minuto.

Si el robot encuentra un problema, el check sale en rojo y el detalle (archivo y fila) aparece en el resumen.

## Probar en tu computador

```
pip install -r robot/requirements.txt
python robot/construir.py --solo-revisar
```
