"""Paso 2: descarga solo la ventana de Cajamarca de ESA WorldCover (uso del suelo) y Copernicus GLO-30 (relieve)."""
import math
from pathlib import Path

import geopandas as gpd
import rasterio
from rasterio.merge import merge

DATOS = Path(__file__).resolve().parent / "datos"
MARGEN = 0.04  # grados (unos 4 km) alrededor de los distritos
WC_BASE = "/vsicurl/https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map"
DEM_BASE = "/vsicurl/https://copernicus-dem-30m.s3.amazonaws.com"


def etiqueta(lat, lon):
    return ("N" if lat >= 0 else "S", abs(lat), "E" if lon >= 0 else "W", abs(lon))


def url_worldcover(lat, lon):  # hojas de 3 x 3 grados, nombradas por su esquina suroeste
    ns, a, ew, o = etiqueta(lat, lon)
    return f"{WC_BASE}/ESA_WorldCover_10m_2021_v200_{ns}{a:02d}{ew}{o:03d}_Map.tif"


def url_dem(lat, lon):  # hojas de 1 x 1 grado, nombradas por su esquina suroeste
    ns, a, ew, o = etiqueta(lat, lon)
    n = f"Copernicus_DSM_COG_10_{ns}{a:02d}_00_{ew}{o:03d}_00_DEM"
    return f"{DEM_BASE}/{n}/{n}.tif"


def hojas(minimo, maximo, paso):
    return range(math.floor(minimo / paso) * paso, math.floor(maximo / paso) * paso + 1, paso)


def descargar(nombre, funcion_url, paso, limites, salida):
    oeste, sur, este, norte = limites
    urls = [funcion_url(la, lo) for la in hojas(sur, norte, paso) for lo in hojas(oeste, este, paso)]
    print(f"\n{nombre}: {len(urls)} hoja(s)")
    for u in urls:
        print("  ", u.split("/")[-1])
    fuentes = [rasterio.open(u) for u in urls]
    try:
        datos, transform = merge(fuentes, bounds=limites)
        perfil = fuentes[0].profile.copy()
    finally:
        for f in fuentes:
            f.close()
    for k in ("blockxsize", "blockysize", "tiled", "interleave"):
        perfil.pop(k, None)
    perfil.update(driver="GTiff", height=datos.shape[1], width=datos.shape[2],
                  transform=transform, compress="deflate")
    with rasterio.open(salida, "w", **perfil) as dst:
        dst.write(datos)
    print(f"   Guardado: {salida} ({datos.shape[2]} x {datos.shape[1]} píxeles, "
          f"valores {datos.min():.0f} a {datos.max():.0f})")


def main():
    d = gpd.read_file(DATOS / "distritos.gpkg", layer="distritos").to_crs(4326)
    o, s, e, n = d.total_bounds
    limites = (o - MARGEN, s - MARGEN, e + MARGEN, n + MARGEN)
    print("Ventana lon/lat:", [round(float(v), 4) for v in limites])
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_MAX_RETRY=3, GDAL_HTTP_RETRY_DELAY=3):
        descargar("ESA WorldCover 2021", url_worldcover, 3, limites, DATOS / "worldcover_cajamarca.tif")
        descargar("Copernicus DEM GLO-30", url_dem, 1, limites, DATOS / "dem_cajamarca.tif")


if __name__ == "__main__":
    main()
