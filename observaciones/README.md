# observaciones/

Observaciones ciudadanas del color del agua que llegan desde la página
[/observa](https://pulso-estudioalbedo.netlify.app/observa) (la del QR de la tarjeta).

## Cómo funciona

1. Cada observación llega a **Netlify → Forms → observacion-fu**, con la foto, el nombre,
   el correo y el comentario. Eso nunca sale de Netlify.
2. **Cada lunes a las 08:00** el robot (`robot/observaciones.py`, Actions → *Observaciones ciudadanas*)
   descarga las nuevas, revisa cada una y abre un pull request **«Observaciones ciudadanas por revisar»**.
   Las que tienen alguna alerta vienen marcadas con `publicar = no`:
   - fuera de Magallanes y la península antártica
   - más de 2 km tierra adentro (¿lago o error de GPS?)
   - de noche o con el sol muy bajo
   - sin foto, sin número o sin coordenadas
   - posible duplicado (mismo FU, a menos de 150 m y 45 min de otra)
   - la foto parece de un color muy distinto (5 clases FU o más; estimación orientativa)
3. Revisas la tabla del pull request (y las fotos en Netlify). Si quieres cambiar alguna
   decisión, edita `revision.csv` dentro del pull request. Luego presionas **Merge**.
4. El robot pasa las aprobadas a `publicadas.csv`, las demás a `descartadas.csv`, y rearma
   `sitio/observaciones.json`. La página lee ese archivo desde GitHub, así que aparecen en el
   mapa unos minutos después del Merge.

Para revisar antes del lunes: Actions → *Observaciones ciudadanas* → **Run workflow**.

## Qué es público

El repositorio es público. Aquí solo se guardan el identificador de Netlify, la fecha y hora,
el número FU, las coordenadas redondeadas a 3 decimales (unos 100 m), el origen de la
ubicación y las alertas. En el mapa se muestran solo la fecha, el número FU y el punto.

| Archivo | Qué hay |
| --- | --- |
| `revision.csv` | Las observaciones del pull request abierto (vacío el resto del tiempo). |
| `publicadas.csv` | Las que aprobaste: lo único que alimenta el mapa. |
| `descartadas.csv` | Solo el identificador y la fecha de revisión, para no volver a mostrarlas. |

## Configuración (una vez)

1. En Netlify: tu avatar → **User settings → Applications → Personal access tokens → New access token**.
   Ponle un nombre (por ejemplo «robot pulso austral»), elige una expiración y copia el token.
2. En GitHub: este repositorio → **Settings → Secrets and variables → Actions → New repository secret**.
   Nombre `NETLIFY_AUTH_TOKEN`, valor el token. Guardar.
3. Este repositorio → **Settings → Actions → General → Workflow permissions**: activar
   **Allow GitHub Actions to create and approve pull requests**.
