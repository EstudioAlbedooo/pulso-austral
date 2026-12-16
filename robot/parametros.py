"""Calcula los parámetros de Pulso Austral a partir de los GeoTIFF que exporta ACOLITE.

Entrada: una carpeta con la salida L2W de ACOLITE exportada a GeoTIFF
(en los ajustes de ACOLITE: l2w_export_geotiff=True). Puede traer una o varias
escenas de la semana. Para cada lugar se usa la escena con más píxeles válidos.

Salida, en entrada/<semana>/:
  sitios.xlsx               una fila por lugar (mediana del polígono)
  <variable>_<lugar>.tif    recorte del polígono, para el mapa

Uso (en tu computador, desde la raíz del repositorio):
  python robot/parametros.py --semana 2026-S51 --acolite /ruta/a/salida_acolite

o, en GitHub, subiendo los GeoTIFF de ACOLITE a entrada/<semana>/acolite/
(el robot ejecuta este paso solo si la semana no trae sitios.xlsx).

Métodos (detalle y referencias en robot/METODOS.md):
  FU      ángulo de matiz de van der Woerd y Wernand (2018) con coeficientes MSI,
          clase FU por el centro más cercano de Novoa et al. (2013)
  Secchi  p3qaa_zSD de ACOLITE si existe; si no, Lee et al. (2015) con Kd de QAA v6
  Chl-a   producto de ACOLITE elegido en calibracion.json + tu ajuste lineal de terreno
  CDOM    razón de bandas con tus coeficientes (desactivado hasta que los definas)
  TSM     temperatura: no sale de Sentinel-2; se lee de un GeoTIFF externo si lo pones
  FAN     modelo logístico con tus coeficientes (desactivado hasta que los definas)
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

import numpy as np
import rasterio
from rasterio.features import geometry_mask
from rasterio.mask import mask as recortar
from rasterio.warp import transform_geom
from openpyxl import load_workbook

RAIZ = Path(__file__).resolve().parent.parent
PLANTILLA = RAIZ / "plantillas" / "sitios_plantilla.xlsx"
POLIGONOS = RAIZ / "entrada" / "poligonos.geojson"
CALIBRACION = RAIZ / "robot" / "calibracion.json"

# --- Forel-Ule -------------------------------------------------------------
# Coeficientes de van der Woerd y Wernand (2018), tal como los distribuye ACOLITE
# (data/Shared/algorithms/VanderWoerd/hue_angle.txt). S2C usa los de S2B.
_MSI_XYZ = {
    "lambda": [400, 443, 492, 560, 665, 704, 710],
    "X": [2.217, 11.756, 6.423, 53.696, 32.028, 0.529, 0.016],
    "Y": [0.082, 1.744, 22.289, 65.702, 16.808, 0.192, 0.006],
    "Z": [10.745, 62.696, 31.101, 1.778, 0.015, 0.000, 0.000],
}
HUE_COEF = {
    "S2A": [-68.76, 495.18, -1315.60, 1547.60, -748.36, 113.25],
    "S2B": [-70.78, 510.49, -1360.3, 1608.6, -785.63, 121.34],
    "S2C": [-70.78, 510.49, -1360.3, 1608.6, -785.63, 121.34],
}
BANDAS_HUE = [443, 492, 560, 665, 704]
# Ángulo de matiz de cada clase FU 1–21 (Novoa et al. 2013; tabla 1 de Wang et al. 2021, ESSD)
FU_CENTROS = np.array([229.5330, 224.8037, 217.1473, 202.8305, 178.7020, 147.4148, 118.5208,
                       99.5371, 88.5017, 78.1648, 70.9617, 64.9378, 59.4234, 53.4431, 47.8847,
                       42.3707, 37.1698, 32.6477, 28.2408, 24.4487, 21.0471])


def angulo_matiz(rrs: dict[int, np.ndarray], sensor: str) -> np.ndarray:
    """Ángulo de matiz corregido (grados) a partir de Rrs en las 5 bandas visibles de MSI."""
    X = Y = Z = 0.0
    for w in BANDAS_HUE:
        banda = rrs[cercana(rrs, w)]
        i = int(np.argmin([abs(l - w) for l in _MSI_XYZ["lambda"]]))
        X = X + banda * _MSI_XYZ["X"][i]
        Y = Y + banda * _MSI_XYZ["Y"][i]
        Z = Z + banda * _MSI_XYZ["Z"][i]
    with np.errstate(invalid="ignore", divide="ignore"):
        x, y = X / (X + Y + Z), Y / (X + Y + Z)
    alfa = np.degrees(np.mod(np.arctan2(y - 1 / 3, x - 1 / 3), 2 * np.pi))
    h = alfa / 100.0
    c = HUE_COEF.get(sensor, HUE_COEF["S2B"])
    return alfa + c[0] * h**5 + c[1] * h**4 + c[2] * h**3 + c[3] * h**2 + c[4] * h + c[5]


def clase_fu(alfa: np.ndarray) -> np.ndarray:
    fu = np.argmin(np.abs(alfa[..., None] - FU_CENTROS), axis=-1).astype("float32") + 1
    return np.where(np.isnan(alfa), np.nan, fu)


# --- Secchi (Lee et al. 2015) ----------------------------------------------
def secchi_lee2015(kd: dict[int, np.ndarray], rrs: dict[int, np.ndarray]) -> np.ndarray:
    """Zsd = 1/(2.5·Kd_tr) · ln(|0.14 − rrs_tr| / 0.013), con tr = banda visible de menor Kd."""
    ondas = [w for w in sorted(kd) if 440 <= w <= 670 and cercana(rrs, w, 10) is not None]
    K = np.stack([kd[w] for w in ondas])
    R = np.stack([rrs[cercana(rrs, w)] for w in ondas])
    with np.errstate(invalid="ignore", divide="ignore", all="ignore"):
        idx = np.nanargmin(np.where(np.isnan(K), np.inf, K), axis=0)
        k_tr = np.take_along_axis(K, idx[None], 0)[0]
        R_tr = np.take_along_axis(R, idx[None], 0)[0]
        r_tr = R_tr / (0.52 + 1.7 * R_tr)  # reflectancia bajo la superficie
        z = 1.0 / (2.5 * k_tr) * np.log(np.abs(0.14 - r_tr) / 0.013)
    return np.where(np.isfinite(z) & (z > 0), z, np.nan)


# --- utilidades -------------------------------------------------------------
def cercana(d: dict[int, np.ndarray], w: int, tol: int = 10):
    if not d:
        return None
    k = min(d, key=lambda x: abs(x - w))
    return k if abs(k - w) <= tol else None


NOMBRE_RE = re.compile(r"^(?P<escena>.+?)_L2W_(?P<par>.+)\.tif{1,2}$", re.I)


def escenas(carpeta: Path) -> dict[str, dict[str, Path]]:
    """Agrupa los GeoTIFF de ACOLITE por escena: {escena: {parámetro: ruta}}."""
    salida: dict[str, dict[str, Path]] = {}
    for p in sorted(carpeta.rglob("*.tif")) + sorted(carpeta.rglob("*.tiff")):
        m = NOMBRE_RE.match(p.name)
        if m:
            salida.setdefault(m["escena"], {})[m["par"]] = p
    return salida


def sensor_de(escena: str) -> str:
    m = re.search(r"S2[ABC]", escena.upper())
    return m.group(0) if m else "S2B"


def fecha_de(escena: str) -> str | None:
    m = re.search(r"(20\d{2})_(\d{2})_(\d{2})", escena) or re.search(r"(20\d{2})(\d{2})(\d{2})T", escena)
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else None


def leer_poligono(ruta: Path, geom: dict):
    """Recorta un GeoTIFF al polígono. Devuelve (arreglo con NaN fuera, perfil con 'dentro') o None."""
    with rasterio.open(ruta) as src:
        g = transform_geom("EPSG:4326", src.crs, geom)
        try:
            datos, tr = recortar(src, [g], crop=True, filled=True, nodata=np.nan, indexes=1)
        except ValueError:  # el polígono no cae sobre esta escena
            return None
        perfil = src.profile.copy()
    datos = datos.astype("float32")
    dentro = int(geometry_mask([g], out_shape=datos.shape, transform=tr, invert=True).sum())
    perfil.update(height=datos.shape[0], width=datos.shape[1], transform=tr, dtype="float32",
                  nodata=np.nan, count=1, compress="deflate", driver="GTiff")
    perfil["dentro"] = dentro
    return datos, perfil


def por_onda(pares: dict[str, Path], prefijo: str) -> dict[int, str]:
    salida = {}
    for nombre in pares:
        m = re.fullmatch(prefijo + r"(\d{3})", nombre)
        if m:
            salida[int(m.group(1))] = nombre
    return salida


# --- cálculo por escena y polígono ------------------------------------------
def calcular(pares: dict[str, Path], escena: str, geom: dict, cal: dict, tsm_externa: Path | None):
    """Devuelve ({variable: arreglo}, perfil, píxeles totales del polígono) o None."""
    leidos: dict[str, np.ndarray] = {}
    perfil = None

    def leer(nombre):
        nonlocal perfil
        if nombre not in leidos:
            r = leer_poligono(pares[nombre], geom)
            if r is None:
                return None
            leidos[nombre], p = r
            perfil = perfil or p
        return leidos[nombre]

    rrs_n = por_onda(pares, "Rrs_")
    rrs = {w: leer(n) for w, n in rrs_n.items()}
    rrs = {w: a for w, a in rrs.items() if a is not None}
    if not rrs and "hue_angle" not in pares:
        return None
    out: dict[str, np.ndarray] = {}

    # Forel-Ule
    if "hue_angle" in pares and leer("hue_angle") is not None:
        out["fu"] = clase_fu(leidos["hue_angle"])
    elif all(cercana(rrs, w) is not None for w in BANDAS_HUE):
        out["fu"] = clase_fu(angulo_matiz(rrs, sensor_de(escena)))
    if "fu" not in out or perfil is None:
        return None
    base = out["fu"]
    perfil = dict(perfil)
    total = perfil.pop("dentro")  # píxeles dentro del polígono

    # Secchi
    if "p3qaa_zSD" in pares and leer("p3qaa_zSD") is not None:
        out["secchi"] = leidos["p3qaa_zSD"]
    else:
        kd = {w: leer(n) for w, n in por_onda(pares, "qaa_v6_Kd_").items()}
        kd = {w: a for w, a in kd.items() if a is not None}
        if kd and rrs:
            out["secchi"] = secchi_lee2015(kd, rrs)
    if "secchi" in out:
        c = cal["secchi"]
        out["secchi"] = c["a"] * out["secchi"] + c["b"]

    # Clorofila-a
    c = cal["chla"]
    if c["producto"] in pares and leer(c["producto"]) is not None:
        out["chla"] = np.clip(c["a"] * leidos[c["producto"]] + c["b"], 0, None)

    # CDOM: a_cdom(440) = a · (Rrs[b1] / Rrs[b2]) ^ b
    c = cal["cdom"]
    if c.get("activo"):
        b1, b2 = cercana(rrs, c["bandas"][0]), cercana(rrs, c["bandas"][1])
        if b1 and b2:
            with np.errstate(invalid="ignore", divide="ignore"):
                out["cdom"] = c["a"] * np.power(rrs[b1] / rrs[b2], c["b"])

    # Temperatura superficial (fuente externa)
    if tsm_externa is not None:
        r = leer_poligono(tsm_externa, geom)
        if r is not None:
            out["tsm"] = r[0]

    # Floración algal nociva: p = 1 / (1 + exp(−(b0 + b1·ln Chl-a + b2·TSM)))
    c = cal["fan"]
    if c.get("activo") and "chla" in out:
        t = out.get("tsm")
        z = c["b0"] + c["b1"] * np.log(np.clip(out["chla"], 0.01, None))
        if c.get("b2") and t is not None:
            z = z + c["b2"] * np.nanmedian(t)
        out["fan"] = 100.0 / (1.0 + np.exp(-z))

    for k in out:
        out[k] = np.where(np.isnan(base), np.nan, out[k]).astype("float32")
    return out, perfil, total


def mediana(a: np.ndarray | None):
    if a is None or np.all(np.isnan(a)):
        return None
    return float(np.nanmedian(a))


# --- principal --------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--semana", required=True, help="AAAA-Snn, por ejemplo 2026-S51")
    ap.add_argument("--acolite", type=Path, help="carpeta con los GeoTIFF L2W de ACOLITE (por defecto entrada/<semana>/acolite)")
    ap.add_argument("--tsm", type=Path, help="GeoTIFF de temperatura superficial (°C) de otra fuente, opcional")
    ap.add_argument("--min-pixeles", type=int, default=10, help="píxeles válidos mínimos por polígono")
    args = ap.parse_args()

    if not re.fullmatch(r"\d{4}-S\d{2}", args.semana):
        sys.exit("La semana debe tener la forma AAAA-Snn, por ejemplo 2026-S51")
    destino = RAIZ / "entrada" / args.semana
    fuente = args.acolite or destino / "acolite"
    if not fuente.exists():
        sys.exit(f"No encuentro la carpeta de ACOLITE: {fuente}")
    if not POLIGONOS.exists():
        sys.exit(f"Falta {POLIGONOS.relative_to(RAIZ)}: sube tus polígonos (GeoJSON con la propiedad 'lugar').")
    cal = json.loads(CALIBRACION.read_text(encoding="utf-8"))
    poligonos = {f["properties"]["lugar"]: f["geometry"] for f in json.loads(POLIGONOS.read_text(encoding="utf-8"))["features"]}
    grupos = escenas(fuente)
    if not grupos:
        sys.exit(f"No hay GeoTIFF de ACOLITE (*_L2W_*.tif) en {fuente}. Activa l2w_export_geotiff=True.")
    destino.mkdir(parents=True, exist_ok=True)

    filas = {}
    for lugar, geom in poligonos.items():
        mejor = None
        for escena, pares in grupos.items():
            r = calcular(pares, escena, geom, cal, args.tsm)
            if r is None:
                continue
            out, perfil, total = r
            validos = int(np.count_nonzero(~np.isnan(out["fu"])))
            if mejor is None or validos > mejor[3]:
                mejor = (escena, out, perfil, validos, total)
        if mejor is None or mejor[3] < args.min_pixeles:
            print(f"{lugar}: sin escena útil (nube o fuera de las escenas)")
            filas[lugar] = None
            continue
        escena, out, perfil, validos, total = mejor
        for var, arreglo in out.items():
            with rasterio.open(destino / f"{var}_{lugar}.tif", "w", **perfil) as dst:
                dst.write(arreglo, 1)
        filas[lugar] = {
            "escena": escena, "fecha": fecha_de(escena), "n": validos,
            "nubes": round(100 * (1 - validos / total)) if total else None,
            **{v: mediana(out.get(v)) for v in ("fu", "secchi", "chla", "cdom", "tsm", "fan")},
        }
        print(f"{lugar}: {escena} · {validos} píxeles · FU {filas[lugar]['fu']}")

    # planilla
    libro = load_workbook(PLANTILLA)
    ws = libro["sitios"]
    columnas = {ws.cell(1, j).value: j for j in range(1, ws.max_column + 1)}
    fechas = [f["fecha"] for f in filas.values() if f and f["fecha"]]
    for r in range(3, ws.max_row + 1):
        lugar = ws.cell(r, columnas["lugar"]).value
        if not lugar:
            continue
        f = filas.get(lugar)
        ws.cell(r, columnas["semana"]).value = args.semana
        ws.cell(r, columnas["fecha_escena"]).value = (f and f["fecha"]) or (max(fechas) if fechas else None)
        if not f:
            ws.cell(r, columnas["notas"]).value = "Sin escena útil esta semana"
            continue
        ws.cell(r, columnas["escena_id"]).value = f["escena"]
        ws.cell(r, columnas["nubes_pct"]).value = f["nubes"]
        ws.cell(r, columnas["n_pixeles"]).value = f["n"]
        for col, v, dec in (("fu", "fu", 0), ("secchi_m", "secchi", 1), ("chla_mg_m3", "chla", 2),
                            ("cdom_m1", "cdom", 3), ("tsm_c", "tsm", 1), ("fan_pct", "fan", 0)):
            x = f[v]
            ws.cell(r, columnas[col]).value = None if x is None else (int(round(x)) if dec == 0 else round(x, dec))
    libro.save(destino / "sitios.xlsx")
    if args.acolite is None and fuente.exists():
        shutil.rmtree(fuente)  # en GitHub no se guardan los archivos pesados de ACOLITE
    print(f"Listo: {destino.relative_to(RAIZ)}/sitios.xlsx y recortes por lugar.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
