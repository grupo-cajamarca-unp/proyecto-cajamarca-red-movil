"""Paso 3: pasa todo a UTM 17S (EPSG:32717), calcula la pendiente y resume suelo y relieve."""
import math
from pathlib import Path

import geopandas as gpd
import numpy as np
import rasterio
from rasterio.features import rasterize
from rasterio.transform import from_origin
from rasterio.warp import Resampling, reproject, transform_bounds

DATOS = Path(__file__).resolve().parent / "datos"
CRS = "EPSG:32717"
CLASES = {10: ("Arbolado", (0, 100, 0)), 20: ("Arbustos", (255, 187, 34)), 30: ("Pastizal", (255, 255, 76)),
          40: ("Cultivo", (240, 150, 255)), 50: ("Construido", (250, 0, 0)), 60: ("Suelo desnudo", (180, 180, 180)),
          70: ("Nieve/hielo", (240, 240, 240)), 80: ("Agua", (0, 100, 200)), 90: ("Humedal", (0, 150, 160)),
          95: ("Manglar", (0, 207, 117)), 100: ("Musgo/liquen", (250, 230, 160))}


def malla(limites, px):
    """Malla alineada a múltiplos de 50 m para que las rejillas de 10 m y 25 m coincidan en el borde."""
    x0, y0 = (math.floor(v / 50) * 50 for v in limites[:2])
    x1, y1 = (math.ceil(v / 50) * 50 for v in limites[2:])
    return from_origin(x0, y1, px, px), int(round((y1 - y0) / px)), int(round((x1 - x0) / px))


def a_utm(origen, limites, px, metodo, dtype, nodata):
    transform, alto, ancho = malla(limites, px)
    salida = np.full((alto, ancho), nodata, dtype=dtype)
    with rasterio.open(origen) as src:
        reproject(source=rasterio.band(src, 1), destination=salida, dst_transform=transform,
                  dst_crs=CRS, dst_nodata=nodata, resampling=metodo)
    return salida, transform


def guardar(nombre, arr, transform, nodata, colores=False):
    with rasterio.open(DATOS / nombre, "w", driver="GTiff", height=arr.shape[0], width=arr.shape[1], count=1,
                       dtype=arr.dtype, crs=CRS, transform=transform, nodata=nodata, compress="deflate") as dst:
        dst.write(arr, 1)
        if colores:
            dst.write_colormap(1, {k: v[1] + (255,) for k, v in CLASES.items()})
    print("Guardado:", nombre)


def mascara(geoms, forma, transform):
    return rasterize(geoms, out_shape=forma, transform=transform, fill=0, default_value=1, dtype="uint8") == 1


def main():
    dist = gpd.read_file(DATOS / "distritos.gpkg", layer="distritos").to_crs(CRS)
    dist.to_file(DATOS / "distritos_utm.gpkg", layer="distritos", driver="GPKG")
    with rasterio.open(DATOS / "dem_cajamarca.tif") as s:
        ventana = transform_bounds(s.crs, CRS, *s.bounds)
    b = dist.total_bounds
    # distritos + 3 km, sin salirse de lo descargado
    limites = (max(b[0] - 3000, ventana[0] + 200), max(b[1] - 3000, ventana[1] + 200),
               min(b[2] + 3000, ventana[2] - 200), min(b[3] + 3000, ventana[3] - 200))

    wc, t10 = a_utm(DATOS / "worldcover_cajamarca.tif", limites, 10, Resampling.nearest, "uint8", 0)
    guardar("worldcover_utm10.tif", wc, t10, 0, colores=True)
    dem, t25 = a_utm(DATOS / "dem_cajamarca.tif", limites, 25, Resampling.bilinear, "float32", -9999)
    guardar("dem_utm25.tif", dem, t25, -9999)

    z = np.where(dem == -9999, np.nan, dem)
    gy, gx = np.gradient(z, 25.0)
    pend = (100 * np.hypot(gx, gy)).astype("float32")
    pend[~np.isfinite(pend)] = -9999
    guardar("pendiente_utm25.tif", pend, t25, -9999)

    dentro = mascara(dist.geometry, wc.shape, t10)
    solo = np.where(dentro, wc, 0).astype("uint8")
    guardar("worldcover_distritos_utm10.tif", solo, t10, 0, colores=True)

    km2 = 100 / 1e6  # un píxel de 10 m x 10 m
    print("\n=== USO DEL SUELO dentro de los dos distritos ===")
    total = (solo > 0).sum()
    for c, n in zip(*np.unique(solo[solo > 0], return_counts=True)):
        print(f"  {CLASES.get(int(c), ('?',))[0]:14s} {n * km2:8.1f} km2  {100 * n / total:5.1f} %")

    print("\n=== SUELO CONSTRUIDO por distrito ===")
    suma = 0.0
    for _, f in dist.iterrows():
        a = ((wc == 50) & mascara([f.geometry], wc.shape, t10)).sum() * km2
        suma += a
        print(f"  {f['distrito']:20s} {a:6.1f} km2")
    print(f"  {'TOTAL':20s} {suma:6.1f} km2   (la ficha indica 55 km2 de área urbana)")

    # Relieve donde hay construcción (malla de 25 m)
    d25 = mascara(dist.geometry, dem.shape, t25)
    wc25 = np.zeros(dem.shape, dtype="uint8")
    reproject(source=solo, destination=wc25, src_transform=t10, src_crs=CRS, src_nodata=0,
              dst_transform=t25, dst_crs=CRS, dst_nodata=0, resampling=Resampling.mode)
    for titulo, m in (("Dos distritos completos", d25), ("Solo suelo construido", d25 & (wc25 == 50))):
        m = m & (dem != -9999)
        if not m.any():
            continue
        p = pend[m & (pend != -9999)]
        print(f"\n=== RELIEVE: {titulo} ===")
        print("  Elevación mín / media / máx: %.0f / %.0f / %.0f m" % (dem[m].min(), dem[m].mean(), dem[m].max()))
        print("  Pendiente mediana: %.1f %% | área con pendiente > 15 %%: %.1f %%"
              % (np.median(p), 100 * np.mean(p > 15)))
    print("\nNota: GLO-30 es un modelo de SUPERFICIE (incluye edificios y árboles).")


if __name__ == "__main__":
    main()
