"""Paso 7: azimut y tilt de cada sector (transmisor) usando el relieve.

Cada sitio tiene 3 sectores. El azimut base es 0 / 120 / 240 grados (con un giro opcional) y el tilt
se calcula para que el centro del haz apunte al borde de la celda, tomando en cuenta si el terreno
sube o baja en esa dirección (usa el DEM). También marca los sectores cuyo eje de apuntado choca con un cerro.

SE EJECUTA EN LA TERMINAL DE VS CODE (con el entorno .venv activo), después del script 06:
    python 07_azimut_tilt.py
"""
import math
import os
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from openpyxl import load_workbook
from shapely.geometry import Point

BASE = Path(__file__).resolve().parent
DATOS = Path(os.environ.get("CAJAMARCA_DATOS", BASE / "datos"))
EXCEL = Path(os.environ.get("CAJAMARCA_EXCEL", BASE / "Planificacion_LinkBudget_Cajamarca_v1.xlsx"))
CRS = "EPSG:32717"
PX = 25.0
AZ_BASE = (0.0, 120.0, 240.0)   # grados desde el norte, en sentido horario
AZ_GIRO = 0.0                   # giro de todos los azimuts (SUPUESTO; la optimización prueba otros giros)
TILT_MIN, TILT_MAX = 2.0, 15.0  # grados, rango del tilt total (SUPUESTO de diseño)
TILT_ELEC_MAX = 8.0             # grados, tilt eléctrico máximo; lo que falte se hace con tilt mecánico (SUPUESTO)
MARGEN_OBSTR = 5.0              # m, el relieve debe pasar más de esto por encima de la visual para marcar obstrucción


def leer_excel():
    wb = load_workbook(EXCEL, data_only=True)
    radios, capa = {}, None
    for fila in wb["Resumen"].iter_rows(values_only=True):
        a = fila[0]
        if isinstance(a, str) and a.startswith("Capa "):
            capa = "LTE" if "LTE" in a else "NR"
            radios[capa] = {}
        elif capa and isinstance(a, str) and a[:1] == "Z" and a[1:2] in "123":
            if fila[4] is None:
                raise SystemExit("El Excel no tiene valores guardados. Ábrelo, guarda (Ctrl+S) y repite.")
            radios[capa][int(a[1])] = float(fila[4]) * 1000
    alturas = {}
    for fila in wb["Entradas"].iter_rows(values_only=True):
        if isinstance(fila[0], str):
            if fila[0].startswith("Altura de la antena de la estación base"):
                alturas["hbs"] = {"LTE": float(fila[2]), "NR": float(fila[3])}
            if fila[0].startswith("Altura del móvil"):
                alturas["hue"] = {"LTE": float(fila[2]), "NR": float(fila[3])}
    if len(alturas) != 2:
        raise SystemExit("No encontré las alturas de antena y móvil en la hoja Entradas.")
    return radios, alturas


def perfil(dem, t, x, y, azimut, dist):
    a = math.radians(azimut)
    xs, ys = x + dist * math.sin(a), y + dist * math.cos(a)
    cols, filas = ((xs - t.c) // PX).astype(int), ((t.f - ys) // PX).astype(int)
    ok = (filas >= 0) & (filas < dem.shape[0]) & (cols >= 0) & (cols < dem.shape[1])
    z = np.full(len(dist), np.nan)
    z[ok] = dem[filas[ok], cols[ok]]
    z[z == -9999] = np.nan
    return z


def main():
    radios, alturas = leer_excel()
    with rasterio.open(DATOS / "dem_utm25.tif") as s:
        dem, t = s.read(1), s.transform
    for capa in ("LTE", "NR"):
        print(f"\n===== {capa} =====")
        sitios = gpd.read_file(DATOS / f"sitios_{capa}.gpkg", layer="sitios")
        hbs, hue = alturas["hbs"][capa], alturas["hue"][capa]
        filas = []
        for _, s in sitios.iterrows():
            radio = radios[capa][s.zona if s.zona in (1, 2, 3) else 3]
            dist = np.arange(PX, radio + 1, PX)
            for k, base in enumerate(AZ_BASE, 1):
                az = (base + AZ_GIRO) % 360
                z = perfil(dem, t, s.x_utm, s.y_utm, az, dist)
                lejos = z[dist >= 0.5 * radio]
                z_borde = float(np.nanmean(lejos)) if np.isfinite(lejos).any() else s.elev_m
                h_rel = hbs + s.elev_m - z_borde - hue
                tilt = float(np.clip(math.degrees(math.atan2(h_rel, radio)), TILT_MIN, TILT_MAX))
                elec = min(tilt, TILT_ELEC_MAX)
                if np.isfinite(z[-1]):
                    visual = (s.elev_m + hbs) + ((z[-1] + hue) - (s.elev_m + hbs)) * dist / dist[-1]
                    despeje = float(np.nanmin(visual - z))
                else:
                    despeje = float("nan")
                filas.append({"id_tx": f"{s.id}_S{k}", "id_sitio": s.id, "capa": capa, "zona": int(s.zona),
                              "dentro_diseno": bool(s.dentro_diseno), "x_utm": s.x_utm, "y_utm": s.y_utm,
                              "lon": s.lon, "lat": s.lat, "elev_m": s.elev_m, "altura_m": hbs, "sector": k,
                              "azimut_deg": az, "tilt_total_deg": round(tilt, 1), "tilt_elec_deg": round(elec, 1),
                              "tilt_mec_deg": round(tilt - elec, 1),
                              "obstruido_eje": bool(despeje < -MARGEN_OBSTR) if np.isfinite(despeje) else False,
                              "despeje_min_m": round(despeje, 1), "geometry": Point(s.x_utm, s.y_utm)})
        g = gpd.GeoDataFrame(filas, crs=CRS)
        d = g[g.dentro_diseno]
        print(f"  Sectores: {len(g)} ({len(d)} en la zona de diseño). Altura de antena {hbs:.0f} m, giro de azimut {AZ_GIRO:.0f}°")
        for z in (1, 2, 3):
            m = d.zona == z
            if m.any():
                x = d[m]
                print(f"  Z{z}: tilt total mediana {x.tilt_total_deg.median():.1f}° (mín {x.tilt_total_deg.min():.1f}°, "
                      f"máx {x.tilt_total_deg.max():.1f}°) | con tilt mecánico: {100 * (x.tilt_mec_deg > 0).mean():.0f} % "
                      f"| eje obstruido por relieve: {100 * x.obstruido_eje.mean():.1f} %")
        print(f"  Sectores en el límite del tilt ({TILT_MIN:.0f}° o {TILT_MAX:.0f}°): "
              f"{100 * ((g.tilt_total_deg <= TILT_MIN) | (g.tilt_total_deg >= TILT_MAX)).mean():.1f} %")
        print(f"  Sectores con el eje obstruido en toda la red: {int(g.obstruido_eje.sum())} de {len(g)}")
        salida = DATOS / f"transmisores_{capa}.gpkg"
        if salida.exists():
            salida.unlink()
        g.to_file(salida, layer="transmisores", driver="GPKG")
        g.drop(columns="geometry").to_csv(DATOS / f"transmisores_{capa}.csv", index=False)
    print("\nGuardado: transmisores_LTE / NR (.gpkg y .csv) en la carpeta datos")


if __name__ == "__main__":
    main()
