"""Paso 4: zona de diseño (55 km2), zona de cálculo y zonas Z1/Z2/Z3.

Método: se calcula la densidad de suelo construido alrededor de cada píxel y se busca el nivel
de densidad cuyo contorno, conectado a los centros de Cajamarca y Baños del Inca, encierra el
área de la ficha. Así quedan fuera las construcciones aisladas y lejanas.
"""
from pathlib import Path

import geopandas as gpd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import rasterio
from matplotlib.colors import LightSource, ListedColormap
from matplotlib.patches import Patch
from pyproj import Transformer
from rasterio.features import rasterize, shapes
from rasterio.warp import Resampling, reproject
from scipy import ndimage as ndi
from shapely.geometry import shape

DATOS = Path(__file__).resolve().parent / "datos"
CRS = "EPSG:32717"
AREA_OBJETIVO = 55.0      # km2, ficha de asignación
SIGMA_M = 300.0           # m, suavizado de la densidad para el contorno (SUPUESTO de diseño)
BUFFER_M = 2000.0         # m, borde extra para la zona de cálculo (SUPUESTO de diseño)
SIGMA_ZONAS_M = 250.0     # m, suavizado para Z1/Z2/Z3 (SUPUESTO)
UMBRAL_Z1 = 0.65          # Z1: densidad construida >= este valor (SUPUESTO, se revisa con el mapa)
UMBRAL_Z3 = 0.30          # Z3: densidad construida < este valor (SUPUESTO)
CENTROS = {"Cajamarca": (-78.5130, -7.1635), "Baños del Inca": (-78.4647, -7.1633)}  # puntos aproximados
KM2_10, KM2_25 = 1e-4, 625e-6


def raster_mascara(geoms, forma, transform):
    return rasterize(geoms, out_shape=forma, transform=transform, fill=0, default_value=1, dtype="uint8") == 1


def densidad(construido, sigma_m, px):
    return ndi.gaussian_filter(construido.astype("float32"), sigma=sigma_m / px)


def semillas(dens, transform, px):
    """Píxel más denso a menos de 800 m de cada centro."""
    tr = Transformer.from_crs(4326, CRS, always_xy=True)
    r = int(800 / px)
    puntos = []
    for nombre, (lon, lat) in CENTROS.items():
        x, y = tr.transform(lon, lat)
        col, fil = (int(v) for v in ~transform * (x, y))
        v = dens[fil - r:fil + r + 1, col - r:col + r + 1]
        i, j = np.unravel_index(np.argmax(v), v.shape)
        puntos.append((fil - r + i, col - r + j))
        print(f"  Centro {nombre}: densidad construida {v[i, j]:.2f}")
    return puntos


def contorno(dens, umbral, puntos, dentro):
    etiquetas, _ = ndi.label((dens >= umbral) & dentro, structure=np.ones((3, 3)))
    ids = {etiquetas[p] for p in puntos} - {0}
    zona = np.isin(etiquetas, list(ids))
    return ndi.binary_fill_holes(zona) & dentro


def calibrar(dens, puntos, dentro):
    bajo, alto = 0.001, min(float(dens[p]) for p in puntos)
    if contorno(dens, bajo, puntos, dentro).sum() * KM2_10 < AREA_OBJETIVO:
        raise SystemExit("Ni con el umbral mínimo se llega al área objetivo. Envía esta salida.")
    mejor = None
    for _ in range(25):  # búsqueda binaria: a menor umbral, mayor área
        medio = (bajo + alto) / 2
        zona = contorno(dens, medio, puntos, dentro)
        area = zona.sum() * KM2_10
        if mejor is None or abs(area - AREA_OBJETIVO) < abs(mejor[1] - AREA_OBJETIVO):
            mejor = (medio, area, zona)
        if area > AREA_OBJETIVO:
            bajo = medio
        else:
            alto = medio
    return mejor


def a_poligonos(arr, transform):
    filas = [{"zona": int(v), "geometry": shape(g)}
             for g, v in shapes(arr.astype("uint8"), mask=arr > 0, transform=transform, connectivity=8)]
    g = gpd.GeoDataFrame(filas, crs=CRS)
    g["geometry"] = g.geometry.buffer(0)
    g = g.dissolve(by="zona").reset_index()
    g["area_km2"] = (g.area / 1e6).round(2)
    return g


def main():
    with rasterio.open(DATOS / "worldcover_utm10.tif") as s:
        wc, t10 = s.read(1), s.transform
    with rasterio.open(DATOS / "dem_utm25.tif") as s:
        dem, t25, perfil = s.read(1), s.transform, s.profile
    with rasterio.open(DATOS / "pendiente_utm25.tif") as s:
        pend = s.read(1)
    dist = gpd.read_file(DATOS / "distritos_utm.gpkg", layer="distritos")
    dentro = raster_mascara(dist.geometry, wc.shape, t10)
    construido = (wc == 50) & dentro

    print("1) Calibración de la zona de diseño")
    dens = densidad(construido, SIGMA_M, 10)
    puntos = semillas(dens, t10, 10)
    umbral, area, diseno = calibrar(dens, puntos, dentro)
    print(f"  Umbral de densidad: {umbral:.3f} | área: {area:.2f} km2 "
          f"(error {100 * (area / AREA_OBJETIVO - 1):+.1f} %)")
    print(f"  Construido dentro: {(construido & diseno).sum() * KM2_10:.1f} de {construido.sum() * KM2_10:.1f} km2")
    _, partes = ndi.label(diseno, structure=np.ones((3, 3)))
    print(f"  Número de manchas: {partes}")

    print("\n2) Robustez: cuánto cambia la zona si cambia el suavizado")
    for sg in (200.0, 400.0):
        d2 = densidad(construido, sg, 10)
        u2, a2, z2 = calibrar(d2, semillas(d2, t10, 10), dentro)
        print(f"  sigma {sg:.0f} m: umbral {u2:.3f}, área {a2:.2f} km2, "
              f"coincidencia con la zona base {100 * (z2 & diseno).sum() / (z2 | diseno).sum():.1f} %")

    gd = a_poligonos(diseno, t10)
    gc = gpd.GeoDataFrame({"zona": [1]}, geometry=[gd.geometry.union_all().buffer(BUFFER_M)], crs=CRS)
    gc["area_km2"] = (gc.area / 1e6).round(2)

    # Todo lo siguiente en la malla de 25 m (la misma del relieve)
    forma = dem.shape
    m_dis = raster_mascara(gd.geometry, forma, t25)
    m_cal = raster_mascara(gc.geometry, forma, t25)
    clutter = np.zeros(forma, dtype="uint8")
    reproject(source=wc, destination=clutter, src_transform=t10, src_crs=CRS, src_nodata=0,
              dst_transform=t25, dst_crs=CRS, dst_nodata=0, resampling=Resampling.mode)
    frac = np.zeros(forma, dtype="float32")
    reproject(source=(wc == 50).astype("float32"), destination=frac, src_transform=t10, src_crs=CRS,
              dst_transform=t25, dst_crs=CRS, resampling=Resampling.average)
    frac = ndi.gaussian_filter(frac, sigma=SIGMA_ZONAS_M / 25)
    zonas = np.where(frac >= UMBRAL_Z1, 1, np.where(frac < UMBRAL_Z3, 3, 2)).astype("uint8")
    zonas = ndi.median_filter(zonas, size=7)
    zonas[~m_dis] = 0

    print("\n3) Zonas dentro de la zona de diseño")
    total = m_dis.sum()
    for z, nombre in ((1, "Z1 núcleo denso"), (2, "Z2 urbano"), (3, "Z3 periurbano")):
        m = zonas == z
        if not m.any():
            print(f"  {nombre:16s}    0.0 km2")
            continue
        print(f"  {nombre:16s} {m.sum() * KM2_25:6.1f} km2  {100 * m.sum() / total:5.1f} %  "
              f"| elevación media {dem[m].mean():.0f} m | pendiente > 15 %: {100 * np.mean(pend[m] > 15):.1f} %")
    print("  Sensibilidad del umbral de Z1 (área con densidad >= umbral):")
    for u in (0.55, 0.60, 0.65, 0.70, 0.75):
        print(f"    {u:.2f}: {((frac >= u) & m_dis).sum() * KM2_25:5.1f} km2")

    print("\n4) Control")
    print(f"  Zona de diseño: {gd.area.sum() / 1e6:.2f} km2 | zona de cálculo: {gc.area.sum() / 1e6:.2f} km2")
    print("  Elevación en diseño mín / media / máx: %.0f / %.0f / %.0f m"
          % (dem[m_dis].min(), dem[m_dis].mean(), dem[m_dis].max()))
    print("  Pendiente > 15 %% en diseño: %.1f %%" % (100 * np.mean(pend[m_dis] > 15)))
    sin_dato = (dem[m_cal] == -9999).sum()
    print("  Píxeles sin relieve en la zona de cálculo:", int(sin_dato))

    salida = DATOS / "zonas.gpkg"
    if salida.exists():
        salida.unlink()
    gd.to_file(salida, layer="zona_diseno", driver="GPKG")
    gc.to_file(salida, layer="zona_calculo", driver="GPKG")
    a_poligonos(zonas, t25).to_file(salida, layer="zonas_Z1_Z2_Z3", driver="GPKG")
    perfil.update(dtype="uint8", nodata=0, compress="deflate")
    for nombre, arr in (("mascara_diseno_25.tif", m_dis), ("mascara_calculo_25.tif", m_cal),
                        ("zonas_25.tif", zonas), ("clutter_utm25.tif", clutter)):
        with rasterio.open(DATOS / nombre, "w", **perfil) as dst:
            dst.write(arr.astype("uint8"), 1)

    # Vista rápida para revisar el resultado
    filas, cols = np.nonzero(m_cal)
    f0, f1 = max(filas.min() - 40, 0), min(filas.max() + 40, forma[0])
    c0, c1 = max(cols.min() - 40, 0), min(cols.max() + 40, forma[1])
    ext = [t25.c + c0 * 25, t25.c + c1 * 25, t25.f - f1 * 25, t25.f - f0 * 25]
    z = dem[f0:f1, c0:c1].astype(float)
    z[z == -9999] = np.nanmedian(z[z != -9999])
    fig, ax = plt.subplots(figsize=(11, 9))
    ax.imshow(LightSource(315, 45).hillshade(z, vert_exag=2, dx=25, dy=25), cmap="gray", extent=ext)
    colores = ["#d7191c", "#fdae61", "#ffffbf"]
    ax.imshow(np.ma.masked_equal(zonas[f0:f1, c0:c1], 0), cmap=ListedColormap(colores),
              vmin=1, vmax=3, alpha=0.65, extent=ext, interpolation="nearest")
    gd.boundary.plot(ax=ax, color="black", linewidth=1.3)
    gc.boundary.plot(ax=ax, color="blue", linewidth=1.2, linestyle="--")
    ax.set_xlim(ext[0], ext[1]); ax.set_ylim(ext[2], ext[3])
    ax.legend(handles=[Patch(color=c, label=n) for c, n in zip(colores, ("Z1", "Z2", "Z3"))]
              + [Patch(fill=False, ec="black", label="Diseño"), Patch(fill=False, ec="blue", ls="--", label="Cálculo")])
    ax.set_title(f"Cajamarca: zona de diseño {gd.area.sum() / 1e6:.1f} km² (UTM 17S)")
    fig.savefig(DATOS / "vista_zona_diseno.png", dpi=150, bbox_inches="tight")
    print("\nGuardado: zonas.gpkg, 4 rasters de 25 m y vista_zona_diseno.png")


if __name__ == "__main__":
    main()
