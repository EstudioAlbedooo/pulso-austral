"""Robot de Pulso Austral.

Lee las carpetas semanales de entrada/ (sitios.xlsx + GeoTIFF por variable),
revisa que los datos estén completos y en rango, y genera lo que la web usa:

  sitio/datos.json          valores por lugar (6 últimas semanas de Forel-Ule y Secchi,
                            última semana del resto de variables)
  sitio/<variable>-<semana>.png   capas de color para el mapa

Uso:  python robot/construir.py            (desde la raíz del repositorio)
      python robot/construir.py --solo-revisar

Si encuentra errores, escribe robot/informe.md, no toca sitio/ y termina con código 1.
Las carpetas que empiezan con "_" (por ejemplo entrada/_ejemplo) se ignoran.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import re
import sys
from pathlib import Path

import numpy as np
from openpyxl import load_workbook
from PIL import Image

RAIZ = Path(__file__).resolve().parent.parent
ENTRADA = RAIZ / "entrada"
SITIO = RAIZ / "sitio"
INFORME = RAIZ / "robot" / "informe.md"

SEMANAS_VISIBLES = 6
# Esquinas del mapa, iguales a las del demo (oeste, este, norte, sur)
OESTE, ESTE, NORTE, SUR = -76.5, -53.5, -51.2, -65.4
ANCHO_PNG = 3000  # píxeles; unos 500 m por píxel en Magallanes

LUGARES = {
    "beagle": ("Onashaga (canal Beagle)", -68.30, -54.87),
    "coloane": ("Parque Marino Francisco Coloane", -71.80, -53.83),
    "froward": ("Cabo Froward", -71.30, -53.92),
    "almirantazgo": ("Seno Almirantazgo", -69.30, -54.42),
    "estrecho": ("Estrecho de Magallanes", -70.75, -53.35),
    "puntaarenas": ("Punta Arenas", -70.77, -53.23),
    "ultima": ("Seno Última Esperanza", -72.75, -51.85),
    "fildes": ("Bahía Fildes", -58.96, -62.20),
    "paraiso": ("Bahía Paraíso", -62.88, -64.86),
}

# columna de sitios.xlsx -> (clave en datos.json, mínimo, máximo, entero)
VARIABLES = {
    "fu": ("fu", 1, 21, True),
    "secchi_m": ("secchi", 0, 40, False),
    "chla_mg_m3": ("chla", 0, 100, False),
    "cdom_m1": ("cdom", 0, 10, False),
    "tsm_c": ("tsm", -2, 20, False),
    "fan_pct": ("fan", 0, 100, False),
}
OBLIGATORIAS = ["semana", "fecha_escena", "lugar", *VARIABLES]

FU_COLORES = ['#2158bc', '#316dc5', '#327cbb', '#4b80a0', '#568f96', '#6d9298', '#698c86',
              '#759e72', '#7ba654', '#7dae38', '#94b660', '#9bb86a', '#a5bc76', '#a4bc85',
              '#b2b996', '#b3b96f', '#a49d5d', '#9d8a3c', '#8f7c2f', '#847230', '#8a5f33']
# rampas iguales a las leyendas de la web: (valor mínimo, valor máximo, colores, escala log)
RAMPAS = {
    "secchi": (0, 20, ['#1c1d1f', '#6e7378', '#f4f4f2'], False),
    "chla": (0.05, 8, ['#f3f1c4', '#a7d06c', '#3d8a4a', '#0f3d2e'], True),
    "cdom": (0, 0.6, ['#eef0ee', '#c9a46a', '#6b4423'], False),
    "tsm": (-1.5, 11, ['#1f3b8f', '#5b8fd6', '#e8e4d8', '#e09a5b', '#a8321a'], False),
    "fan": (0, 100, ['#e4e6e6', '#e8b49a', '#c2401f', '#6e1c0b'], False),
}
SEMANA_RE = re.compile(r"^(\d{4})-S(\d{2})$")


class Errores(list):
    def agregar(self, donde: str, que: str) -> None:
        self.append(f"- **{donde}**: {que}")


# ---------------------------------------------------------------- lectura

def carpetas_semanales(errores: Errores) -> list[Path]:
    salida = []
    for c in sorted(p for p in ENTRADA.iterdir() if p.is_dir() and not p.name.startswith("_")):
        if not SEMANA_RE.match(c.name):
            errores.agregar(c.name, "el nombre de la carpeta debe ser AAAA-Snn, por ejemplo 2026-S51")
            continue
        salida.append(c)
    return salida


def leer_planilla(carpeta: Path, errores: Errores) -> dict | None:
    ruta = carpeta / "sitios.xlsx"
    donde = f"{carpeta.name}/sitios.xlsx"
    if not ruta.exists():
        errores.agregar(carpeta.name, "falta sitios.xlsx")
        return None
    libro = load_workbook(ruta, data_only=True)
    ws = libro["sitios"] if "sitios" in libro.sheetnames else None
    if ws is None:
        errores.agregar(donde, "no tiene una hoja llamada «sitios»")
        return None
    filas = list(ws.iter_rows(values_only=True))
    encabezado = [str(h).strip() if h is not None else "" for h in filas[0]]
    faltan = [c for c in OBLIGATORIAS if c not in encabezado]
    if faltan:
        errores.agregar(donde, "faltan columnas: " + ", ".join(faltan))
        return None
    col = {h: i for i, h in enumerate(encabezado)}
    lugares: dict[str, dict] = {}
    fechas = []
    for n, fila in enumerate(filas[2:], start=3):  # fila 2 = unidades
        if fila is None or all(v in (None, "") for v in fila):
            continue
        lugar = fila[col["lugar"]]
        if lugar in (None, ""):
            continue
        lugar = str(lugar).strip()
        if lugar not in LUGARES:
            errores.agregar(f"{donde}, fila {n}", f"lugar «{lugar}» no existe; usa: {', '.join(LUGARES)}")
            continue
        fecha = fila[col["fecha_escena"]]
        if isinstance(fecha, dt.datetime):
            fecha = fecha.date()
        if isinstance(fecha, str) and fecha.strip():
            try:
                fecha = dt.date.fromisoformat(fecha.strip())
            except ValueError:
                errores.agregar(f"{donde}, fila {n}", f"fecha_escena «{fecha}» no es AAAA-MM-DD")
                fecha = None
        if fecha:
            fechas.append(fecha)
        elif fechas:  # filas que copian la fecha de la primera con una fórmula
            fecha = fechas[0]
        valores = {}
        for columna, (clave, mn, mx, entero) in VARIABLES.items():
            v = fila[col[columna]]
            if v in (None, ""):
                valores[clave] = None
                continue
            try:
                v = float(v)
            except (TypeError, ValueError):
                errores.agregar(f"{donde}, fila {n}", f"{columna} = «{v}» no es un número")
                continue
            if not (mn <= v <= mx):
                errores.agregar(f"{donde}, fila {n}", f"{columna} = {v} fuera de rango ({mn} a {mx})")
                continue
            if entero and v != int(v):
                errores.agregar(f"{donde}, fila {n}", f"{columna} = {v} debe ser entero")
                continue
            valores[clave] = int(v) if entero else round(v, 3)
        nota = fila[col["notas"]] if "notas" in col else None
        valores["nota"] = str(nota).strip() if nota not in (None, "") else None
        valores["fecha"] = fecha.isoformat() if fecha else None
        lugares[lugar] = valores
    faltan_l = [k for k in LUGARES if k not in lugares]
    if faltan_l:
        errores.agregar(donde, "faltan filas para: " + ", ".join(faltan_l) + " (deja la fila con celdas vacías si no hay dato)")
    return {"semana": carpeta.name, "lugares": lugares, "fecha": max(fechas).isoformat() if fechas else None}


# ---------------------------------------------------------------- mapas

def merc_y(lat: float) -> float:
    return math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)) * 6378137.0


def merc_x(lon: float) -> float:
    return math.radians(lon) * 6378137.0


def lienzo():
    from rasterio.transform import from_bounds
    x0, x1, y0, y1 = merc_x(OESTE), merc_x(ESTE), merc_y(SUR), merc_y(NORTE)
    alto = round(ANCHO_PNG * (y1 - y0) / (x1 - x0))
    return from_bounds(x0, y0, x1, y1, ANCHO_PNG, alto), alto


def mosaico(archivos: list[Path], errores: Errores) -> np.ndarray | None:
    """Reproyecta uno o varios GeoTIFF (p. ej. un polígono cada uno) al lienzo del mapa."""
    import rasterio
    from rasterio.warp import Resampling, reproject

    transform, alto = lienzo()
    salida = np.full((alto, ANCHO_PNG), np.nan, dtype="float32")
    for ruta in archivos:
        try:
            with rasterio.open(ruta) as src:
                if src.crs is None:
                    errores.agregar(ruta.relative_to(ENTRADA).as_posix(), "el GeoTIFF no tiene sistema de coordenadas")
                    continue
                banda = src.read(1, masked=True).astype("float32").filled(np.nan)
                tmp = np.full_like(salida, np.nan)
                reproject(banda, tmp, src_transform=src.transform, src_crs=src.crs, src_nodata=np.nan,
                          dst_transform=transform, dst_crs="EPSG:3857", dst_nodata=np.nan,
                          resampling=Resampling.average)
                if np.all(np.isnan(tmp)):
                    errores.agregar(ruta.relative_to(ENTRADA).as_posix(), "no cae dentro de la región del mapa")
                    continue
                salida = np.where(np.isnan(tmp), salida, tmp)
        except Exception as e:  # archivo dañado o formato desconocido
            errores.agregar(ruta.relative_to(ENTRADA).as_posix(), f"no se pudo leer ({e.__class__.__name__}: {e})")
    return salida


def hex_rgb(h: str) -> tuple[int, int, int]:
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def colorear(var: str, a: np.ndarray) -> Image.Image:
    rgba = np.zeros(a.shape + (4,), dtype="uint8")
    ok = ~np.isnan(a)
    if var == "fu":
        tabla = np.array([hex_rgb(c) for c in FU_COLORES], dtype="uint8")
        idx = np.clip(np.rint(np.nan_to_num(a, nan=1)).astype(int), 1, 21) - 1
        rgba[..., :3] = tabla[idx]
    else:
        mn, mx, colores, log = RAMPAS[var]
        v = np.nan_to_num(a, nan=mn)
        t = (np.log(np.clip(v, mn, mx)) - math.log(mn)) / (math.log(mx) - math.log(mn)) if log else (np.clip(v, mn, mx) - mn) / (mx - mn)
        pos = np.linspace(0, 1, len(colores))
        rgb = np.array([hex_rgb(c) for c in colores], dtype="float32")
        for k in range(3):
            rgba[..., k] = np.interp(t, pos, rgb[:, k]).astype("uint8")
    rgba[..., 3] = np.where(ok, 255, 0)
    return Image.fromarray(rgba, "RGBA")


def tifs(carpeta: Path, var: str) -> list[Path]:
    return sorted(p for p in carpeta.iterdir() if p.suffix.lower() in (".tif", ".tiff")
                  and (p.stem.lower() == var or p.stem.lower().startswith(var + "_")))


# ---------------------------------------------------------------- principal

def main() -> int:
    solo_revisar = "--solo-revisar" in sys.argv
    errores = Errores()
    carpetas = carpetas_semanales(errores)
    if not carpetas:
        print("No hay semanas en entrada/ todavía: la web sigue mostrando el demo.")
        INFORME.write_text("Sin semanas en entrada/.\n", encoding="utf-8")
        return 0
    semanas = [s for s in (leer_planilla(c, errores) for c in carpetas[-SEMANAS_VISIBLES:]) if s]
    ultima = carpetas[-1]
    capas = {}
    avisos = []
    if semanas and not errores:
        for semana, carpeta in zip(semanas, carpetas[-SEMANAS_VISIBLES:]):
            nro = int(SEMANA_RE.match(carpeta.name).group(2))
            variables = ["fu"] if carpeta != ultima else ["fu", *RAMPAS]
            for var in variables:
                archivos = tifs(carpeta, var)
                if not archivos:
                    if carpeta == ultima:
                        avisos.append(f"- {carpeta.name}: sin mapa de {var} (la capa queda vacía)")
                        _, alto = lienzo()
                        capas[f"{var}-{nro}.png"] = np.full((alto, ANCHO_PNG), np.nan, dtype="float32")
                    continue
                capas[f"{var}-{nro}.png"] = mosaico(archivos, errores)

    if errores:
        INFORME.write_text("## El robot encontró problemas\n\nNo se publicó nada. Corrige y vuelve a subir:\n\n"
                           + "\n".join(errores) + "\n", encoding="utf-8")
        print(INFORME.read_text(encoding="utf-8"))
        return 1

    nros = [int(SEMANA_RE.match(s["semana"]).group(2)) for s in semanas]
    datos = {
        "weeks": nros,
        "ultima": nros[-1],
        "semana": semanas[-1]["semana"],
        "fecha": semanas[-1]["fecha"],
        "generado": dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes"),
        "bounds": [[OESTE, NORTE], [ESTE, NORTE], [ESTE, SUR], [OESTE, SUR]],
        "places": {},
    }
    for clave, (nombre, lon, lat) in LUGARES.items():
        serie = [s["lugares"].get(clave, {}) for s in semanas]
        hoy = serie[-1]
        datos["places"][clave] = {
            "name": nombre, "lon": lon, "lat": lat,
            "fu": [x.get("fu") for x in serie],
            "secchi": [x.get("secchi") for x in serie],
            "chla": hoy.get("chla"), "cdom": hoy.get("cdom"), "tsm": hoy.get("tsm"),
            "fan": hoy.get("fan"),
            "fecha": hoy.get("fecha"), "nota": hoy.get("nota"),
        }

    resumen = [f"## Semana {semanas[-1]['semana']} lista para revisar", "",
               f"Escena más reciente: {datos['fecha']}. Semanas en la web: {', '.join(s['semana'] for s in semanas)}.", "",
               "| Lugar | FU | Secchi (m) | Chl-a | CDOM | TSM | FAN % |", "| --- | --- | --- | --- | --- | --- | --- |"]
    for k, p in datos["places"].items():
        fila = [p["name"], p["fu"][-1], p["secchi"][-1], p["chla"], p["cdom"], p["tsm"], p["fan"]]
        resumen.append("| " + " | ".join("sin dato" if v is None else str(v) for v in fila) + " |")
    if avisos:
        resumen += ["", "Avisos:", *avisos]
    INFORME.write_text("\n".join(resumen) + "\n", encoding="utf-8")
    print(INFORME.read_text(encoding="utf-8"))
    if solo_revisar:
        return 0

    for viejo in SITIO.glob("*.png"):
        if re.match(r"^(fu|secchi|chla|cdom|tsm|fan)-\d+\.png$", viejo.name):
            viejo.unlink()
    for nombre, arreglo in capas.items():
        colorear(nombre.split("-")[0], arreglo).save(SITIO / nombre, optimize=True)
    (SITIO / "datos.json").write_text(json.dumps(datos, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Escritos datos.json y {len(capas)} capas en sitio/.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
