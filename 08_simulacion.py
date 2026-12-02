"""Paso 8: simulación de cobertura con relieve (RSRP, SINR, RSRQ, throughput) para LTE o NR.

Para cada píxel de la zona de cálculo (malla de 25 m) calcula la señal de cada sector:
  RSRP = P_RE + G_antena(azimut, tilt) - L_feeder + G_móvil - L_cuerpo
         - PL(38.901 UMa, máx(LOS, NLOS)) - L_difracción(relieve) - O2I(zona) - vegetación(zona)
La difracción por relieve se calcula con el DEM (un solo filo de cuchillo, ITU-R P.526), así que en esta
simulación NO se usa el margen fijo "terreno y NLOS" del Excel (para no contar el relieve dos veces).
El mejor servidor es el sector con mayor RSRP. El SINR se calcula a carga completa (todos los sectores
transmiten en todos los recursos), el caso más exigente.

Este archivo también lo usa el script 10 (optimización) como biblioteca de funciones.

SE EJECUTA EN LA TERMINAL DE VS CODE (con el entorno .venv activo), después de los scripts 06 y 07:
    python 08_simulacion.py LTE
    python 08_simulacion.py NR
Prueba rápida (malla de 50 m, tarda cuatro veces menos):
    python 08_simulacion.py LTE rapido
"""
import math
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import rasterio
from matplotlib.colors import LightSource
from openpyxl import load_workbook
from rasterio.transform import from_origin
from scipy import ndimage as ndi
from scipy.special import ndtr

BASE = Path(__file__).resolve().parent
DATOS = Path(os.environ.get("CAJAMARCA_DATOS", BASE / "datos"))
EXCEL = Path(os.environ.get("CAJAMARCA_EXCEL", BASE / "Planificacion_LinkBudget_Cajamarca_v1.xlsx"))
CRS = "EPSG:32717"
PX = 25.0
C_LUZ = 299792458.0

# ---- Supuestos de la simulación (todos SUPUESTOS de diseño, se declaran en el informe) ----
RMAX = 3500.0         # m, alcance máximo de cada sitio (más lejos la señal es despreciable)
NS = 40               # muestras del relieve por enlace (a lo largo del trayecto)
ABRIR_DEM = 5         # píxeles: apertura morfológica del DEM para quitar edificios y árboles (GLO-30 es un modelo de superficie)
LD_MAX = 40.0         # dB, tope de la pérdida por difracción de un solo filo
SINR_UMBRALES = (-3.0, 0.0, 5.0)   # dB, umbrales de SINR que se reportan (la consigna no da un número)
EFIC_SHANNON = 0.6    # fracción del límite de Shannon que alcanza el sistema
TOPE_BITS = {"LTE": 4.4, "NR": 7.4}   # bit/s/Hz, tope de eficiencia espectral
# Diagrama de antena LTE (tipo 3GPP TR 36.814; verificar): horizontal 70°, Am 25 dB, vertical 10°, SLAv 20 dB
LTE_H3, LTE_AM, LTE_V3, LTE_SLAV = 70.0, 25.0, 10.0, 20.0
# NR: 8 haces SSB fijos por sector (aprox. subarreglo 4x4): haz de 26° x 26°, separados 15°; elemento de 65°
NR_NHACES, NR_PASO, NR_HB, NR_VB, NR_SLAB, NR_SLAV, NR_ELEM, NR_AM = 8, 15.0, 26.0, 26.0, 25.0, 25.0, 65.0, 30.0


def entradas(wb, capa):
    ws = wb["Entradas"]
    col = 2 if capa == "LTE" else 3
    out = {}
    claves = {"fc": "Frecuencia central", "scs": "Separación de subportadora", "nrb": "N_RB de bajada",
              "gbs": "Ganancia de antena de la estación base", "feeder": "Pérdida de cables y conectores",
              "hbs": "Altura de la antena de la estación base", "hue": "Altura del móvil",
              "gue": "Ganancia de antena del móvil", "cm": "Pérdida por cuerpo", "nf": "Figura de ruido del móvil",
              "fdl": "Fracción de tiempo en bajada", "rsrp": "RSRP objetivo en el borde"}
    for fila in ws.iter_rows(values_only=True):
        for k, texto in claves.items():
            if isinstance(fila[0], str) and fila[0].startswith(texto):
                out[k] = float(fila[col])
    faltan = set(claves) - set(out)
    if faltan:
        raise SystemExit(f"No encontré en Entradas: {sorted(faltan)}")
    return out


def lb_por_zona(wb, capa):
    ws = wb[f"LinkBudget_{capa}"]
    claves = {"pre": "Potencia por elemento de recurso (RE)", "o2i": "Pérdida de penetración O2I",
              "sig": "σ total", "fol": "Margen por vegetación"}
    out = {}
    for fila in ws.iter_rows(values_only=True):
        for k, texto in claves.items():
            if isinstance(fila[0], str) and fila[0].startswith(texto) and k not in out:
                out[k] = [fila[2], fila[3], fila[4]]
    if len(out) != len(claves) or out["pre"][0] is None or any(v is None for k in ("o2i", "sig", "fol") for v in out[k]):
        raise SystemExit("El Excel no tiene valores guardados en LinkBudget. Ábrelo, guarda (Ctrl+S) y repite.")
    out["pre"] = [out["pre"][0]] * 3
    return {k: [float(v) for v in lst] for k, lst in out.items()}


def pl_nlos_prima(d3, d2, hbs, hue, fc_ghz):
    """3GPP TR 38.901 UMa: PL = máx(PL_LOS, PL_NLOS)."""
    d3 = np.maximum(d3, 10.0)
    dbp = 4 * (hbs - 1) * (hue - 1) * fc_ghz * 1e9 / C_LUZ
    pl1 = 28.0 + 22 * np.log10(d3) + 20 * np.log10(fc_ghz)
    pl2 = 28.0 + 40 * np.log10(d3) + 20 * np.log10(fc_ghz) - 9 * np.log10(dbp ** 2 + (hbs - hue) ** 2)
    los = np.where(d2 <= dbp, pl1, pl2)
    nlos = 13.54 + 39.08 * np.log10(d3) + 20 * np.log10(fc_ghz) - 0.6 * (hue - 1.5)
    return np.maximum(los, nlos)


def difraccion(dx, dy, xs, ys, zs, zu, d2, lam, dtm, t):
    """Pérdida por difracción de un solo filo (ITU-R P.526) con el punto del relieve más obstructivo."""
    u = np.arange(1, NS + 1) / (NS + 1.0)
    cols = ((xs + dx[:, None] * u[None, :] - t.c) // PX).astype(np.int32)
    filas = ((t.f - (ys + dy[:, None] * u[None, :])) // PX).astype(np.int32)
    np.clip(filas, 0, dtm.shape[0] - 1, out=filas)
    np.clip(cols, 0, dtm.shape[1] - 1, out=cols)
    z = dtm[filas, cols]
    linea = zs + (zu[:, None] - zs) * u[None, :]
    v = (z - linea) * np.sqrt(2.0 / (lam * (u * (1 - u))[None, :] * np.maximum(d2, 1.0)[:, None]))
    vmax = v.max(axis=1)
    arg = np.sqrt((vmax - 0.1) ** 2 + 1) + vmax - 0.1
    ld = np.where(vmax > -0.78, 6.9 + 20 * np.log10(np.maximum(arg, 1e-6)), 0.0)
    ld[d2 < 50] = 0.0
    return np.clip(ld, 0.0, LD_MAX)


def atenuacion(capa, dphi, dep, tilt):
    """Atenuación (dB, positiva) del diagrama de antena respecto de la ganancia máxima."""
    if capa == "LTE":
        a_h = np.minimum(12 * (dphi / LTE_H3) ** 2, LTE_AM)
        a_v = np.minimum(12 * ((dep - tilt) / LTE_V3) ** 2, LTE_SLAV)
        return np.minimum(a_h + a_v, LTE_AM)
    centro = np.clip(np.round(dphi / NR_PASO + (NR_NHACES - 1) / 2), 0, NR_NHACES - 1)
    d_haz = np.abs(dphi - (centro - (NR_NHACES - 1) / 2) * NR_PASO)
    a_el = np.minimum(12 * (dphi / NR_ELEM) ** 2, NR_AM)
    a_hz = np.minimum(12 * (d_haz / NR_HB) ** 2, NR_SLAB)
    a_vz = np.minimum(12 * ((dep - tilt) / NR_VB) ** 2, NR_SLAV)
    return np.minimum(a_el + a_hz + a_vz, NR_AM)


def preparar(capa, paso=1):
    """Carga el Excel y los rasters una sola vez y deja listos los píxeles que se van a calcular."""
    if not EXCEL.exists():
        raise SystemExit(f"No encuentro el Excel: {EXCEL}")
    wb = load_workbook(EXCEL, data_only=True)
    e = entradas(wb, capa)
    lb = lb_por_zona(wb, capa)
    with rasterio.open(DATOS / "dem_utm25.tif") as s:
        dem, t = s.read(1).astype("float32"), s.transform
    zonas = rasterio.open(DATOS / "zonas_25.tif").read(1)
    calculo = rasterio.open(DATOS / "mascara_calculo_25.tif").read(1) == 1
    dem[dem == -9999] = np.nan
    dem = np.where(np.isnan(dem), np.nanmedian(dem), dem)
    dtm = ndi.grey_opening(dem, size=(ABRIR_DEM, ABRIR_DEM))
    H, W = dem.shape
    S = PX * paso
    sel = np.zeros((H, W), bool)
    sel[::paso, ::paso] = True
    sel &= calculo
    fi, ci = np.nonzero(sel)
    zz = zonas[fi, ci].astype(int)
    zidx = np.where(zz == 0, 2, zz - 1)             # el borde se trata como Z3 (exterior)
    return SimpleNamespace(
        capa=capa, paso=paso, S=S, e=e, lb=lb, fc_ghz=e["fc"] / 1000.0, lam=C_LUZ / (e["fc"] * 1e6),
        dem=dem, dtm=dtm, t=t, H=H, W=W, zonas=zonas, calculo=calculo, fi=fi, ci=ci,
        hh=(H + paso - 1) // paso, ww=(W + paso - 1) // paso,
        px=t.c + (ci + 0.5) * PX, py=t.f - (fi + 0.5) * PX, pz=dtm[fi, ci].astype("float64"), zz=zz,
        extra=np.array(lb["o2i"])[zidx] + np.array(lb["fol"])[zidx], sigma=np.array(lb["sig"])[zidx], pre=lb["pre"][0],
        ruido=10 ** ((-174 + 10 * np.log10(e["scs"] * 1000) + e["nf"]) / 10), bw_hz=e["nrb"] * 12 * e["scs"] * 1000,
        umbral=e["rsrp"])


def simular(ctx, tx, verbose=True):
    """Calcula RSRP, SINR, RSRQ y throughput para la tabla de sectores 'tx'. Si tx trae la columna dp_db,
    se suma como ajuste de potencia (dB) a cada sector."""
    tx = tx.reset_index(drop=True)
    e, t, dtm, capa = ctx.e, ctx.t, ctx.dtm, ctx.capa
    n = len(ctx.px)
    sitios = tx.groupby("id_sitio", sort=False)
    if verbose:
        print(f"Sitios: {sitios.ngroups} | sectores: {len(tx)}")
    mejor = np.full(n, -999.0)
    total = np.zeros(n)
    quien = np.full(n, -1, dtype=np.int32)
    ld_mejor = np.zeros(n)
    t0 = time.time()
    for ns_, (sid, g) in enumerate(sitios, 1):
        r0 = g.iloc[0]
        dx, dy = ctx.px - r0.x_utm, ctx.py - r0.y_utm
        d2 = np.hypot(dx, dy)
        idx = np.nonzero(d2 <= RMAX)[0]
        if len(idx) == 0:
            continue
        dxn, dyn, d2n = dx[idx], dy[idx], d2[idx]
        fs, cs = int((t.f - r0.y_utm) // PX), int((r0.x_utm - t.c) // PX)
        zs = float(dtm[min(max(fs, 0), ctx.H - 1), min(max(cs, 0), ctx.W - 1)]) + r0.altura_m
        zu = ctx.pz[idx] + e["hue"]
        d3 = np.sqrt(d2n ** 2 + (zs - zu) ** 2)
        pl = pl_nlos_prima(d3, d2n, e["hbs"], e["hue"], ctx.fc_ghz)
        ld = difraccion(dxn, dyn, r0.x_utm, r0.y_utm, zs, zu, d2n, ctx.lam, dtm, t)
        base = ctx.pre + e["gbs"] - e["feeder"] + e["gue"] - e["cm"] - pl - ld - ctx.extra[idx]
        az_pix = np.degrees(np.arctan2(dxn, dyn)) % 360
        dep = np.degrees(np.arctan2(zs - zu, np.maximum(d2n, 1.0)))
        for pos, sec in g.iterrows():
            dphi = (az_pix - sec.azimut_deg + 180) % 360 - 180
            rs = base - atenuacion(capa, dphi, dep, sec.tilt_total_deg)
            if "dp_db" in tx.columns:
                rs = rs + float(sec.dp_db)
            total[idx] += 10 ** (rs / 10)
            m = rs > mejor[idx]
            mejor[idx[m]] = rs[m]
            quien[idx[m]] = pos
            ld_mejor[idx[m]] = ld[m]
        if verbose and (ns_ % 50 == 0 or ns_ == sitios.ngroups):
            print(f"  sitio {ns_}/{sitios.ngroups} | {time.time() - t0:.0f} s")
    ok = quien >= 0
    s_lin = 10 ** (mejor / 10)
    sinr_lin = s_lin / np.maximum(total - s_lin + ctx.ruido, 1e-30)
    efic = np.minimum(EFIC_SHANNON * np.log2(1 + sinr_lin), TOPE_BITS[capa])
    return SimpleNamespace(mejor=mejor, total=total, quien=quien, ld=ld_mejor, ok=ok, sinr=10 * np.log10(sinr_lin),
                           rsrq=10 * np.log10(sinr_lin / (12 * (1 + sinr_lin))),
                           thr=ctx.bw_hz * efic * e["fdl"] / 1e6, prob=ndtr((mejor - ctx.umbral) / ctx.sigma))


def indicadores(ctx, r):
    dis = ctx.zz > 0
    k = {"sin_servidor": int((dis & ~r.ok).sum()),
         "cob_sin": float((r.mejor[dis] >= ctx.umbral).mean()), "cob": float(r.prob[dis].mean()),
         "p90": float((r.mejor >= ctx.umbral + 1.2816 * ctx.sigma)[dis].mean())}
    for nombre, v in (("rsrp", r.mejor), ("sinr", r.sinr), ("thr", r.thr)):
        k[nombre] = [float(np.percentile(v[dis], q)) for q in (5, 50, 95)]
    k["sinr_ge"] = {u: float((r.sinr[dis] >= u).mean()) for u in SINR_UMBRALES}
    k["zonas"] = {}
    for z in (1, 2, 3):
        m = ctx.zz == z
        if m.any():
            k["zonas"][z] = {"cob_sin": float((r.mejor[m] >= ctx.umbral).mean()), "cob": float(r.prob[m].mean()),
                             "ld_med": float(np.median(r.ld[m])), "ld_p90": float(np.percentile(r.ld[m], 90)),
                             "sinr_p5": float(np.percentile(r.sinr[m], 5))}
    deb = dis & (r.mejor < ctx.umbral)
    k["debil_px"], k["debil_km2"] = int(deb.sum()), float(deb.sum() * ctx.S * ctx.S / 1e6)
    return k


def imprimir(ctx, k):
    u = ctx.umbral
    print(f"\n=== KPIs en la zona de diseño ({ctx.capa}), umbral RSRP {u:.0f} dBm ===")
    print(f"  Píxeles de diseño sin ningún servidor: {k['sin_servidor']}")
    print(f"  Área con RSRP medio >= umbral (sin sombra): {100 * k['cob_sin']:.2f} %")
    print(f"  Cobertura de área con sombra log-normal (método del Excel): {100 * k['cob']:.2f} %")
    print(f"  Área con probabilidad puntual >= 90 %: {100 * k['p90']:.2f} %")
    print(f"  RSRP percentiles 5 / 50 / 95: {k['rsrp'][0]:.1f} / {k['rsrp'][1]:.1f} / {k['rsrp'][2]:.1f} dBm")
    print(f"  SINR percentiles 5 / 50 / 95: {k['sinr'][0]:.1f} / {k['sinr'][1]:.1f} / {k['sinr'][2]:.1f} dB")
    print("  Área con SINR >= " + " | ".join(f"{a:+.0f} dB: {100 * v:.1f} %" for a, v in k["sinr_ge"].items()))
    print(f"  Throughput de bajada, un usuario con todos los RB (Mbps) p5 / p50 / p95: "
          f"{k['thr'][0]:.1f} / {k['thr'][1]:.1f} / {k['thr'][2]:.1f}")
    print("  Por zona:  cobertura RSRP>=umbral (sin sombra) | con sombra | difracción mediana / p90 (dB) | SINR p5 (dB)")
    for z, d in k["zonas"].items():
        print(f"    Z{z}: {100 * d['cob_sin']:6.2f} % | {100 * d['cob']:6.2f} % | {d['ld_med']:4.1f} / {d['ld_p90']:4.1f} | {d['sinr_p5']:5.1f}")
    print(f"  Píxeles débiles (RSRP < umbral) en el diseño: {k['debil_px']} ({k['debil_km2']:.2f} km²)")


def guardar(ctx, r, tx, carpeta):
    """Escribe los rasters, mapas e histogramas de un resultado en 'carpeta'."""
    capa, S, paso, H, W, t = ctx.capa, ctx.S, ctx.paso, ctx.H, ctx.W, ctx.t
    carpeta = Path(carpeta)
    carpeta.mkdir(exist_ok=True)
    fi, ci, ok, mejor, sinr, thr = ctx.fi, ctx.ci, r.ok, r.mejor, r.sinr, r.thr
    c0 = t.c + 0.5 * PX - 0.5 * S
    r0f = t.f - 0.5 * PX + 0.5 * S
    ts = from_origin(c0, r0f, S, S)
    hh, ww = ctx.hh, ctx.ww

    def a_raster(valores, nombre, dtype="float32", nodata=-9999):
        arr = np.full((hh, ww), nodata, dtype=dtype)
        arr[fi // paso, ci // paso] = np.where(ok, valores, nodata)
        with rasterio.open(carpeta / f"{nombre}.tif", "w", driver="GTiff", height=hh, width=ww, count=1, dtype=dtype,
                           crs=CRS, transform=ts, nodata=nodata, compress="deflate") as d:
            d.write(arr, 1)

    for nm, v in (("rsrp", mejor), ("sinr", sinr), ("rsrq", r.rsrq), ("throughput", thr),
                  ("difraccion", r.ld), ("prob_cobertura", r.prob)):
        a_raster(v, nm)
    a_raster(np.where(r.quien >= 0, r.quien, -1), "servidor", dtype="int32", nodata=-1)
    a_raster((mejor < ctx.umbral).astype("float32"), "debil")
    tx.reset_index(drop=True)[["id_tx", "id_sitio", "sector", "zona", "azimut_deg", "tilt_total_deg"]].to_csv(
        carpeta / "indice_servidor.csv", index_label="indice")

    dis = ctx.zz > 0
    sombra = LightSource(315, 45).hillshade(ctx.dem, vert_exag=2, dx=PX, dy=PX)
    f0, f1, k0, k1 = fi.min(), fi.max() + 1, ci.min(), ci.max() + 1
    ext = [t.c + k0 * PX, t.c + k1 * PX, t.f - f1 * PX, t.f - f0 * PX]

    def mapa(nombre, titulo, vmin, vmax, cmap):
        vals = {"rsrp": mejor, "sinr": sinr, "throughput": thr}[nombre]
        arr_c = np.full((hh, ww), np.nan)
        arr_c[fi // paso, ci // paso] = np.where(ok, vals, np.nan)
        arr = np.kron(arr_c, np.ones((paso, paso)))[:H, :W]   # en modo rápido cada píxel se repite para no dejar huecos
        fig, ax = plt.subplots(figsize=(11, 9))
        ax.imshow(sombra[f0:f1, k0:k1], cmap="gray", extent=ext)
        im = ax.imshow(arr[f0:f1, k0:k1], cmap=cmap, vmin=vmin, vmax=vmax, alpha=0.75, extent=ext, interpolation="nearest")
        ax.contour(np.linspace(ext[0], ext[1], k1 - k0), np.linspace(ext[3], ext[2], f1 - f0),
                   (ctx.zonas[f0:f1, k0:k1] > 0).astype(float), levels=[0.5], colors="black", linewidths=1)
        plt.colorbar(im, ax=ax, shrink=0.8)
        ax.set_title(f"{titulo} {capa} (línea negra = zona de diseño)")
        fig.savefig(carpeta / f"mapa_{nombre}_{capa}.png", dpi=150, bbox_inches="tight")
        plt.close(fig)

    mapa("rsrp", "RSRP (dBm)", -120, -60, "RdYlGn")
    mapa("sinr", "SINR a carga completa (dB)", -10, 30, "viridis")
    mapa("throughput", "Throughput de bajada de un usuario (Mbps)", 0, np.nanpercentile(thr[dis], 99), "magma")
    fig, ax = plt.subplots(1, 2, figsize=(12, 4.5))
    xs_ = np.sort(mejor[dis])
    ax[0].plot(xs_, 100 * np.arange(1, len(xs_) + 1) / len(xs_))
    ax[0].axvline(ctx.umbral, color="red", ls="--")
    ax[0].axhline(5, color="gray", ls=":")
    ax[0].set(xlabel="RSRP (dBm)", ylabel="% del área con RSRP menor o igual", title=f"CDF de RSRP {capa} (zona de diseño)")
    ax[1].hist(sinr[dis], bins=60, color="#4a90d9")
    ax[1].set(xlabel="SINR (dB)", ylabel="píxeles", title=f"Histograma de SINR {capa}")
    fig.savefig(carpeta / f"histogramas_{capa}.png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    print(f"Guardado en {carpeta}: rsrp, sinr, rsrq, throughput, difraccion, prob_cobertura, servidor, debil (.tif), "
          f"mapas y histogramas (.png) e indice_servidor.csv")


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("LTE", "NR"):
        raise SystemExit("Uso: python 08_simulacion.py LTE   (o NR)   [rapido]")
    capa = sys.argv[1]
    paso = 2 if len(sys.argv) > 2 and sys.argv[2] == "rapido" else 1
    ctx = preparar(capa, paso)
    print(f"===== Simulación {capa} | malla de {ctx.S:.0f} m | {ctx.e['fc']:.0f} MHz =====")
    print(f"Píxeles a calcular: {len(ctx.px):,} ({len(ctx.px) * ctx.S * ctx.S / 1e6:.0f} km²)")
    tx = pd.read_csv(DATOS / f"transmisores_{capa}.csv")
    r = simular(ctx, tx)
    k = indicadores(ctx, r)
    imprimir(ctx, k)
    print("  (El Excel usa un margen fijo por terreno de 3 / 4 / 6 dB en Z1 / Z2 / Z3: compáralo con la difracción de arriba.)")
    guardar(ctx, r, tx, DATOS / f"sim_{capa}")


if __name__ == "__main__":
    main()
