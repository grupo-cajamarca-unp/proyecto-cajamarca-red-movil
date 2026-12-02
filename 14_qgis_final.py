"""Paso 14: proyecto final de QGIS de Cajamarca (cajamarca_final.qgz) con la red optimizada y sus resultados.

SE EJECUTA DENTRO DE QGIS (Consola de Python), no en la terminal de VS Code. Antes: Proyecto > Nuevo.
Carga las capas base, los sitios y sectores optimizados (LTE y NR), los sitios nuevos, las zonas débiles, los mapas
de RSRP y SINR (antes y después), el plan de radio (puntos por Tracking Area) y OpenStreetMap.
Las capas que no existan se omiten con un aviso.
"""
import os

from qgis.core import (QgsCategorizedSymbolRenderer, QgsColorRampShader, QgsCoordinateReferenceSystem, QgsFillSymbol,
                       QgsHillshadeRenderer, QgsMarkerSymbol, QgsProject, QgsRasterLayer, QgsRasterShader,
                       QgsReferencedRectangle, QgsRendererCategory, QgsSingleBandPseudoColorRenderer,
                       QgsSingleSymbolRenderer, QgsSymbol, QgsVectorLayer)
from qgis.PyQt.QtGui import QColor

BASE = os.environ.get("CAJAMARCA_BASE", r"E:\proyecto_cajamarca")
DATOS = os.path.join(BASE, "datos")
SALIDA = os.path.join(BASE, "cajamarca_final.qgz")


def existe(*partes):
    ruta = os.path.join(DATOS, *partes)
    if not os.path.exists(ruta):
        print("Aviso: no encuentro", ruta, "(se omite esa capa)")
        return None
    return ruta


def vector(archivo, capa, titulo, subdir=""):
    ruta = existe(subdir, archivo) if subdir else existe(archivo)
    if not ruta:
        return None
    v = QgsVectorLayer(ruta + "|layername=" + capa, titulo, "ogr")
    if not v.isValid():
        print("Aviso: no se pudo cargar", titulo)
        return None
    return v


def raster(archivo, titulo, subdir=""):
    ruta = existe(subdir, archivo) if subdir else existe(archivo)
    if not ruta:
        return None
    r = QgsRasterLayer(ruta, titulo)
    if not r.isValid():
        print("Aviso: no se pudo cargar", titulo)
        return None
    return r


def borde(capa, color, ancho, linea="solid"):
    capa.setRenderer(QgsSingleSymbolRenderer(QgsFillSymbol.createSimple(
        {"style": "no", "outline_color": color, "outline_width": str(ancho), "outline_style": linea})))


def zonas_color(capa):
    cats = []
    for valor, color, texto in ((1, "215,25,28,255", "Z1 núcleo denso"), (2, "253,174,97,255", "Z2 urbano"),
                                (3, "255,255,150,255", "Z3 periurbano")):
        cats.append(QgsRendererCategory(valor, QgsFillSymbol.createSimple({"color": color, "outline_style": "no"}), texto))
    capa.setRenderer(QgsCategorizedSymbolRenderer("zona", cats))
    capa.setOpacity(0.45)


def pseudocolor(capa, pasos, minimo, maximo, opacidad=0.75):
    rampa = QgsColorRampShader(minimo, maximo)
    rampa.setColorRampType(QgsColorRampShader.Interpolated)
    rampa.setColorRampItemList([QgsColorRampShader.ColorRampItem(v, QColor(c), t) for v, c, t in pasos])
    sombreador = QgsRasterShader()
    sombreador.setRasterShaderFunction(rampa)
    r = QgsSingleBandPseudoColorRenderer(capa.dataProvider(), 1, sombreador)
    r.setClassificationMin(minimo)
    r.setClassificationMax(maximo)
    r.setOpacity(opacidad)
    capa.setRenderer(r)


RSRP = [(-120, "#d7191c", "-120 dBm"), (-105, "#fdae61", "-105 dBm"), (-95, "#ffffbf", "-95 dBm"),
        (-80, "#a6d96a", "-80 dBm"), (-60, "#1a9641", "-60 dBm")]
SINR = [(-10, "#440154", "-10 dB"), (0, "#3b528b", "0 dB"), (10, "#21918c", "10 dB"), (20, "#5ec962", "20 dB"),
        (30, "#fde725", "30 dB")]


def puntos(capa, color, tam, por_nuevo=False):
    if por_nuevo:
        cats = [QgsRendererCategory(False, QgsMarkerSymbol.createSimple({"name": "circle", "color": color, "size": str(tam),
                                                                          "outline_color": "black", "outline_width": "0.1"}), "Existente"),
                QgsRendererCategory(True, QgsMarkerSymbol.createSimple({"name": "star", "color": "255,0,0,255", "size": str(tam * 2.2),
                                                                        "outline_color": "black", "outline_width": "0.2"}), "Sitio nuevo")]
        capa.setRenderer(QgsCategorizedSymbolRenderer("nuevo", cats))
    else:
        capa.setRenderer(QgsSingleSymbolRenderer(QgsMarkerSymbol.createSimple(
            {"name": "circle", "color": color, "size": str(tam), "outline_color": "black", "outline_width": "0.1"})))


def por_valor(capa, campo):
    idx = capa.fields().indexOf(campo)
    cats = []
    for v in sorted(capa.uniqueValues(idx)):
        s = QgsSymbol.defaultSymbol(capa.geometryType())
        s.setColor(QColor.fromHsv((int(v) * 47) % 360, 200, 230))
        s.setSize(2.2)
        cats.append(QgsRendererCategory(v, s, str(v)))
    capa.setRenderer(QgsCategorizedSymbolRenderer(campo, cats))


def main():
    proyecto = QgsProject.instance()
    if proyecto.mapLayers():
        raise RuntimeError("Hay capas abiertas. Guarda tu trabajo, haz Proyecto > Nuevo y ejecuta otra vez.")
    utm = QgsCoordinateReferenceSystem("EPSG:32717")
    proyecto.setCrs(utm)
    lista = []   # (capa, visible), de arriba hacia abajo

    for capa in ("LTE", "NR"):
        nuevos = vector(f"sitios_nuevos_{capa}.gpkg", "transmisores", f"Sitios nuevos {capa}")
        if nuevos:
            puntos(nuevos, "255,0,0,255", 3.2)
            lista.append((nuevos, capa == "LTE"))
    for capa, vis in (("LTE", True), ("NR", False)):
        t = vector(f"transmisores_{capa}_opt.gpkg", "transmisores", f"Sectores {capa} optimizados")
        if t:
            puntos(t, "20,20,20,255" if capa == "LTE" else "0,90,200,255", 1.6, por_nuevo=True)
            lista.append((t, vis))
    for capa in ("LTE", "NR"):
        deb = vector(f"zonas_debiles_{capa}.gpkg", "manchas", f"Zonas débiles {capa} (red inicial)", f"sim_{capa}")
        if deb:
            deb.setRenderer(QgsSingleSymbolRenderer(QgsFillSymbol.createSimple(
                {"color": "255,0,255,90", "outline_color": "200,0,200,255", "outline_width": "0.3"})))
            lista.append((deb, False))
    for capa in ("LTE", "NR"):
        csv = existe(f"plan_radio_{capa}.csv")
        if csv:
            uri = "file:///" + csv.replace("\\", "/") + "?delimiter=,&xField=x_utm&yField=y_utm&crs=EPSG:32717"
            ta = QgsVectorLayer(uri, f"Sectores {capa} por Tracking Area", "delimitedtext")
            if ta.isValid():
                por_valor(ta, "ta")
                lista.append((ta, False))
    diseno = vector("zonas.gpkg", "zona_diseno", "Zona de diseño (55 km2)")
    if diseno:
        borde(diseno, "0,0,0,255", 0.8)
        lista.append((diseno, True))
    calculo = vector("zonas.gpkg", "zona_calculo", "Zona de cálculo")
    if calculo:
        borde(calculo, "0,60,220,255", 0.6, "dash")
        lista.append((calculo, True))
    zonas = vector("zonas.gpkg", "zonas_Z1_Z2_Z3", "Zonas Z1 / Z2 / Z3")
    if zonas:
        zonas_color(zonas)
        lista.append((zonas, False))
    for capa in ("LTE", "NR"):
        for carpeta, etiqueta, vis in ((f"sim_{capa}_opt", "optimizado", capa == "LTE"), (f"sim_{capa}", "red inicial", False)):
            for archivo, nombre, rampa, lo, hi in (("rsrp.tif", "RSRP", RSRP, -120, -60), ("sinr.tif", "SINR", SINR, -10, 30)):
                r = raster(archivo, f"{nombre} {capa} ({etiqueta})", carpeta)
                if r:
                    pseudocolor(r, rampa, lo, hi)
                    lista.append((r, vis and nombre == "RSRP"))
    sombra = raster("dem_utm25.tif", "Sombreado del relieve")
    if sombra:
        sombra.setRenderer(QgsHillshadeRenderer(sombra.dataProvider(), 1, 315, 45))
        sombra.renderer().setOpacity(0.35)
        lista.append((sombra, True))
    osm = QgsRasterLayer("type=xyz&url=https://tile.openstreetmap.org/{z}/{x}/{y}.png&zmax=19&zmin=0", "OpenStreetMap", "wms")
    if osm.isValid():
        lista.append((osm, True))
    else:
        print("Aviso: no se cargó OpenStreetMap; agrégalo desde XYZ Tiles.")

    raiz = proyecto.layerTreeRoot()
    for capa, visible in lista:
        proyecto.addMapLayer(capa, False)
        raiz.addLayer(capa).setItemVisibilityChecked(visible)
    if calculo:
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
