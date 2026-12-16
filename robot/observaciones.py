"""Observaciones ciudadanas Forel-Ule (formulario «observacion-fu» de la página /observa).

Tres pasos, cada uno lo corre GitHub Actions (.github/workflows/observaciones.yml):

  reunir   Cada lunes. Descarga de Netlify las observaciones nuevas, revisa cada una,
           escribe observaciones/revision.csv (una fila por observación, con alertas y
           una columna «publicar» sí/no) y observaciones/resumen.md (el texto del pull request).
  cerrar   Al hacer Merge. Pasa las filas de revision.csv con publicar = si a publicadas.csv,
           el resto a descartadas.csv, deja revision.csv vacío y rearma sitio/observaciones.json.
  armar    Arma sitio/observaciones.json, lo único que ve el público, desde publicadas.csv.
           La página lo lee directo de GitHub (rama main), así que cambia solo después del Merge.

Privacidad: el repositorio es público. Aquí solo se guardan el identificador de Netlify,
la fecha y hora, el número FU, las coordenadas redondeadas a 3 decimales (~100 m) y las
alertas. Nombre, correo, comentario, lugar escrito y fotografía quedan solo en Netlify.

Uso:  NETLIFY_AUTH_TOKEN=... python robot/observaciones.py reunir
      python robot/observaciones.py reunir --desde-archivo pruebas.json   (sin Netlify)
      python robot/observaciones.py armar
      python robot/observaciones.py cerrar
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import math
import os
import sys
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image

RAIZ = Path(__file__).resolve().parent.parent
CARPETA = RAIZ / "observaciones"
REVISION = CARPETA / "revision.csv"
PUBLICADAS = CARPETA / "publicadas.csv"
DESCARTADAS = CARPETA / "descartadas.csv"
RESUMEN = CARPETA / "resumen.md"
SALIDA = RAIZ / "sitio" / "observaciones.json"
TIERRA = RAIZ / "sitio" / "tierra.json"

SITIO_NETLIFY = os.environ.get("NETLIFY_SITE_ID", "19c025d0-515a-4413-9e23-31751e9185b3")
PROYECTO_NETLIFY = os.environ.get("NETLIFY_PROYECTO", "pulso-estudioalbedo")
FORMULARIO = "observacion-fu"
API = "https://api.netlify.com/api/v1"

# Región de Magallanes y península antártica (oeste, este, norte, sur), con holgura
OESTE, ESTE, NORTE, SUR = -80.0, -50.0, -48.0, -70.0
HORA_LOCAL = dt.timezone(dt.timedelta(hours=-3))  # Magallanes y bases antárticas chilenas
TIERRA_ADENTRO_KM = 2.0     # la costa de tierra.json es gruesa: tolera observar desde la orilla
DUPLICADO_M, DUPLICADO_MIN = 150, 45
DIFERENCIA_FOTO = 5         # clases FU entre lo informado y lo estimado desde la foto
SOL_MINIMO = 5.0            # grados sobre el horizonte

COLUMNAS = ["id", "recibida", "fecha_hora", "fu", "lat", "lon", "origen_coord", "fu_foto",
            "alertas", "publicar"]
COLUMNAS_PUB = ["id", "fecha_hora", "fu", "lat", "lon"]
COLUMNAS_DESC = ["id", "revisada"]

# Colores de la rueda impresa en la tarjeta (los mismos de sitio/observa.html). La foto se
# compara con estos colores, que son los que la persona tuvo en la mano.
FU_TARJETA = ['#2158bc', '#316dc5', '#327cbb', '#4b80a0', '#568f96', '#6d9298', '#698c86',
              '#759e72', '#7ba654', '#7dae38', '#95b645', '#94b660', '#a5bc76', '#aab86d',
              '#adb55f', '#a8a965', '#ae9f5c', '#b3a053', '#af8a44', '#a46905', '#a14d04']


# ---------------------------------------------------------------- archivos

def leer_csv(ruta: Path) -> list[dict]:
    if not ruta.exists():
        return []
    with ruta.open(newline="", encoding="utf-8") as f:
        return [dict(r) for r in csv.DictReader(f)]


def escribir_csv(ruta: Path, filas: list[dict], columnas: list[str]) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with ruta.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columnas, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(filas)


def si(valor) -> bool:
    return str(valor or "").strip().lower() in ("si", "sí", "s", "yes", "y", "1", "x", "true")


# ---------------------------------------------------------------- Netlify

def pedir(url: str, token: str):
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}",
                                               "User-Agent": "pulso-austral-robot"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def descargar_envios(token: str) -> tuple[list[dict], str | None]:
    formularios = pedir(f"{API}/sites/{SITIO_NETLIFY}/forms", token)
    form = next((f for f in formularios if f.get("name") == FORMULARIO), None)
    if form is None:
        print(f"No hay un formulario «{FORMULARIO}» en Netlify todavía.")
        return [], None
    envios, pagina = [], 1
    while True:  # las respuestas vienen paginadas: seguir hasta una página vacía o incompleta
        lote = pedir(f"{API}/forms/{form['id']}/submissions?per_page=100&page={pagina}", token)
        envios += lote
        if len(lote) < 100:
            break
        pagina += 1
    return envios, form["id"]


# ---------------------------------------------------------------- revisiones

def _anillos():
    d = json.loads(TIERRA.read_text(encoding="utf-8"))
    anillos = []
    for feat in d["features"]:
        g = feat["geometry"]
        polis = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
        for p in polis:
            for anillo in p:
                anillos.append(np.asarray(anillo, dtype=float))
    return anillos


_ANILLOS = None


def en_tierra_km(lat: float, lon: float) -> float:
    """Distancia (km) tierra adentro desde la costa de tierra.json; 0 si el punto está en el agua."""
    global _ANILLOS
    if _ANILLOS is None:
        _ANILLOS = _anillos()
    dentro = False
    for a in _ANILLOS:  # regla par-impar: sirve también para huecos (lagos)
        x, y = a[:, 0], a[:, 1]
        x2, y2 = np.roll(x, -1), np.roll(y, -1)
        cruza = ((y > lat) != (y2 > lat)) & (lon < (x2 - x) * (lat - y) / np.where(y2 - y == 0, 1e-12, y2 - y) + x)
        dentro ^= bool(np.count_nonzero(cruza) % 2)
    if not dentro:
        return 0.0
    k = math.cos(math.radians(lat))
    minimo = math.inf
    for a in _ANILLOS:
        x, y = (a[:, 0] - lon) * k * 111.32, (a[:, 1] - lat) * 111.32
        x2, y2 = np.roll(x, -1), np.roll(y, -1)
        dx, dy = x2 - x, y2 - y
        t = np.clip(-(x * dx + y * dy) / np.where(dx * dx + dy * dy == 0, 1e-12, dx * dx + dy * dy), 0, 1)
        minimo = min(minimo, float(np.min(np.hypot(x + t * dx, y + t * dy))))
    return minimo


def altura_sol(cuando: dt.datetime, lat: float, lon: float) -> float:
    """Altura del sol en grados (aproximación NOAA, error < 1°)."""
    u = cuando.astimezone(dt.timezone.utc)
    g = 2 * math.pi / 365 * (u.timetuple().tm_yday - 1 + (u.hour - 12) / 24)
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g)
            + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    eq = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                   - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    minutos = u.hour * 60 + u.minute + u.second / 60 + eq + 4 * lon
    ha = math.radians(minutos / 4 - 180)
    la = math.radians(lat)
    s = math.sin(la) * math.sin(decl) + math.cos(la) * math.cos(decl) * math.cos(ha)
    return math.degrees(math.asin(max(-1, min(1, s))))


def fu_desde_foto(datos: bytes) -> int | None:
    """Estimación ORIENTATIVA del FU a partir de la foto (cámara sin calibrar).

    Toma la mitad inferior central (donde suele estar el agua), descarta reflejos, espuma y
    sombras, y busca el color de la tarjeta con el ángulo de matiz más parecido al color mediano.
    """
    try:
        im = Image.open(io.BytesIO(datos)).convert("RGB")
    except Exception:
        return None
    im.thumbnail((600, 600))
    a = np.asarray(im, dtype=float) / 255
    h, w, _ = a.shape
    a = a[int(h * 0.45):int(h * 0.95), int(w * 0.15):int(w * 0.85)].reshape(-1, 3)
    brillo = a.max(axis=1)
    sat = brillo - a.min(axis=1)
    a = a[(brillo > 0.08) & (brillo < 0.92) & (sat > 0.03)]
    if len(a) < 500:
        return None
    return clase_mas_cercana(np.median(a, axis=0))


def _angulo(rgb) -> float:
    """Ángulo de matiz (grados) en el diagrama de cromaticidad CIE xy, desde sRGB 0–1."""
    rgb = np.asarray(rgb, dtype=float)
    r, g, b = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    X = 0.4124 * r + 0.3576 * g + 0.1805 * b
    Y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    Z = 0.0193 * r + 0.1192 * g + 0.9505 * b
    s = X + Y + Z
    return math.degrees(math.atan2(Y / s - 1 / 3, X / s - 1 / 3)) % 360


_CENTROS = np.array([_angulo([int(c[i:i + 2], 16) / 255 for i in (1, 3, 5)]) for c in FU_TARJETA])


def clase_mas_cercana(rgb) -> int | None:
    if float(np.sum(rgb)) <= 0:
        return None
    d = np.abs((_angulo(rgb) - _CENTROS + 180) % 360 - 180)
    return int(np.argmin(d)) + 1


def leer_fecha(texto: str) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(str(texto).strip()).replace(tzinfo=HORA_LOCAL)
    except ValueError:
        return None


def distancia_m(a: dict, b: dict) -> float:
    k = math.cos(math.radians(float(a["lat"])))
    return math.hypot((float(a["lat"]) - float(b["lat"])) * 111320,
                      (float(a["lon"]) - float(b["lon"])) * 111320 * k)


def revisar(envio: dict, ahora: dt.datetime, foto: bytes | None) -> dict:
    d = envio.get("data") or {}
    alertas = []
    fila = {"id": envio["id"], "recibida": (envio.get("created_at") or "")[:16].replace("T", " "),
            "origen_coord": d.get("origen_coordenadas") or "", "fu_foto": ""}

    try:
        fu = int(str(d.get("forel_ule", "")).strip())
        if not 1 <= fu <= 21:
            raise ValueError
        fila["fu"] = fu
    except ValueError:
        fila["fu"] = ""
        alertas.append("sin número FU válido")

    try:
        lat, lon = float(d.get("latitud")), float(d.get("longitud"))
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError
        fila["lat"], fila["lon"] = f"{lat:.3f}", f"{lon:.3f}"
    except (TypeError, ValueError):
        lat = lon = None
        fila["lat"] = fila["lon"] = ""
        alertas.append("sin coordenadas válidas")

    cuando = leer_fecha(d.get("fecha_hora", ""))
    fila["fecha_hora"] = cuando.strftime("%Y-%m-%d %H:%M") if cuando else ""
    if cuando is None:
        alertas.append("sin fecha")
    elif cuando > ahora + dt.timedelta(hours=12):
        alertas.append("fecha en el futuro")
    elif ahora - cuando > dt.timedelta(days=120):
        alertas.append("observación de hace más de 4 meses")

    if lat is not None:
        if not (SUR <= lat <= NORTE and OESTE <= lon <= ESTE):
            alertas.append("fuera de Magallanes y la península antártica")
        else:
            km = en_tierra_km(lat, lon)
            if km > TIERRA_ADENTRO_KM:
                alertas.append(f"{km:.0f} km tierra adentro (¿lago o error de GPS?)")
        if cuando is not None and altura_sol(cuando, lat, lon) < SOL_MINIMO:
            alertas.append("de noche o con el sol muy bajo")

    if not d.get("foto"):
        alertas.append("sin fotografía")
    elif foto is not None and fila["fu"] != "":
        est = fu_desde_foto(foto)
        if est is not None:
            fila["fu_foto"] = est
            if abs(est - fila["fu"]) >= DIFERENCIA_FOTO:
                alertas.append(f"la foto parece FU {est}")
    if not si(d.get("acepto")):
        alertas.append("no marcó la autorización")

    fila["alertas"] = "; ".join(alertas)
    fila["publicar"] = "no" if alertas else "si"
    return fila


def marcar_duplicados(filas: list[dict], publicadas: list[dict]) -> None:
    previas = [p for p in publicadas if p.get("lat")]
    for i, f in enumerate(filas):
        if not f.get("lat") or not f.get("fecha_hora"):
            continue
        t = dt.datetime.fromisoformat(f["fecha_hora"])
        for g in previas + filas[:i]:
            if not g.get("lat") or not g.get("fecha_hora") or str(g.get("fu")) != str(f.get("fu")):
                continue
            if (abs((t - dt.datetime.fromisoformat(g["fecha_hora"])).total_seconds()) < DUPLICADO_MIN * 60
                    and distancia_m(f, g) < DUPLICADO_M):
                f["alertas"] = "; ".join(x for x in [f["alertas"], "posible duplicado"] if x)
                f["publicar"] = "no"
                break


# ---------------------------------------------------------------- pasos

def reunir(args) -> int:
    ahora = dt.datetime.now(HORA_LOCAL)
    form_id = None
    if args.desde_archivo:
        envios = json.loads(Path(args.desde_archivo).read_text(encoding="utf-8"))
    else:
        token = os.environ.get("NETLIFY_AUTH_TOKEN")
        if not token:
            print("Falta el secreto NETLIFY_AUTH_TOKEN (ver observaciones/README.md).", file=sys.stderr)
            return 2
        envios, form_id = descargar_envios(token)

    vistas = {r["id"] for r in leer_csv(PUBLICADAS)} | {r["id"] for r in leer_csv(DESCARTADAS)}
    anteriores = {r["id"]: r for r in leer_csv(REVISION)}
    publicadas = leer_csv(PUBLICADAS)

    nuevas = []
    for e in sorted(envios, key=lambda e: e.get("created_at") or ""):
        if e["id"] in vistas:
            continue
        foto = None
        url = ((e.get("data") or {}).get("foto") or {}).get("url") if isinstance((e.get("data") or {}).get("foto"), dict) else None
        if url and not args.sin_fotos:
            try:
                with urllib.request.urlopen(url, timeout=60) as r:
                    foto = r.read()
            except Exception as x:  # la foto sigue en Netlify; solo se omite la estimación
                print(f"No pude descargar la foto de {e['id']}: {x}")
        fila = revisar(e, ahora, foto)
        if e["id"] in anteriores:  # respeta lo que ya decidiste en el pull request abierto
            fila["publicar"] = anteriores[e["id"]].get("publicar", fila["publicar"])
        nuevas.append(fila)
    marcar_duplicados(nuevas, publicadas)
    for f in nuevas:
        if f["id"] in anteriores:
            f["publicar"] = anteriores[f["id"]].get("publicar", f["publicar"])

    escribir_csv(REVISION, nuevas, COLUMNAS)
    escribir_resumen(nuevas, form_id)
    print(f"{len(nuevas)} observaciones por revisar.")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"pendientes={len(nuevas)}\n")
    return 0


def escribir_resumen(filas: list[dict], form_id: str | None) -> None:
    ok = sum(1 for f in filas if si(f["publicar"]))
    enlace = (f"https://app.netlify.com/projects/{PROYECTO_NETLIFY}/forms/{form_id}" if form_id
              else f"https://app.netlify.com/projects/{PROYECTO_NETLIFY}/forms")
    t = [f"## {len(filas)} observaciones ciudadanas por revisar",
         "",
         f"- **{ok}** sin alertas, marcadas para publicar.",
         f"- **{len(filas) - ok}** con alertas, marcadas para **no** publicar.",
         "",
         "**Para aprobar:** presiona **Merge pull request**. Solo las filas con `publicar = si` "
         "aparecen en el mapa (capa comunitaria).",
         "",
         "**Para cambiar una decisión antes del Merge:** pestaña *Files changed* → `observaciones/revision.csv` → "
         "**⋯ → Edit file**, cambia `si`/`no` en la última columna y guarda (*Commit changes*). "
         "Nada aparece en el mapa hasta que hagas Merge. Si cierras el pull request sin Merge, "
         "las observaciones vuelven a aparecer el lunes siguiente.",
         "",
         f"Las **fotos**, nombres, correos y comentarios están solo en [Netlify → Forms]({enlace}); "
         "busca cada observación por su número FU y su hora. Este repositorio es público, por eso no se copian aquí.",
         "",
         "| # | Fecha y hora | FU | FU foto¹ | Ubicación² | Alertas | Publicar |",
         "|---|---|---|---|---|---|---|"]
    for i, f in enumerate(filas, 1):
        mapa = (f"[{f['lat']}, {f['lon']}](https://www.openstreetmap.org/?mlat={f['lat']}&mlon={f['lon']}#map=11/{f['lat']}/{f['lon']})"
                if f.get("lat") else "—")
        t.append(f"| {i} | {f['fecha_hora'] or '—'} | {f['fu'] or '—'} | {f['fu_foto'] or '—'} | {mapa} "
                 f"| {f['alertas'] or '✓'} | {'sí' if si(f['publicar']) else '**no**'} |")
    t += ["",
          "¹ Estimación orientativa desde el color de la foto (la cámara no está calibrada).  ",
          "² Redondeada a unos 100 m. El origen (GPS del teléfono, foto o escrita a mano) está en el CSV."]
    RESUMEN.write_text("\n".join(t) + "\n", encoding="utf-8")


def armar(_args=None) -> int:
    filas = leer_csv(PUBLICADAS)  # nunca incluye lo que está en revisión
    obs = []
    for r in sorted(filas, key=lambda r: r.get("fecha_hora") or ""):
        try:
            obs.append({"fecha": r["fecha_hora"][:10], "fu": int(r["fu"]),
                        "lat": round(float(r["lat"]), 3), "lon": round(float(r["lon"]), 3)})
        except (KeyError, ValueError):
            continue
    SALIDA.write_text(json.dumps({"observaciones": obs}, ensure_ascii=False, separators=(",", ":")) + "\n",
                      encoding="utf-8")
    print(f"sitio/observaciones.json: {len(obs)} observaciones públicas.")
    return 0


def cerrar(_args=None) -> int:
    revision = leer_csv(REVISION)
    if not revision:
        print("No hay observaciones en revisión.")
        return 0
    hoy = dt.date.today().isoformat()
    pub, desc = leer_csv(PUBLICADAS), leer_csv(DESCARTADAS)
    ids = {r["id"] for r in pub} | {r["id"] for r in desc}
    for r in revision:
        if r["id"] in ids:
            continue
        if si(r.get("publicar")) and r.get("lat") and r.get("fu"):
            pub.append(r)
        else:
            desc.append({"id": r["id"], "revisada": hoy})
    escribir_csv(PUBLICADAS, pub, COLUMNAS_PUB)
    escribir_csv(DESCARTADAS, desc, COLUMNAS_DESC)
    escribir_csv(REVISION, [], COLUMNAS)
    if RESUMEN.exists():
        RESUMEN.unlink()
    armar()
    print(f"Publicadas en total: {len(pub)}. Descartadas en total: {len(desc)}.")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="paso", required=True)
    r = sub.add_parser("reunir")
    r.add_argument("--desde-archivo", help="JSON con envíos (formato de la API de Netlify), para pruebas")
    r.add_argument("--sin-fotos", action="store_true", help="no descargar fotos (sin estimación de FU)")
    sub.add_parser("armar")
    sub.add_parser("cerrar")
    a = p.parse_args()
    return {"reunir": reunir, "armar": armar, "cerrar": cerrar}[a.paso](a)


if __name__ == "__main__":
    sys.exit(main())
