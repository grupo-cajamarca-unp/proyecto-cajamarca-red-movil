"""Paso 5: crea el proyecto de QGIS de Cajamarca con sus capas y estilos.

SE EJECUTA DENTRO DE QGIS (Consola de Python), no en la terminal de VS Code.
"""
import os

from qgis.core import (QgsCategorizedSymbolRenderer, QgsColorRampShader, QgsCoordinateReferenceSystem,
                       QgsFillSymbol, QgsHillshadeRenderer, QgsProject, QgsRasterBandStats, QgsRasterLayer,
                       QgsRasterShader, QgsReferencedRectangle, QgsRendererCategory,
                       QgsSingleBandPseudoColorRenderer, QgsSingleSymbolRenderer, QgsVectorLayer)
from qgis.PyQt.QtGui import QColor

BASE = os.environ.get("CAJAMARCA_BASE", r"E:\proyecto_cajamarca")
DATOS = os.path.join(BASE, "datos")
SALIDA = os.path.join(BASE, "cajamarca.qgz")


def revisar(capa):
    if not capa.isValid():
        raise RuntimeError("No se pudo cargar la capa: " + capa.name())
    return capa


def vector(archivo, nombre_capa, titulo):
    return revisar(QgsVectorLayer(os.path.join(DATOS, archivo) + "|layername=" + nombre_capa, titulo, "ogr"))


def raster(archivo, titulo):
    return revisar(QgsRasterLayer(os.path.join(DATOS, archivo), titulo))


def borde(capa, color, ancho, linea="solid"):
    s = QgsFillSymbol.createSimple({"style": "no", "outline_color": color, "outline_width": str(ancho),
                                    "outline_style": linea})
    capa.setRenderer(QgsSingleSymbolRenderer(s))


def zonas_color(capa):
    categorias = []
    for valor, color, texto in ((1, "215,25,28,255", "Z1 núcleo denso"), (2, "253,174,97,255", "Z2 urbano"),
                                (3, "255,255,150,255", "Z3 periurbano")):
        s = QgsFillSymbol.createSimple({"color": color, "outline_style": "no"})
        categorias.append(QgsRendererCategory(valor, s, texto))
    capa.setRenderer(QgsCategorizedSymbolRenderer("zona", categorias))
    capa.setOpacity(0.45)


def pseudocolor(capa, pasos, minimo, maximo):
    rampa = QgsColorRampShader(minimo, maximo)
    rampa.setColorRampType(QgsColorRampShader.Interpolated)
    rampa.setColorRampItemList([QgsColorRampShader.ColorRampItem(v, QColor(c), t) for v, c, t in pasos])
    sombreador = QgsRasterShader()
    sombreador.setRasterShaderFunction(rampa)
    r = QgsSingleBandPseudoColorRenderer(capa.dataProvider(), 1, sombreador)
    r.setClassificationMin(minimo)
    r.setClassificationMax(maximo)
    capa.setRenderer(r)


def main():
    proyecto = QgsProject.instance()
    if proyecto.mapLayers():
        raise RuntimeError("Hay capas abiertas. Guarda tu trabajo, haz Proyecto > Nuevo y ejecuta otra vez.")
    utm = QgsCoordinateReferenceSystem("EPSG:32717")
    proyecto.setCrs(utm)

    distritos = vector("distritos_utm.gpkg", "distritos", "Distritos")
    borde(distritos, "90,0,130,255", 0.5, "dot")
    diseno = vector("zonas.gpkg", "zona_diseno", "Zona de diseño (55 km2)")
    borde(diseno, "0,0,0,255", 0.8)
    calculo = vector("zonas.gpkg", "zona_calculo", "Zona de cálculo")
    borde(calculo, "0,60,220,255", 0.6, "dash")
    zonas = vector("zonas.gpkg", "zonas_Z1_Z2_Z3", "Zonas Z1 / Z2 / Z3")
    zonas_color(zonas)

    suelo = raster("worldcover_distritos_utm10.tif", "Uso del suelo (WorldCover 2021)")
    suelo.renderer().setOpacity(0.6)

    pendiente = raster("pendiente_utm25.tif", "Pendiente (%)")
    pseudocolor(pendiente, [(0, "#1a9641", "0 %"), (8, "#a6d96a", "8 %"), (15, "#ffffbf", "15 %"),
                            (30, "#fdae61", "30 %"), (60, "#d7191c", "60 % o más")], 0, 60)

    sombra = raster("dem_utm25.tif", "Sombreado del relieve")
    sombra.setRenderer(QgsHillshadeRenderer(sombra.dataProvider(), 1, 315, 45))
    sombra.renderer().setOpacity(0.35)

    relieve = raster("dem_utm25.tif", "Elevación (m)")
    est = relieve.dataProvider().bandStatistics(1, QgsRasterBandStats.Min | QgsRasterBandStats.Max)
    lo, hi = est.minimumValue, est.maximumValue
    colores = ["#2b83ba", "#abdda4", "#ffffbf", "#fdae61", "#8c510a"]
    pseudocolor(relieve, [(lo + (hi - lo) * i / 4, c, "%.0f m" % (lo + (hi - lo) * i / 4))
                          for i, c in enumerate(colores)], lo, hi)

    osm = QgsRasterLayer("type=xyz&url=https://tile.openstreetmap.org/{z}/{x}/{y}.png&zmax=19&zmin=0",
                         "OpenStreetMap", "wms")

    raiz = proyecto.layerTreeRoot()
    # (capa, visible), de arriba hacia abajo
    orden = [(distritos, False), (diseno, True), (calculo, True), (zonas, True), (suelo, False),
             (pendiente, False), (sombra, False), (relieve, False)]
    if osm.isValid():
        orden.append((osm, True))
    else:
        print("Aviso: no se cargó OpenStreetMap; agrégalo desde XYZ Tiles.")
    for capa, visible in orden:
        proyecto.addMapLayer(capa, False)
        raiz.addLayer(capa).setItemVisibilityChecked(visible)

    marco = calculo.extent()
    marco.scale(1.05)
    proyecto.viewSettings().setDefaultViewExtent(QgsReferencedRectangle(marco, utm))
    try:
        from qgis.utils import iface
        if iface:
            iface.mapCanvas().setExtent(marco)
            iface.mapCanvas().refresh()
    except ImportError:
        pass
    if not proyecto.write(SALIDA):
        raise RuntimeError("No se pudo guardar " + SALIDA)
    print("Proyecto guardado:", SALIDA, "| capas:", len(proyecto.mapLayers()))


main()
