"""Paso 16: prepara todo lo que se sube a la página del LaTeX (carpeta subir_latex) y las imágenes del README (docs/img).

Genera, a partir de los rasters de la simulación (carpetas datos/sim_XXX y datos/sim_XXX_opt):
  mapa_RSRP_*, mapa_SINR_*, mapa_RSRQ_*, mapa_THR_*, mapa_servidor_*, cdf_RSRP_*, hist_*, comparacion_*  (LTE y NR)
y las tablas del anexo (anexo_LTE.tex y anexo_NR.tex) con una muestra de sitios repartida en la zona de diseño.

SE EJECUTA EN LA TERMINAL DE VS CODE (con el entorno .venv activo), después del script 13:
    python 16_preparar_latex.py
"""
import os
import shutil
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import rasterio
from matplotlib.colors import LightSource
from scipy.special import ndtr  # noqa: F401  (disponible si se quiere recalcular probabilidades)

BASE = Path(__file__).resolve().parent
DATOS = Path(os.environ.get("CAJAMARCA_DATOS", BASE / "datos"))
SALIDA = BASE / "subir_latex"
DOCS = BASE / "docs" / "img"
PX = 25.0
UMBRAL = -105.0
N_SITIOS_ANEXO = 14


def leer(ruta):
    if not ruta.exists():
        return None, None
    with rasterio.open(ruta) as s:
        a = s.read(1).astype("float64")
        if s.nodata is not None:
            a[a == s.nodata] = np.nan
        return a, s.transform


def sub(zonas, forma):
    paso = max(1, int(round(zonas.shape[0] / forma[0])))
    return zonas[::paso, ::paso][:forma[0], :forma[1]]


def mapa(capa, archivo, nombre, titulo, vmin, vmax, cmap, dem, zonas, tz, categorico=False):
    a, t = leer(DATOS / f"sim_{capa}_opt" / archivo)
    if a is None:
        print(f"  Aviso: falta sim_{capa}_opt/{archivo}; no se hace {nombre}")
        return
    filas, cols = np.nonzero(np.isfinite(a))
    f0, f1, c0, c1 = filas.min(), filas.max() + 1, cols.min(), cols.max() + 1
    paso = max(1, int(round(PX * 0 + t.a / PX)))
    ext = [t.c + c0 * t.a, t.c + c1 * t.a, t.f + f1 * t.e, t.f + f0 * t.e]
    sombra = LightSource(315, 45).hillshade(dem, vert_exag=2, dx=PX, dy=PX)
    fig, ax = plt.subplots(figsize=(9, 7.2))
    ext_dem = [tz.c, tz.c + dem.shape[1] * PX, tz.f - dem.shape[0] * PX, tz.f]
    ax.imshow(sombra, cmap="gray", extent=ext_dem)
    vals = a[f0:f1, c0:c1]
    if categorico:
        vals = np.where(np.isfinite(vals) & (vals >= 0), vals % 20, np.nan)
        im = ax.imshow(vals, cmap="tab20", vmin=0, vmax=19, alpha=0.8, extent=ext, interpolation="nearest")
    else:
        im = ax.imshow(vals, cmap=cmap, vmin=vmin, vmax=vmax, alpha=0.78, extent=ext, interpolation="nearest")
        plt.colorbar(im, ax=ax, shrink=0.8)
    zd = sub(zonas, a.shape)[f0:f1, c0:c1] > 0
    ax.contour(np.linspace(ext[0], ext[1], zd.shape[1]), np.linspace(ext[3], ext[2], zd.shape[0]), zd.astype(float),
               levels=[0.5], colors="black", linewidths=1.1)
    ax.set_xlim(ext[0], ext[1])
    ax.set_ylim(ext[2], ext[3])
    ax.set_title(f"{titulo} {capa} (línea negra = zona de diseño)", fontsize=10)
    ax.set_xlabel("Este UTM 17S (m)", fontsize=8)
    ax.set_ylabel("Norte UTM 17S (m)", fontsize=8)
    ax.tick_params(labelsize=7)
    ax.set_aspect("equal")
    fig.savefig(SALIDA / nombre, dpi=140, bbox_inches="tight")
    plt.close(fig)


def cargar(capa, carpeta, zonas):
    d = {}
    for k, f in (("rsrp", "rsrp.tif"), ("sinr", "sinr.tif"), ("prob", "prob_cobertura.tif")):
        a, _ = leer(DATOS / carpeta / f)
        if a is None:
            return None
        d[k] = a
    d["z"] = sub(zonas, d["rsrp"].shape)
    d["dis"] = (d["z"] > 0) & np.isfinite(d["rsrp"])
    return d


def graficas(capa, zonas):
    antes, despues = cargar(capa, f"sim_{capa}", zonas), cargar(capa, f"sim_{capa}_opt", zonas)
    if despues is None:
        print(f"  Aviso: faltan rasters de sim_{capa}_opt; no se hacen las gráficas de {capa}")
        return
    series = [("después", despues, "tab:blue")] + ([("antes", antes, "gray")] if antes else [])
    # CDF de RSRP
    fig, ax = plt.subplots(figsize=(8, 4.6))
    for nombre, d, color in series[::-1]:
        v = np.sort(d["rsrp"][d["dis"]])
        ax.plot(v, 100 * np.arange(1, len(v) + 1) / len(v), label=nombre, color=color)
    ax.axvline(UMBRAL, color="red", ls="--", label="-105 dBm")
    ax.axhline(5, color="gray", ls=":", label="5 % del área")
    ax.set(xlabel="RSRP (dBm)", ylabel="% del área con RSRP menor o igual", title=f"Distribución acumulada del RSRP, {capa}")
    ax.legend()
    ax.grid(alpha=0.3)
    fig.savefig(SALIDA / f"cdf_RSRP_{capa}.png", dpi=140, bbox_inches="tight")
    plt.close(fig)
    # Histogramas (después)
    fig, ax = plt.subplots(1, 2, figsize=(11, 4.2))
    ax[0].hist(despues["rsrp"][despues["dis"]], bins=60, color="#4a90d9")
    ax[0].axvline(UMBRAL, color="red", ls="--")
    ax[0].set(xlabel="RSRP (dBm)", ylabel="píxeles", title=f"Histograma de RSRP, {capa}")
    ax[1].hist(despues["sinr"][despues["dis"]], bins=60, color="#5aa469")
    ax[1].set(xlabel="SINR a carga completa (dB)", ylabel="píxeles", title=f"Histograma de SINR, {capa}")
    fig.savefig(SALIDA / f"hist_{capa}.png", dpi=140, bbox_inches="tight")
    plt.close(fig)
    # Comparación antes/después (tres paneles)
    fig, ax = plt.subplots(1, 3, figsize=(15, 4.4))
    for nombre, d, color in series[::-1]:
        v = np.sort(d["rsrp"][d["dis"]])
        ax[0].plot(v, 100 * np.arange(1, len(v) + 1) / len(v), label=nombre, color=color)
        w = np.sort(d["sinr"][d["dis"]])
        ax[1].plot(w, 100 * np.arange(1, len(w) + 1) / len(w), label=nombre, color=color)
    ax[0].axvline(UMBRAL, color="red", ls="--")
    ax[0].set(xlabel="RSRP (dBm)", ylabel="% del área", title="CDF de RSRP")
    ax[1].set(xlabel="SINR (dB)", ylabel="% del área", title="CDF de SINR a carga completa")
    ax[0].legend()
    zs = [1, 2, 3]
    x = np.arange(3)
    ancho = 0.38 if antes else 0.6
    if antes:
        ax[2].bar(x - ancho / 2, [100 * antes["prob"][(antes["z"] == z) & np.isfinite(antes["prob"])].mean() for z in zs], ancho, label="antes", color="gray")
    ax[2].bar(x + (ancho / 2 if antes else 0), [100 * despues["prob"][(despues["z"] == z) & np.isfinite(despues["prob"])].mean() for z in zs],
              ancho, label="después", color="tab:blue")
    ax[2].axhline(95, color="red", ls="--")
    ax[2].set_xticks(x)
    ax[2].set_xticklabels(["Z1", "Z2", "Z3"])
    ax[2].set(ylabel="Cobertura con sombra (%)", title="Cobertura por zona", ylim=(80, 100))
    for a_ in ax:
        a_.grid(alpha=0.3)
    fig.suptitle(f"Antes y después de la optimización: {capa}", fontsize=11)
    fig.savefig(SALIDA / f"comparacion_{capa}.png", dpi=140, bbox_inches="tight")
    plt.close(fig)


def escapar(t):
    return str(t).replace("_", "\\_")


def anexo(capa):
    ruta = DATOS / f"plan_radio_{capa}.csv"
    if not ruta.exists():
        print(f"  Aviso: falta plan_radio_{capa}.csv; no se hace anexo_{capa}.tex")
        return
    df = pd.read_csv(ruta)
    dis = df[df.dentro_diseno]
    sitios = dis.drop_duplicates("id_sitio").sort_values(["x_utm", "y_utm"]).id_sitio.tolist()
    elegidos = [sitios[i] for i in np.unique(np.linspace(0, len(sitios) - 1, N_SITIOS_ANEXO).astype(int))]
    m = df[df.id_sitio.isin(elegidos)].sort_values(["x_utm", "y_utm", "sector"])
    filas = [f"{escapar(r.id_tx)} & {int(r.zona)} & {r.x_utm:.0f} & {r.y_utm:.0f} & {r.azimut_deg:.0f} & {r.tilt_total_deg:.1f} & "
             f"{int(r.pci)} & {int(r.prach_raiz_inicial)} & {int(r.prach_ncs)} & {int(r.tac)} \\\\" for r in m.itertuples(index=False)]
    cab = "Sector & Zona & X (m) & Y (m) & Azimut (°) & Tilt (°) & PCI & Raíz PRACH & $N_{CS}$ & TAC \\\\"
    texto = (f"\\begingroup\\footnotesize\\setlength{{\\tabcolsep}}{{4pt}}\n\\begin{{longtable}}{{lrrrrrrrrr}}\n"
             f"\\caption{{Parámetros de ingeniería de una muestra de {len(elegidos)} sitios {capa} repartidos en la zona de diseño "
             f"({len(m)} sectores).}}\\label{{tab:anexo{capa}}}\\\\\n\\toprule\n{cab}\n\\midrule\n\\endfirsthead\n"
             f"\\toprule\n{cab}\n\\midrule\n\\endhead\n\\bottomrule\n\\endfoot\n" + "\n".join(filas) +
             "\n\\end{longtable}\n\\endgroup\n")
    (SALIDA / f"anexo_{capa}.tex").write_text(texto, encoding="utf-8")
    print(f"  anexo_{capa}.tex: {len(elegidos)} sitios, {len(m)} sectores")


def tabla_rangos():
    """tabla_rangos.tex: porcentaje de la zona de diseño por rango de RSRP y de SINR (red optimizada)."""
    zonas, _ = leer(DATOS / "zonas_25.tif")
    if zonas is None:
        return
    zonas = np.nan_to_num(zonas).astype(int)
    datos = {}
    for capa in ("LTE", "NR"):
        r, _ = leer(DATOS / f"sim_{capa}_opt" / "rsrp.tif")
        q, _ = leer(DATOS / f"sim_{capa}_opt" / "sinr.tif")
        if r is None or q is None:
            print(f"  Aviso: faltan rasters de sim_{capa}_opt; no se hace tabla_rangos.tex")
            return
        dis = (sub(zonas, r.shape) > 0) & np.isfinite(r)
        datos[capa] = (r[dis], q[dis])
    rangos_r = [(-999, -105, "menor que $-105$"), (-105, -100, "$-105$ a $-100$"), (-100, -95, "$-100$ a $-95$"), (-95, -90, "$-95$ a $-90$"),
                (-90, -80, "$-90$ a $-80$"), (-80, 999, "$-80$ o más")]
    rangos_s = [(-999, -10, "menor que $-10$"), (-10, -5, "$-10$ a $-5$"), (-5, 0, "$-5$ a 0"), (0, 5, "0 a 5"), (5, 10, "5 a 10"),
                (10, 15, "10 a 15"), (15, 999, "15 o más")]
    filas = []
    for nombre, idx, rangos, unidad in (("RSRP", 0, rangos_r, "dBm"), ("SINR", 1, rangos_s, "dB")):
        for a, b, et in rangos:
            vals = []
            for capa in ("LTE", "NR"):
                v = datos[capa][idx]
                vals.append(100 * float(((v >= a) & (v < b)).mean()))
            filas.append(f"{nombre} & {et} & {vals[0]:.2f} & {vals[1]:.2f} & {unidad} \\\\")
        filas.append("\\midrule")
    texto = ("\\begin{table}[!htbp]\\centering\\small\\caption{Porcentaje de la zona de diseño por rango de RSRP y de SINR (red optimizada).}"
             "\\label{tab:bins}\n\\begin{tabular}{@{}llrrr@{}}\\toprule\n\\rowcolor{azul}\\cab{Magnitud} & \\cab{Rango} & \\cab{LTE (\\%)} & \\cab{NR (\\%)} & \\cab{Unidad} \\\\\\midrule\n"
             + "\n".join(filas[:-1]) + "\n\\bottomrule\\end{tabular}\n\\fuente{Elaboración propia con los rasters de la simulación (malla de 25 m, zona de diseño).}\n\\end{table}\n")
    (SALIDA / "tabla_rangos.tex").write_text(texto, encoding="utf-8")
    print("  tabla_rangos.tex generada")


def main():
    SALIDA.mkdir(exist_ok=True)
    DOCS.mkdir(parents=True, exist_ok=True)
    zonas, tz = leer(DATOS / "zonas_25.tif")
    dem, _ = leer(DATOS / "dem_utm25.tif")
    if zonas is None or dem is None:
        raise SystemExit("Faltan datos/zonas_25.tif o datos/dem_utm25.tif")
    dem = np.where(np.isfinite(dem), dem, np.nanmedian(dem))
    zonas = np.nan_to_num(zonas).astype(int)
    for capa in ("LTE", "NR"):
        print(f"{capa}:")
        mapa(capa, "rsrp.tif", f"mapa_RSRP_{capa}.png", "RSRP (dBm)", -120, -60, "RdYlGn", dem, zonas, tz)
        mapa(capa, "sinr.tif", f"mapa_SINR_{capa}.png", "SINR a carga completa (dB)", -10, 30, "viridis", dem, zonas, tz)
        mapa(capa, "rsrq.tif", f"mapa_RSRQ_{capa}.png", "RSRQ a carga completa (dB)", -20, -10.8, "plasma", dem, zonas, tz)
        a, _ = leer(DATOS / f"sim_{capa}_opt" / "throughput.tif")
        tope = float(np.nanpercentile(a, 99)) if a is not None else 100
        mapa(capa, "throughput.tif", f"mapa_THR_{capa}.png", "Throughput máximo por usuario (Mbps)", 0, tope, "magma", dem, zonas, tz)
        mapa(capa, "servidor.tif", f"mapa_servidor_{capa}.png", "Celda servidora", 0, 19, "tab20", dem, zonas, tz, categorico=True)
        graficas(capa, zonas)
        anexo(capa)
    tabla_rangos()
    for f in ("sensibilidad_LTE.png", "sensibilidad_NR.png", "mapa_plan_radio_LTE.png", "mapa_plan_radio_NR.png"):
        if (DATOS / f).exists():
            shutil.copy2(DATOS / f, SALIDA / f)
    # imágenes del README
    for origen, destino in (("mapa_RSRP_LTE.png", "rsrp_LTE.png"), ("mapa_RSRP_NR.png", "rsrp_NR.png"), ("mapa_SINR_LTE.png", "sinr_LTE.png"),
                            ("mapa_SINR_NR.png", "sinr_NR.png"), ("mapa_servidor_LTE.png", "servidor_LTE.png"),
                            ("mapa_servidor_NR.png", "servidor_NR.png"), ("comparacion_LTE.png", "comparacion_LTE.png"),
                            ("comparacion_NR.png", "comparacion_NR.png"), ("sensibilidad_LTE.png", "sensibilidad_LTE.png"),
                            ("sensibilidad_NR.png", "sensibilidad_NR.png"), ("mapa_plan_radio_LTE.png", "plan_radio_LTE.png"),
                            ("mapa_plan_radio_NR.png", "plan_radio_NR.png")):
        if (SALIDA / origen).exists():
            shutil.copy2(SALIDA / origen, DOCS / destino)
    print(f"\nListo. Sube a la página del LaTeX todo el contenido de {SALIDA} (más main.tex y las capturas).")
    print(f"Las imágenes del README quedaron en {DOCS}.")


if __name__ == "__main__":
    main()
