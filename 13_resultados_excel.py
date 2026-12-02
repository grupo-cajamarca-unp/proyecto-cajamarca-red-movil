"""Paso 13: arma el Excel de resultados de la simulación de Cajamarca (Resultados_Simulacion_Cajamarca.xlsx).

Junta en un solo libro lo que dejaron los scripts 08 a 12: antes y después de la optimización, pruebas de
optimización, cobertura por rangos de RSRP y SINR, plan de radio, Tracking Areas, sensibilidad y la tabla completa de
sectores (coordenadas, azimut, tilt, PCI, PRACH y TAC). El balance de enlace con fórmulas sigue en
Planificacion_LinkBudget_Cajamarca_v1.xlsx; este libro no lo reemplaza.

SE EJECUTA EN LA TERMINAL DE VS CODE (con el entorno .venv activo), después del script 12:
    python 13_resultados_excel.py
"""
import os
from pathlib import Path

import numpy as np
import pandas as pd
import rasterio
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

BASE = Path(__file__).resolve().parent
DATOS = Path(os.environ.get("CAJAMARCA_DATOS", BASE / "datos"))
SALIDA = BASE / "Resultados_Simulacion_Cajamarca.xlsx"
CAPAS = ("LTE", "NR")
BINS_RSRP = [(-999, -120, "< -120"), (-120, -110, "-120 a -110"), (-110, -105, "-110 a -105"), (-105, -100, "-105 a -100"),
             (-100, -90, "-100 a -90"), (-90, -80, "-90 a -80"), (-80, 999, ">= -80")]
BINS_SINR = [(-999, -5, "< -5"), (-5, -3, "-5 a -3"), (-3, 0, "-3 a 0"), (0, 5, "0 a 5"), (5, 10, "5 a 10"),
             (10, 20, "10 a 20"), (20, 999, ">= 20")]

F = "Arial"
f_norm, f_bold = Font(name=F, size=10), Font(name=F, size=10, bold=True)
f_in, f_head = Font(name=F, size=10, color="0000FF"), Font(name=F, size=10, bold=True, color="FFFFFF")
f_title = Font(name=F, size=14, bold=True, color="1F3864")
fill_head, fill_sec = PatternFill("solid", fgColor="1F3864"), PatternFill("solid", fgColor="D9E1F2")
borde = Border(*(Side(style="thin", color="BFBFBF"),) * 4)


def leer(nombre):
    ruta = DATOS / nombre
    if not ruta.exists():
        print(f"  Aviso: falta {nombre}; esa parte se deja fuera.")
        return None
    return pd.read_csv(ruta)


def titulo(ws, texto, sub=None):
    ws["A1"].value, ws["A1"].font = texto, f_title
    if sub:
        ws["A2"].value, ws["A2"].font = sub, Font(name=F, size=9, italic=True, color="595959")


def encabezado(ws, fila, etiquetas, col=1):
    for i, t in enumerate(etiquetas):
        c = ws.cell(row=fila, column=col + i, value=t)
        c.font, c.fill, c.border = f_head, fill_head, borde
        c.alignment = Alignment(wrap_text=True, vertical="center")


def escribir(ws, fila, col, valor, fmt=None, entrada=False, negrita=False):
    if isinstance(valor, (np.integer,)):
        valor = int(valor)
    if isinstance(valor, (np.floating,)):
        valor = float(valor)
    c = ws.cell(row=fila, column=col, value=valor)
    c.font = f_bold if negrita else (f_in if entrada and isinstance(valor, (int, float)) else f_norm)
    c.border = borde
    if fmt:
        c.number_format = fmt
    return c


def tabla_df(ws, fila, df, formatos=None, titulo_tabla=None):
    if titulo_tabla:
        c = ws.cell(row=fila, column=1, value=titulo_tabla)
        c.font = f_bold
        for j in range(1, len(df.columns) + 1):
            ws.cell(row=fila, column=j).fill = fill_sec
        fila += 1
    encabezado(ws, fila, list(df.columns))
    for i, fila_df in enumerate(df.itertuples(index=False), fila + 1):
        for j, v in enumerate(fila_df, 1):
            escribir(ws, i, j, v, (formatos or {}).get(df.columns[j - 1]), entrada=True)
    return fila + len(df) + 2


def anchos(ws, lista):
    for i, w in enumerate(lista, 1):
        ws.column_dimensions[get_column_letter(i)].width = w


def sub(zonas, forma):
    """Adapta el raster de zonas (25 m) a la malla de un raster de simulación (25 m o 50 m)."""
    paso = max(1, int(round(zonas.shape[0] / forma[0])))
    return zonas[::paso, ::paso][:forma[0], :forma[1]]


def conteos(valores, mascara, bins):
    return [int(((valores >= a) & (valores < b) & mascara).sum()) for a, b, _ in bins]


def hoja_rangos(wb, nombre, variable, bins, cabecera):
    ws = wb.create_sheet(nombre)
    titulo(ws, f"Cobertura por rangos de {cabecera} (zona de diseño)",
           "Los conteos de píxeles de 25 m salen de los rasters de la simulación; los porcentajes son fórmulas.")
    anchos(ws, [18, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12])
    fila = 4
    zonas = rasterio.open(DATOS / "zonas_25.tif").read(1)
    for capa in CAPAS:
        ra, rd = DATOS / f"sim_{capa}" / f"{variable}.tif", DATOS / f"sim_{capa}_opt" / f"{variable}.tif"
        if not (ra.exists() and rd.exists()):
            print(f"  Aviso: faltan los rasters de {variable} de {capa}; se omite.")
            continue
        a, d = rasterio.open(ra).read(1), rasterio.open(rd).read(1)
        c = ws.cell(row=fila, column=1, value=f"{capa}: píxeles por rango")
        c.font = f_bold
        for j in range(1, 11):
            ws.cell(row=fila, column=j).fill = fill_sec
        fila += 1
        encabezado(ws, fila, [cabecera, "Antes (px)", "Después (px)", "Z1 después (px)", "Z2 después (px)", "Z3 después (px)",
                              "Antes (%)", "Después (%)", "Cambio (pts)"])
        ini = fila + 1
        za, zd = sub(zonas, a.shape), sub(zonas, d.shape)
        dis = (za > 0) & (a != -9999)
        dis_d = (zd > 0) & (d != -9999)
        ca, cd = conteos(a, dis, bins), conteos(d, dis_d, bins)
        cz = [conteos(d, (zd == z) & dis_d, bins) for z in (1, 2, 3)]
        fin = ini + len(bins) - 1
        for i, (_, _, et) in enumerate(bins):
            r = ini + i
            escribir(ws, r, 1, et)
            escribir(ws, r, 2, ca[i], "#,##0", True)
            escribir(ws, r, 3, cd[i], "#,##0", True)
            for k in range(3):
                escribir(ws, r, 4 + k, cz[k][i], "#,##0", True)
            escribir(ws, r, 7, f"=B{r}/SUM(B${ini}:B${fin})", "0.0%")
            escribir(ws, r, 8, f"=C{r}/SUM(C${ini}:C${fin})", "0.0%")
            escribir(ws, r, 9, f"=(H{r}-G{r})*100", "+0.0;-0.0;0.0")
        r = fin + 1
        escribir(ws, r, 1, "Total", negrita=True)
        for col in range(2, 7):
            L = get_column_letter(col)
            escribir(ws, r, col, f"=SUM({L}{ini}:{L}{fin})", "#,##0", negrita=True)
        fila = r + 3
    return ws


def main():
    wb = Workbook()
    ws = wb.active
    ws.title = "Leyenda"
    titulo(ws, "Resultados de la simulación: Cajamarca Urbana (Grupo 9)",
           "Generado por 13_resultados_excel.py con lo que dejaron los scripts 08 a 12. Texto azul = dato salido de la simulación.")
    anchos(ws, [30, 110])
    for i, (a, b) in enumerate([
            ("Antes_vs_Despues", "Indicadores de la red inicial y de la optimizada, en la malla de 25 m."),
            ("Optimizacion", "Pruebas de la optimización por etapas (giro de azimut, tilt, potencia y sitios nuevos), en malla de 50 m."),
            ("Rangos_RSRP, Rangos_SINR", "Porcentaje del área de diseño en cada rango, antes y después, y por zona."),
            ("Plan_radio", "Resumen de PCI, PRACH, Timing Advance y Tracking Areas."),
            ("Sensibilidad", "Cobertura de la red optimizada ante cambios de sigma, pérdidas, O2I y relieve (aproximación con el mejor servidor fijo)."),
            ("Anexo_sectores_LTE / _NR", "Tabla completa de sectores: coordenadas, azimut, tilt, PCI, PRACH y TAC."),
            ("Limitaciones", "Qué cubre y qué no cubre esta simulación."),
            ("Balance de enlace", "Está en Planificacion_LinkBudget_Cajamarca_v1.xlsx (con fórmulas); este libro no lo reemplaza.")], 4):
        escribir(ws, i, 1, a, negrita=True)
        escribir(ws, i, 2, b)

    # Antes y después
    ws = wb.create_sheet("Antes_vs_Despues")
    titulo(ws, "Antes y después de la optimización (malla de 25 m, zona de diseño)", "La columna Cambio es una fórmula.")
    anchos(ws, [38, 14, 14, 14])
    fila = 4
    for capa in CAPAS:
        df = leer(f"comparacion_{capa}.csv")
        if df is None:
            continue
        c = ws.cell(row=fila, column=1, value=capa)
        c.font = f_bold
        for j in range(1, 5):
            ws.cell(row=fila, column=j).fill = fill_sec
        encabezado(ws, fila + 1, ["Indicador", "Antes", "Después", "Cambio"])
        for i, r in enumerate(df.itertuples(index=False), fila + 2):
            escribir(ws, i, 1, r.indicador)
            escribir(ws, i, 2, float(r.antes), "#,##0.00", True)
            escribir(ws, i, 3, float(r.despues), "#,##0.00", True)
            escribir(ws, i, 4, f"=C{i}-B{i}", "+#,##0.00;-#,##0.00;0.00")
        fila += len(df) + 4

    # Optimización
    ws = wb.create_sheet("Optimizacion")
    titulo(ws, "Pruebas de la optimización (malla de 50 m)", "Aceptada = mejoró según la regla: primero la cobertura con sombra hasta el 95 %, luego el SINR.")
    anchos(ws, [8, 52, 14, 14, 12, 14, 12, 12, 14, 14, 11])
    fila = 4
    for capa in CAPAS:
        df = leer(f"optimizacion_{capa}.csv")
        if df is not None:
            fila = tabla_df(ws, fila, df, titulo_tabla=capa)

    hoja_rangos(wb, "Rangos_RSRP", "rsrp", BINS_RSRP, "RSRP (dBm)")
    hoja_rangos(wb, "Rangos_SINR", "sinr", BINS_SINR, "SINR (dB)")

    # Plan de radio
    ws = wb.create_sheet("Plan_radio")
    titulo(ws, "Plan de parámetros de radio", "PCI, PRACH, Timing Advance y Tracking Areas (script 11).")
    anchos(ws, [14, 12, 10, 10, 10, 10, 10, 10, 26, 10, 12, 12, 12, 12, 12, 12])
    fila = 4
    for capa in CAPAS:
        r = leer(f"plan_radio_resumen_{capa}.csv")
        if r is not None:
            fila = tabla_df(ws, fila, r, titulo_tabla=f"{capa}: resumen")
        t = leer(f"tracking_areas_{capa}.csv")
        if t is not None:
            fila = tabla_df(ws, fila, t, titulo_tabla=f"{capa}: Tracking Areas y lista de TA (TAL)")

    # Sensibilidad
    ws = wb.create_sheet("Sensibilidad")
    titulo(ws, "Sensibilidad de la red optimizada", "Aproximación: el mejor servidor de cada píxel se mantiene fijo.")
    anchos(ws, [68, 14, 14, 12, 14, 12, 14, 14, 14, 10])
    fila = 4
    for capa in CAPAS:
        df = leer(f"sensibilidad_{capa}.csv")
        if df is not None:
            fila = tabla_df(ws, fila, df, titulo_tabla=capa)

    # Anexos: sectores completos
    for capa in CAPAS:
        df = leer(f"plan_radio_{capa}.csv")
        if df is None:
            continue
        ws = wb.create_sheet(f"Anexo_sectores_{capa}")
        titulo(ws, f"Parámetros de ingeniería de los sectores {capa}", f"{len(df)} sectores; el último bloque de columnas es el plan de radio.")
        encabezado(ws, 4, list(df.columns))
        for i, fila_df in enumerate(df.itertuples(index=False), 5):
            for j, v in enumerate(fila_df, 1):
                c = ws.cell(row=i, column=j, value=(None if (isinstance(v, float) and np.isnan(v)) else (v.item() if hasattr(v, "item") else v)))
                c.font = f_norm
        for j in range(1, len(df.columns) + 1):
            ws.column_dimensions[get_column_letter(j)].width = 13
        ws.freeze_panes = "B5"
        ws.auto_filter.ref = f"A4:{get_column_letter(len(df.columns))}{4 + len(df)}"

    # Limitaciones
    ws = wb.create_sheet("Limitaciones")
    titulo(ws, "Limitaciones de la simulación")
    anchos(ws, [6, 120])
    lim = ["Sin calibración con mediciones de campo (drive test): el modelo es 3GPP TR 38.901 UMa (máx(LOS, NLOS)) tal cual.",
           "El relieve entra con difracción de un solo filo (ITU-R P.526) calculada con un modelo de superficie (Copernicus GLO-30) al que se le quitan edificios y árboles con una apertura morfológica; no hay modelo de múltiples filos.",
           "No hay clutter por píxel: la pérdida urbana es la del modelo y la pérdida O2I se aplica por zona (Z1 y Z2).",
           "El SINR se calcula a carga completa (todos los sectores transmiten en todos los recursos): es el caso más exigente.",
           "El throughput es el de un usuario con todos los bloques de recursos, con el límite de Shannon con eficiencia 0.6 y topes de 4.4 bit/s/Hz (LTE) y 7.4 bit/s/Hz (NR).",
           "Los diagramas de antena son modelos: LTE tipo 3GPP TR 36.814 y NR con 8 haces SSB fijos por sector.",
           "La sensibilidad mantiene fijo el mejor servidor de cada píxel; los casos de relieve son aproximados.",
           "Las tablas de N_CS y la regla mod 4 de NR deben contrastarse con los PDF de las especificaciones 3GPP.",
           "El plan de radio no elimina todos los conflictos de PCI mod 3 (y mod 4 en NR) entre vecinos; se reportan los conteos."]
    for i, t in enumerate(lim, 3):
        escribir(ws, i, 1, i - 2)
        escribir(ws, i, 2, t)
        ws[f"B{i}"].alignment = Alignment(wrap_text=True, vertical="top")
    for w in wb.worksheets:
        w.sheet_view.showGridLines = False
    wb.save(SALIDA)
    print(f"Guardado: {SALIDA} ({len(wb.sheetnames)} hojas: {', '.join(wb.sheetnames)})")


if __name__ == "__main__":
    main()
