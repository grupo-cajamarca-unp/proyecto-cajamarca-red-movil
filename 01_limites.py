"""Paso 1: descarga de OpenStreetMap los límites de los distritos de Cajamarca y Los Baños del Inca."""
import time
from pathlib import Path

import geopandas as gpd
import requests
from shapely.geometry import Point, shape

DATOS = Path(__file__).resolve().parent / "datos"
URL = "https://nominatim.openstreetmap.org/search"
CABECERA = {"User-Agent": "proyecto-universitario-cajamarca/1.0 (curso Comunicaciones Moviles)"}
UTM = 32717  # WGS 84 / UTM zona 17 Sur

# nombre: (texto de búsqueda, punto (lon, lat) APROXIMADO dentro del distrito)
DISTRITOS = {
    "Cajamarca": ("Cajamarca, Cajamarca, Peru", (-78.5130, -7.1635)),
    "Los Baños del Inca": ("Los Baños del Inca, Cajamarca, Peru", (-78.4647, -7.1633)),
}
# Rango de área plausible de un distrito: descarta la provincia (mucho mayor) y el casco urbano (menor)
AREA_MIN, AREA_MAX = 150, 600  # km2


def buscar(nombre, consulta, punto):
    r = requests.get(URL, headers=CABECERA, timeout=60,
                     params={"q": consulta, "format": "jsonv2", "polygon_geojson": 1, "limit": 20})
    r.raise_for_status()
    validos, vistos = [], []
    for it in r.json():
        g = it.get("geojson", {})
        if g.get("type") not in ("Polygon", "MultiPolygon"):
            continue
        geom = shape(g)
        area = gpd.GeoSeries([geom], crs=4326).to_crs(UTM).area.iloc[0] / 1e6
        vistos.append(f"   {area:10.1f} km2 | {it.get('display_name')}")
        if geom.contains(Point(punto)) and AREA_MIN <= area <= AREA_MAX:
            validos.append((area, it, geom))
    if not validos:
        raise SystemExit(f"No encontré el distrito '{nombre}'. Polígonos recibidos:\n"
                         + ("\n".join(vistos) or "   ninguno")
                         + "\nCopia este mensaje y envíalo para revisarlo.")
    area, it, geom = min(validos, key=lambda v: v[0])
    print(f"{nombre}: {area:.1f} km2 | OSM {it.get('osm_type')} {it.get('osm_id')}\n   {it.get('display_name')}")
    return {"distrito": nombre, "osm_id": it.get("osm_id"), "area_km2": round(area, 2), "geometry": geom}


def main():
    DATOS.mkdir(exist_ok=True)
    filas = []
    for nombre, (consulta, punto) in DISTRITOS.items():
        filas.append(buscar(nombre, consulta, punto))
        time.sleep(1.5)  # Nominatim pide como máximo 1 consulta por segundo
    if filas[0]["osm_id"] == filas[1]["osm_id"]:
        raise SystemExit("Las dos búsquedas devolvieron el mismo polígono. Envía la salida para revisarlo.")
    gdf = gpd.GeoDataFrame(filas, crs=4326)
    salida = DATOS / "distritos.gpkg"
    gdf.to_file(salida, layer="distritos", driver="GPKG")
    print(f"\nUnión de los dos distritos: {gdf.area_km2.sum():.1f} km2")
    print("OJO: esto es el límite administrativo, NO la zona urbana de diseño (55 km2 en la ficha).")
    print("Guardado:", salida)


if __name__ == "__main__":
    main()
