# Métodos de cálculo (robot/parametros.py)

Todos los valores de la planilla son la **mediana de los píxeles de agua válidos** dentro del polígono de cada lugar. Si en la semana hay varias escenas, para cada lugar se usa la que tiene más píxeles válidos.

| Variable | Método | Estado |
| --- | --- | --- |
| Forel-Ule | Ángulo de matiz desde Rrs (443, 492, 560, 665, 704 nm) con los coeficientes MSI de [van der Woerd y Wernand (2018)](https://doi.org/10.3390/rs10020180), tal como los distribuye ACOLITE. Si ACOLITE ya exporta `hue_angle`, se usa ese. La clase FU es la de ángulo más cercano entre los 21 centros de Novoa et al. (2013), tabla 1 de [Wang et al. (2021)](https://pmc.ncbi.nlm.nih.gov/articles/PMC7835379/). | Estándar |
| Transparencia (Secchi) | `p3qaa_zSD` de ACOLITE si existe; si no, Lee et al. (2015): Zsd = 1/(2.5·Kd_tr) · ln(\|0.14 − rrs_tr\| / 0.013), con Kd de QAA v6 en la banda visible de menor Kd. Luego tu ajuste lineal (`calibracion.json`). | Estándar + tu calibración |
| Clorofila-a | Producto de ACOLITE elegido en `calibracion.json` (por defecto `chl_re_mishra`) + tu ajuste lineal con muestras de terreno. | Requiere tu calibración |
| CDOM | a_cdom(440) = a · (Rrs[b1]/Rrs[b2])^b. Coeficientes vacíos: no se calcula hasta que los definas. | Pendiente |
| Temperatura (TSM) | Sentinel-2 no tiene banda térmica. Se lee de un GeoTIFF externo (`--tsm`), por ejemplo Landsat, MODIS o un producto GHRSST. | Pendiente de fuente |
| Floración algal nociva | p = 100 / (1 + e^−(b0 + b1·ln Chl-a + b2·TSM)). Modelo provisional; coeficientes vacíos hasta que definas el modelo con tus registros. | Pendiente |

## Ajustes de ACOLITE recomendados

```
l2w_parameters=Rrs_*,hue_angle,qaa_v6_Kd_*,chl_re_mishra,chl_oc3
l2w_export_geotiff=True
s2_target_res=60
limit=<sur>,<oeste>,<norte>,<este>   # recorta a cada zona: archivos más livianos
```
