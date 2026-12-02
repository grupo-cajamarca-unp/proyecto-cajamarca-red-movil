"""Paso 6: ubica los sitios (torres) de LTE y NR sobre el relieve.

Lee los radios de celda del Excel (hoja Resumen), arma una red triangular por zona
(distancia entre sitios = 1.5 x radio, la de un sitio trisectorial) y corrige los puntos
que caen en agua o en pendiente fuerte. Si cambias algo en el Excel (por ejemplo las zonas
con cobertura interior), guarda el Excel y vuelve a correr este script.

SE EJECUTA EN LA TERMINAL DE VS CODE (con el entorno .venv activo):
    python 06_malla_sitios.py
"""
import math
import os
from pathlib import Path

import geopandas as gpd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import rasterio
from matplotlib.colors import ListedColormap
from openpyxl import load_workbook
from pyproj import Transformer
from scipy import ndimage as ndi
from scipy.spatial import cKDTree
from shapely.geometry import Point

BASE = Path(__file__).resolve().parent
DATOS = Path(os.environ.get("CAJAMARCA_DATOS", BASE / "datos"))
EXCEL = Path(os.environ.get("CAJAMARCA_EXCEL", BASE / "Planificacion_LinkBudget_Cajamarca_v1.xlsx"))
CRS = "EPSG:32717"
PX = 25.0                  # m, malla de los rasters
PEND_MAX = 30.0            # %, pendiente máxima donde se acepta una torre (SUPUESTO de diseño)
CLASES_MALAS = (70, 80, 90)  # WorldCover: nieve/hielo, agua, humedal (no se puede construir)
BUSQUEDA = 0.25            # fracción de la distancia entre sitios para buscar un punto válido cercano (SUPUESTO)
SEPARACION = 0.70          # fracción mínima de la distancia entre sitios entre dos torres (SUPUESTO)
ELEV_MAX_BORDE = 3100.0    # m, los sitios del borde (solo para interferencia) no se ponen en cerros más altos
                           # que el techo de la zona de diseño (3073 m según el script 04) (SUPUESTO)


def leer_radios():
    """Radio (m) y sitios por cobertura de cada zona y capa, tomados del Excel."""
    if not EXCEL.exists():
        raise SystemExit(f"No encuentro el Excel: {EXCEL}\nCópialo a la carpeta del proyecto.")
    ws = load_workbook(EXCEL, data_only=True)["Resumen"]
    datos, capa = {}, None
    for fila in ws.iter_rows(values_only=True):
        a = fila[0]
        if isinstance(a, str) and a.startswith("Capa "):
            capa = "LTE" if "LTE" in a else "NR"
            datos[capa] = {}
        elif capa and isinstance(a, str) and a[:1] == "Z" and a[1:2] in "123":
            if fila[4] is None:
                raise SystemExit("El Excel no tiene valores guardados. Ábrelo, guarda (Ctrl+S) y repite.")
            datos[capa][int(a[1])] = {"radio": float(fila[4]) * 1000, "n_cob": int(fila[5]), "n_fin": int(fila[7])}
    for capa in ("LTE", "NR"):
        if len(datos.get(capa, {})) != 3:
            raise SystemExit(f"No pude leer las 3 zonas de {capa} en la hoja Resumen.")
    return datos


def leer(nombre):
    with rasterio.open(DATOS / nombre) as s:
        return s.read(1), s.transform


def red_triangular(caja, paso, origen):
    x0, y0, x1, y1 = caja
    ox, oy = origen
    dy = paso * math.sqrt(3) / 2
    puntos = []
    for j in range(math.floor((y0 - oy) / dy) - 1, math.ceil((y1 - oy) / dy) + 2):
        off = paso / 2 if j % 2 else 0.0
        i0 = math.floor((x0 - ox - off) / paso) - 1
        i1 = math.ceil((x1 - ox - off) / paso) + 2
        for i in range(i0, i1):
            puntos.append((ox + off + i * paso, oy + j * dy))
    return np.array(puntos)


def a_pixel(x, y, t):
    return int((t.f - y) // PX), int((x - t.c) // PX)


def colocar(capa, radios, zonas, valido, valido_borde, calculo, t, dem, pend):
    """Devuelve la lista de sitios aceptados para una capa."""
    filas, cols = np.nonzero(calculo)
    caja = (t.c + cols.min() * PX, t.f - (filas.max() + 1) * PX, t.c + (cols.max() + 1) * PX, t.f - filas.min() * PX)
    zd = np.nonzero(zonas > 0)
    origen = (t.c + zd[1].mean() * PX, t.f - zd[0].mean() * PX)
    aceptados = []                      # (x, y, zona, movido)
    arbol, coords = None, np.empty((0, 2))
    motivos = {"fuera de la malla": 0, "sin punto válido cerca": 0, "muy cerca de otra torre": 0}
    for zona in (1, 2, 3, 4):           # 4 = borde de la zona de cálculo (solo para interferencia)
        radio = radios[min(zona, 3)]["radio"]
        paso = 1.5 * radio              # distancia entre sitios trisectoriales
        k = int(BUSQUEDA * paso / PX)
        val = valido_borde if zona == 4 else valido
        for x, y in red_triangular(caja, paso, origen):
            f, c = a_pixel(x, y, t)
            if not (0 <= f < zonas.shape[0] and 0 <= c < zonas.shape[1]):
                motivos["fuera de la malla"] += 1
                continue
            z_pto = zonas[f, c] if calculo[f, c] else -1
            if zona < 4 and z_pto != zona:
                continue
            if zona == 4 and not (calculo[f, c] and zonas[f, c] == 0):
                continue
            movido = False
            if not val[f, c]:
                f0, f1, c0, c1 = max(f - k, 0), min(f + k + 1, zonas.shape[0]), max(c - k, 0), min(c + k + 1, zonas.shape[1])
                ok = val[f0:f1, c0:c1] & (zonas[f0:f1, c0:c1] == (zona if zona < 4 else 0))
                if not ok.any():
                    motivos["sin punto válido cerca"] += 1
                    continue
                ff, cc = np.nonzero(ok)
                ff, cc = ff + f0, cc + c0
                i = np.argmin((ff - f) ** 2 + (cc - c) ** 2)
                f, c = int(ff[i]), int(cc[i])
                x, y = t.c + (c + 0.5) * PX, t.f - (f + 0.5) * PX
                movido = True
            if arbol is not None and arbol.query([x, y])[0] < SEPARACION * paso:
                motivos["muy cerca de otra torre"] += 1
                continue
            aceptados.append((x, y, zona, movido))
            coords = np.vstack([coords, [x, y]])
            arbol = cKDTree(coords)
    return aceptados, motivos


def main():
    radios = leer_radios()
    zonas, t = leer("zonas_25.tif")
    calculo = leer("mascara_calculo_25.tif")[0] == 1
    dem = leer("dem_utm25.tif")[0]
    pend = leer("pendiente_utm25.tif")[0]
    clutter = leer("clutter_utm25.tif")[0]
    assert zonas.shape == dem.shape == pend.shape == clutter.shape, "Los rasters no tienen el mismo tamaño"
    valido = (dem != -9999) & (pend != -9999) & (pend <= PEND_MAX) & ~np.isin(clutter, CLASES_MALAS) & calculo
    valido_borde = valido & (dem <= ELEV_MAX_BORDE)
    print(f"Píxeles válidos para una torre: {100 * valido[zonas > 0].mean():.1f} % de la zona de diseño "
          f"(pendiente <= {PEND_MAX:.0f} %, sin agua ni humedal)")
    tr = Transformer.from_crs(CRS, 4326, always_xy=True)
    todos = []
    for capa in ("LTE", "NR"):
        print(f"\n===== {capa} =====")
        rz = radios[capa]
        print("  Radios del Excel (m): " + ", ".join(f"Z{z} {rz[z]['radio']:.0f}" for z in (1, 2, 3)))
        sitios, motivos = colocar(capa, rz, zonas, valido, valido_borde, calculo, t, dem, pend)
        filas = []
        for n, (x, y, z, mov) in enumerate(sitios, 1):
            f, c = a_pixel(x, y, t)
            lon, lat = tr.transform(x, y)
            filas.append({"id": f"{capa}_{n:03d}", "capa": capa, "zona": z if z < 4 else 0, "dentro_diseno": z < 4,
                          "x_utm": round(x, 1), "y_utm": round(y, 1), "lon": round(lon, 6), "lat": round(lat, 6),
                          "elev_m": round(float(dem[f, c]), 1), "pend_pct": round(float(pend[f, c]), 1),
                          "movido": mov, "geometry": Point(x, y)})
        g = gpd.GeoDataFrame(filas, crs=CRS)
        print("  Sitios en la zona de diseño por zona (red | cobertura del Excel | finales del Excel):")
        for z in (1, 2, 3):
            print(f"    Z{z}: {(g.zona == z).sum():4d} | {rz[z]['n_cob']:4d} | {rz[z]['n_fin']:4d}")
        dentro = g[g.dentro_diseno]
        print(f"  Total diseño: {len(dentro)} | Total en la zona de cálculo (con borde): {len(g)}")
        print(f"  Sitios movidos para evitar agua o pendiente: {int(g.movido.sum())}")
        for m, n in motivos.items():
            if n:
                print(f"  Puntos descartados ({m}): {n}")
        xy = np.column_stack([g.x_utm, g.y_utm])
        d, _ = cKDTree(xy).query(xy, k=2)
        for z in (1, 2, 3):
            m = (g.zona == z).values
            if m.sum() > 1:
                print(f"  Distancia al vecino más cercano en Z{z}: mediana {np.median(d[m, 1]):.0f} m "
                      f"(teórica {1.5 * rz[z]['radio']:.0f} m), mínima {d[m, 1].min():.0f} m")
        print(f"  Sitios del borde sobre {ELEV_MAX_BORDE:.0f} m: {int(((~g.dentro_diseno) & (g.elev_m > ELEV_MAX_BORDE)).sum())}")
        print(f"  Elevación de los sitios: {g.elev_m.min():.0f} / {g.elev_m.mean():.0f} / {g.elev_m.max():.0f} m")
        print(f"  Sitios con pendiente > 15 %: {100 * (g.pend_pct > 15).mean():.1f} %")
        salida = DATOS / f"sitios_{capa}.gpkg"
        if salida.exists():
            salida.unlink()
        g.to_file(salida, layer="sitios", driver="GPKG")
        g.drop(columns="geometry").to_csv(DATOS / f"sitios_{capa}.csv", index=False)
        todos.append(g)

        filas_, cols_ = np.nonzero(calculo)
        f0, f1, c0, c1 = filas_.min(), filas_.max() + 1, cols_.min(), cols_.max() + 1
        ext = [t.c + c0 * PX, t.c + c1 * PX, t.f - f1 * PX, t.f - f0 * PX]
        fig, ax = plt.subplots(figsize=(11, 9))
        ax.imshow(np.ma.masked_equal(zonas[f0:f1, c0:c1], 0), cmap=ListedColormap(["#d7191c", "#fdae61", "#ffffbf"]),
                  vmin=1, vmax=3, alpha=0.6, extent=ext, interpolation="nearest")
        ax.imshow(np.ma.masked_where(valido[f0:f1, c0:c1] | ~calculo[f0:f1, c0:c1], np.ones((f1 - f0, c1 - c0))),
                  cmap=ListedColormap(["#4a90d9"]), alpha=0.35, extent=ext, interpolation="nearest")
        ax.scatter(g.x_utm[g.dentro_diseno], g.y_utm[g.dentro_diseno], s=7, c="black")
        ax.scatter(g.x_utm[~g.dentro_diseno], g.y_utm[~g.dentro_diseno], s=7, c="gray")
        ax.set_title(f"Sitios {capa}: {len(dentro)} en la zona de diseño, {len(g)} con borde (azul = no apto para torre)")
        ax.set_aspect("equal")
        fig.savefig(DATOS / f"vista_sitios_{capa}.png", dpi=150, bbox_inches="tight")
        plt.close(fig)
    print("\nGuardado: sitios_LTE.gpkg, sitios_NR.gpkg, sus CSV y vista_sitios_LTE.png / vista_sitios_NR.png (carpeta datos)")


if __name__ == "__main__":
    main()
