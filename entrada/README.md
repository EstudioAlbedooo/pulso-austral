# entrada/

Aquí va una carpeta por semana con tus productos ya procesados (ACOLITE + calibración).

```
entrada/
  2026-S51/            año y semana ISO
    sitios.xlsx        copia de plantillas/sitios_plantilla.xlsx, rellenada
    fu.tif             o fu_beagle.tif, fu_coloane.tif… (uno por polígono)
    secchi.tif
    chla.tif
    cdom.tif
    tsm.tif
    fan.tif
```

- Los GeoTIFF pueden venir en el UTM de la tesela Sentinel-2 / ACOLITE; el robot los reproyecta.
- Píxeles sin dato (nube, tierra, hielo) como NoData o NaN.
- Si una semana no hay escena útil, no subas nada: la web muestra el ciclo anterior con un aviso.
- Las carpetas que empiezan con `_` se ignoran (sirven para pruebas).
