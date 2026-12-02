"""Paso 10: optimización RF por etapas para LTE o NR (azimut, tilt, potencia y densificación).

Usa el motor de simulación del script 08 (hay que tener la versión nueva del 08). Busca las mejoras en una malla
de 50 m (rápido) y al final compara 'antes' y 'después' en la malla de 25 m. Regla de aceptación de cada prueba:
  - mientras la cobertura con sombra no llegue al 95 %, manda la cobertura;
  - cuando ya se cumple, se mejora el SINR sin bajar del 95 %.
Etapas: 1) giro global del azimut, 2) tilt extra en Z1 y Z2, 3) ajustes dirigidos a las zonas débiles
(tilt, azimut, potencia del sector servidor), 4) densificación: sitios nuevos donde hay huecos.

SE EJECUTA EN LA TERMINAL DE VS CODE (con el entorno .venv activo), después del 09:
    python 10_optimizar.py LTE
    python 10_optimizar.py NR
Tarda varios minutos por capa (cada prueba en malla de 50 m tarda menos de un minuto).
"""
import importlib.util
import math
import sys
from pathlib import Path

import geopandas as gpd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import rasterio
from openpyxl import load_workbook
from pyproj import Transformer
from scipy import ndimage as ndi
from scipy.spatial import cKDTree
from shapely.geometry import Point

BASE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("sim08", BASE / "08_simulacion.py")
sim = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sim)
DATOS, PX, CRS, EXCEL = sim.DATOS, sim.PX, sim.CRS, sim.EXCEL

# ---- Supuestos de la optimización (SUPUESTOS de diseño, se declaran en el informe) ----
OBJETIVO = 0.95                 # ficha: 95 % del área con RSRP >= -105 dBm (con sombra)
SINR_REF = -3.0                 # dB, umbral de SINR con el que se compara el SINR
GIROS = (15.0, 30.0, 45.0)      # grados, giros globales del azimut que se prueban
TILT_EXTRA = (1.0, 2.0, 3.0)    # grados extra de tilt en Z1 y Z2 que se prueban
TILT_MIN, TILT_MAX, TILT_ELEC_MAX = 2.0, 15.0, 8.0   # igual que el script 07
AJ_TILT_BORDE = -2.0            # grados, tilt del sector que sirve a una mancha de borde de celda
AJ_POT = 3.0                    # dB, potencia extra del sector que sirve a una mancha por relieve
GIRO_DIRIGIDO_MAX = 30.0        # grados, máximo giro de un sector hacia su mancha
MIN_HA_DIRIGIDO = 0.5           # ha, manchas mínimas para un ajuste dirigido
MIN_HA_NUEVO = 1.5              # ha, manchas mínimas para poner un sitio nuevo
NUEVOS_POR_RONDA, MAX_NUEVOS, RONDAS = 10, 40, 3
PEND_MAX = 30.0                 # %, pendiente máxima para un sitio nuevo
BUSQ_NUEVO = 200.0              # m, radio de búsqueda de un punto válido cerca de la mancha
SEP_MIN = 0.5                   # fracción de la distancia entre sitios como separación mínima de un sitio nuevo
MARGEN_FIN = 0.005              # se detiene la densificación al pasar el objetivo en este margen


def radios_excel(capa):
    ws = load_workbook(EXCEL, data_only=True)["Resumen"]
    out, c = {}, None
    for fila in ws.iter_rows(values_only=True):
        a = fila[0]
        if isinstance(a, str) and a.startswith("Capa "):
            c = "LTE" if "LTE" in a else "NR"
            out[c] = {}
        elif c and isinstance(a, str) and a[:1] == "Z" and a[1:2] in "123":
            out[c][int(a[1])] = float(fila[4]) * 1000
    return out[capa]


def mejor(kn, ka):
    """¿El resultado nuevo es mejor que el actual según la regla de aceptación?"""
    if kn["cob"] < OBJETIVO or ka["cob"] < OBJETIVO:
        if abs(kn["cob"] - ka["cob"]) <= 0.0005:
            return kn["sinr_ge"][SINR_REF] > ka["sinr_ge"][SINR_REF] + 0.001
        return kn["cob"] > ka["cob"]
    return kn["sinr_ge"][SINR_REF] > ka["sinr_ge"][SINR_REF] + 0.002


def actualizar_tilt(tx):
    tx["tilt_total_deg"] = tx["tilt_total_deg"].clip(TILT_MIN, TILT_MAX).round(1)
    tx["tilt_elec_deg"] = tx["tilt_total_deg"].clip(upper=TILT_ELEC_MAX)
    tx["tilt_mec_deg"] = (tx["tilt_total_deg"] - tx["tilt_elec_deg"]).round(1)
    return tx


def manchas(ctx, r, tx, radios):
    """Lista las zonas débiles (RSRP < umbral) del diseño con su causa probable."""
    debil = (ctx.zz > 0) & r.ok & (r.mejor < ctx.umbral)
    g = np.zeros((ctx.hh, ctx.ww), bool)
    gi, gj = ctx.fi // ctx.paso, ctx.ci // ctx.paso
    g[gi, gj] = debil
    lab, n = ndi.label(g, structure=np.ones((3, 3)))
    lp = lab[gi, gj]
    ha = ctx.S ** 2 / 1e4
    filas = []
    for k in range(1, n + 1):
        idx = np.nonzero((lp == k) & debil)[0]
        q = r.quien[idx]
        q = q[q >= 0]
        if len(idx) == 0 or len(q) == 0:
            continue
        x, y = ctx.px[idx], ctx.py[idx]
        zona = int(np.bincount(ctx.zz[idx]).argmax())
        pos = int(np.bincount(q).argmax())
        t = tx.iloc[pos]
        cx, cy = float(x.mean()), float(y.mean())
        dist = float(np.hypot(x - t.x_utm, y - t.y_utm).mean())
        rumbo = math.degrees(math.atan2(cx - t.x_utm, cy - t.y_utm)) % 360
        delta = (rumbo - t.azimut_deg + 180) % 360 - 180
        R = radios[zona if zona in (1, 2, 3) else 3]
        ldm = float(r.ld[idx].mean())
        if dist >= 1.5 * R:
            causa = "Hueco"
        elif ldm >= 3.0:
            causa = "Relieve"
        elif abs(delta) > 40:
            causa = "Fuera de eje"
        else:
            causa = "Borde"
        filas.append({"mancha": k, "area_ha": len(idx) * ha, "zona": zona, "x": cx, "y": cy, "rsrp_medio": float(r.mejor[idx].mean()),
                      "ld_medio": ldm, "dist": dist, "pos_sector": pos, "delta": delta, "causa": causa})
    return pd.DataFrame(filas).sort_values("area_ha", ascending=False) if filas else pd.DataFrame(
        columns=["mancha", "area_ha", "zona", "x", "y", "rsrp_medio", "ld_medio", "dist", "pos_sector", "delta", "causa"])


def ajuste_dirigido(tx, df, grupo):
    """grupo: 'borde' (tilt), 'eje' (azimut) o 'relieve' (potencia). Cada sector se toca una sola vez."""
    tx = tx.copy()
    causas = {"borde": ("Borde",), "eje": ("Fuera de eje",), "relieve": ("Relieve",)}[grupo]
    sel = df[df.causa.isin(causas) & (df.area_ha >= MIN_HA_DIRIGIDO)].drop_duplicates("pos_sector")
    for _, m in sel.iterrows():
        i = tx.index[int(m.pos_sector)]
        if grupo == "borde":
            tx.loc[i, "tilt_total_deg"] += AJ_TILT_BORDE
        elif grupo == "eje":
            tx.loc[i, "azimut_deg"] = (tx.loc[i, "azimut_deg"] + float(np.clip(m.delta, -GIRO_DIRIGIDO_MAX, GIRO_DIRIGIDO_MAX))) % 360
        else:
            tx.loc[i, "dp_db"] += AJ_POT
    return actualizar_tilt(tx), len(sel)


def tilt_sector(ctx, x, y, z_sitio, az, radio):
    """Mismo criterio que el script 07: el centro del haz apunta al borde de la celda, con el relieve."""
    dist = np.arange(PX, radio + 1, PX)
    a = math.radians(az)
    cols = ((x + dist * math.sin(a) - ctx.t.c) // PX).astype(int)
    filas = ((ctx.t.f - (y + dist * math.cos(a))) // PX).astype(int)
    ok = (filas >= 0) & (filas < ctx.H) & (cols >= 0) & (cols < ctx.W)
    z = np.where(ok, ctx.dem[np.clip(filas, 0, ctx.H - 1), np.clip(cols, 0, ctx.W - 1)], np.nan)
    lejos = z[dist >= 0.5 * radio]
    z_borde = float(np.nanmean(lejos)) if np.isfinite(lejos).any() else z_sitio
    h_rel = ctx.e["hbs"] + z_sitio - z_borde - ctx.e["hue"]
    return float(np.clip(math.degrees(math.atan2(h_rel, radio)), TILT_MIN, TILT_MAX))


def sitios_nuevos(ctx, tx, df, radios, valido, giro, n_max, ya_nuevos):
    """Un sitio nuevo en el centro de cada mancha de 'Hueco' (o 'Relieve' grande), en un punto válido cercano."""
    capa = ctx.capa
    unicos = tx.drop_duplicates("id_sitio")
    xy = unicos[["x_utm", "y_utm"]].to_numpy()
    tr = Transformer.from_crs(CRS, 4326, always_xy=True)
    sel = df[((df.causa == "Hueco") | (df.causa == "Relieve")) & (df.area_ha >= MIN_HA_NUEVO)]
    filas = []
    for _, m in sel.iterrows():
        if len(filas) // 3 >= min(NUEVOS_POR_RONDA, n_max):
            break
        R = radios[int(m.zona) if int(m.zona) in (1, 2, 3) else 3]
        f0, c0 = int((ctx.t.f - m.y) // PX), int((m.x - ctx.t.c) // PX)
        k = int(BUSQ_NUEVO / PX)
        fa, fb, ca, cb = max(f0 - k, 0), min(f0 + k + 1, ctx.H), max(c0 - k, 0), min(c0 + k + 1, ctx.W)
        ok = valido[fa:fb, ca:cb]
        if not ok.any():
            continue
        ff, cc = np.nonzero(ok)
        ff, cc = ff + fa, cc + ca
        orden = np.argsort((ff - f0) ** 2 + (cc - c0) ** 2)
        elegido = None
        for j in orden:
            x = ctx.t.c + (cc[j] + 0.5) * PX
            y = ctx.t.f - (ff[j] + 0.5) * PX
            if np.hypot(xy[:, 0] - x, xy[:, 1] - y).min() >= SEP_MIN * 1.5 * R:
                elegido = (x, y, int(ff[j]), int(cc[j]))
                break
        if elegido is None:
            continue
        x, y, f, c = elegido
        n_id = ya_nuevos + len(filas) // 3 + 1
        zona_px = int(ctx.zonas[f, c])
        lon, lat = tr.transform(x, y)
        z_sitio = float(ctx.dem[f, c])
        for s, base in enumerate((0.0, 120.0, 240.0), 1):
            az = (base + giro) % 360
            tl = round(tilt_sector(ctx, x, y, z_sitio, az, R), 1)
            filas.append({"id_tx": f"{capa}_N{n_id:02d}_S{s}", "id_sitio": f"{capa}_N{n_id:02d}", "capa": capa, "zona": zona_px,
                          "dentro_diseno": zona_px > 0, "x_utm": round(x, 1), "y_utm": round(y, 1), "lon": round(lon, 6),
                          "lat": round(lat, 6), "elev_m": round(z_sitio, 1), "altura_m": ctx.e["hbs"], "sector": s,
                          "azimut_deg": az, "tilt_total_deg": tl, "dp_db": 0.0, "nuevo": True})
        xy = np.vstack([xy, [x, y]])
    if not filas:
        return tx, 0
    nuevo = actualizar_tilt(pd.DataFrame(filas))
    return pd.concat([tx, nuevo], ignore_index=True), len(filas) // 3


def fila_registro(etapa, desc, k, tx, aceptada):
    return {"etapa": etapa, "prueba": desc, "cob_sin_sombra_%": round(100 * k["cob_sin"], 2), "cob_con_sombra_%": round(100 * k["cob"], 2),
            "prob_90_%": round(100 * k["p90"], 2), "sinr_ge_-3dB_%": round(100 * k["sinr_ge"][SINR_REF], 1), "sinr_p5_dB": round(k["sinr"][0], 1),
            "debil_km2": round(k["debil_km2"], 2), "sitios_diseno": int(tx[tx.dentro_diseno].id_sitio.nunique()),
            "sitios_nuevos": int(tx[tx.nuevo].id_sitio.nunique()), "aceptada": aceptada}


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("LTE", "NR"):
        raise SystemExit("Uso: python 10_optimizar.py LTE   (o NR)")
    capa = sys.argv[1]
    radios = radios_excel(capa)
    print(f"===== Optimización {capa} | búsqueda en malla de 50 m =====")
    tx0 = pd.read_csv(DATOS / f"transmisores_{capa}.csv")
    tx0["dp_db"] = 0.0
    tx0["nuevo"] = False
    tx0 = tx0.reset_index(drop=True)
    ctx = sim.preparar(capa, 2)
    with rasterio.open(DATOS / "pendiente_utm25.tif") as s:
        pend = s.read(1)
    clutter = rasterio.open(DATOS / "clutter_utm25.tif").read(1)
    valido = (pend != -9999) & (pend <= PEND_MAX) & ~np.isin(clutter, (70, 80, 90)) & ctx.calculo

    def evaluar(tx):
        r = sim.simular(ctx, tx, verbose=False)
        return r, sim.indicadores(ctx, r)

    reg = []
    act, giro_act = tx0.copy(), 0.0
    r_act, k_act = evaluar(act)
    reg.append(fila_registro("0", "Base", k_act, act, True))
    print(f"  Base: cobertura con sombra {100 * k_act['cob']:.2f} % | SINR>=-3 dB {100 * k_act['sinr_ge'][SINR_REF]:.1f} %")

    def probar(etapa, desc, cand):
        nonlocal act, r_act, k_act
        r, k = evaluar(cand)
        ok = mejor(k, k_act)
        reg.append(fila_registro(etapa, desc, k, cand, ok))
        print(f"  [{etapa}] {desc}: cobertura {100 * k['cob']:.2f} % | SINR>=-3 dB {100 * k['sinr_ge'][SINR_REF]:.1f} % -> "
              f"{'ACEPTADA' if ok else 'descartada'}")
        return ok, cand, r, k

    # Etapa 1: giro global del azimut
    mejor_c = None
    for g in GIROS:
        cand = act.copy()
        cand["azimut_deg"] = (cand["azimut_deg"] + g) % 360
        ok, c, r, k = probar("1", f"giro de azimut {g:.0f}°", cand)
        if ok and (mejor_c is None or mejor(k, mejor_c[3])):
            mejor_c = (c, r, g, k)
    if mejor_c:
        act, r_act, giro_act, k_act = mejor_c[0], mejor_c[1], mejor_c[2], mejor_c[3]
        print(f"  -> se queda el giro de {giro_act:.0f}°")

    # Etapa 2: tilt extra en Z1 y Z2
    mejor_c = None
    for d in TILT_EXTRA:
        cand = act.copy()
        m = cand.dentro_diseno & cand.zona.isin([1, 2])
        cand.loc[m, "tilt_total_deg"] += d
        cand = actualizar_tilt(cand)
        ok, c, r, k = probar("2", f"+{d:.0f}° de tilt en Z1 y Z2", cand)
        if ok and (mejor_c is None or mejor(k, mejor_c[3])):
            mejor_c = (c, r, d, k)
    if mejor_c:
        act, r_act, k_act = mejor_c[0], mejor_c[1], mejor_c[3]
        print(f"  -> se queda +{mejor_c[2]:.0f}° de tilt en Z1 y Z2")

    # Etapa 3: ajustes dirigidos a las zonas débiles
    for grupo, desc in (("borde", f"tilt {AJ_TILT_BORDE:+.0f}° en sectores de manchas de borde"),
                        ("eje", "azimut hacia las manchas fuera de eje"), ("relieve", f"+{AJ_POT:.0f} dB en sectores de manchas por relieve")):
        df = manchas(ctx, r_act, act, radios)
        cand, n_ajust = ajuste_dirigido(act, df, grupo)
        if n_ajust == 0:
            print(f"  [3] {desc}: sin manchas de ese tipo")
            continue
        ok, c, r, k = probar("3", f"{desc} ({n_ajust} sectores)", cand)
        if ok:
            act, r_act, k_act = c, r, k

    # Etapa 4: densificación
    nuevos = 0
    for ronda in range(1, RONDAS + 1):
        if k_act["cob"] >= OBJETIVO + MARGEN_FIN:
            print("  [4] el objetivo ya se cumple con margen: no hace falta densificar más")
            break
        df = manchas(ctx, r_act, act, radios)
        cand, n_nuevos = sitios_nuevos(ctx, act, df, radios, valido, giro_act, MAX_NUEVOS - nuevos, nuevos)
        if n_nuevos == 0:
            print("  [4] no quedan manchas grandes donde poner un sitio")
            break
        ok, c, r, k = probar("4", f"ronda {ronda}: {n_nuevos} sitios nuevos", cand)
        if not ok:
            break
        act, r_act, k_act = c, r, k
        nuevos += n_nuevos
        if nuevos >= MAX_NUEVOS:
            break

    tabla = pd.DataFrame(reg)
    print("\n=== Resumen de pruebas (malla de 50 m) ===")
    print(tabla.to_string(index=False))
    tabla.to_csv(DATOS / f"optimizacion_{capa}.csv", index=False)

    # Comparación final en malla de 25 m
    print("\n===== Comparación final en malla de 25 m =====")
    ctxF = sim.preparar(capa, 1)
    print("Antes:")
    rA = sim.simular(ctxF, tx0, verbose=False)
    kA = sim.indicadores(ctxF, rA)
    print("Después:")
    rD = sim.simular(ctxF, act, verbose=False)
    kD = sim.indicadores(ctxF, rD)
    comp = [("Cobertura sin sombra (%)", 100 * kA["cob_sin"], 100 * kD["cob_sin"]),
            ("Cobertura con sombra (%)", 100 * kA["cob"], 100 * kD["cob"]),
            ("Probabilidad puntual >= 90 % (%)", 100 * kA["p90"], 100 * kD["p90"]),
            ("RSRP p5 (dBm)", kA["rsrp"][0], kD["rsrp"][0]),
            ("SINR p5 (dB)", kA["sinr"][0], kD["sinr"][0]),
            ("SINR p50 (dB)", kA["sinr"][1], kD["sinr"][1]),
            ("Área con SINR >= -3 dB (%)", 100 * kA["sinr_ge"][-3.0], 100 * kD["sinr_ge"][-3.0]),
            ("Área con SINR >= 0 dB (%)", 100 * kA["sinr_ge"][0.0], 100 * kD["sinr_ge"][0.0]),
            ("Throughput p5 (Mbps)", kA["thr"][0], kD["thr"][0]),
            ("Throughput p50 (Mbps)", kA["thr"][1], kD["thr"][1]),
            ("Área débil (km²)", kA["debil_km2"], kD["debil_km2"]),
            ("Sitios en la zona de diseño", tx0[tx0.dentro_diseno].id_sitio.nunique(), act[act.dentro_diseno].id_sitio.nunique()),
            ("Sitios nuevos", 0, act[act.nuevo].id_sitio.nunique())]
    comp = pd.DataFrame(comp, columns=["indicador", "antes", "despues"]).round(2)
    comp["cambio"] = (comp.despues - comp.antes).round(2)
    print(comp.to_string(index=False))
    for z in (1, 2, 3):
        print(f"  Z{z}: cobertura con sombra {100 * kA['zonas'][z]['cob']:.2f} % -> {100 * kD['zonas'][z]['cob']:.2f} %")
    print(f"  Objetivo del 95 % con sombra: {'CUMPLE' if kD['cob'] >= OBJETIVO else 'NO CUMPLE'} ({100 * kD['cob']:.2f} %)")
    comp.to_csv(DATOS / f"comparacion_{capa}.csv", index=False)

    # Archivos de salida
    cols = [c for c in act.columns if c != "geometry"]
    act[cols].to_csv(DATOS / f"transmisores_{capa}_opt.csv", index=False)
    for nombre, tabla_tx in ((f"transmisores_{capa}_opt", act), (f"sitios_nuevos_{capa}", act[act.nuevo])):
        if len(tabla_tx) == 0:
            continue
        g = gpd.GeoDataFrame(tabla_tx.copy(), geometry=[Point(a, b) for a, b in zip(tabla_tx.x_utm, tabla_tx.y_utm)], crs=CRS)
        ruta = DATOS / f"{nombre}.gpkg"
        if ruta.exists():
            ruta.unlink()
        g.to_file(ruta, layer="transmisores", driver="GPKG")
    cmp_ = tx0.merge(act, on="id_tx", suffixes=("_antes", "_despues"))
    cambios = cmp_[(cmp_.azimut_deg_antes != cmp_.azimut_deg_despues) | (cmp_.tilt_total_deg_antes != cmp_.tilt_total_deg_despues) |
                   (cmp_.dp_db_antes != cmp_.dp_db_despues)]
    cambios[["id_tx", "azimut_deg_antes", "azimut_deg_despues", "tilt_total_deg_antes", "tilt_total_deg_despues", "dp_db_despues"]].round(1).to_csv(
        DATOS / f"cambios_{capa}.csv", index=False)
    carpeta = DATOS / f"sim_{capa}_opt"
    sim.guardar(ctxF, rD, act, carpeta)
    fig, ax = plt.subplots(1, 2, figsize=(12, 4.5))
    dis = ctxF.zz > 0
    for r_, nombre, color in ((rA, "antes", "gray"), (rD, "después", "tab:blue")):
        v = np.sort(r_.mejor[dis])
        ax[0].plot(v, 100 * np.arange(1, len(v) + 1) / len(v), label=nombre, color=color)
        w = np.sort(r_.sinr[dis])
        ax[1].plot(w, 100 * np.arange(1, len(w) + 1) / len(w), label=nombre, color=color)
    ax[0].axvline(ctxF.umbral, color="red", ls="--")
    ax[0].set(xlabel="RSRP (dBm)", ylabel="% del área", title=f"CDF de RSRP {capa}: antes y después")
    ax[1].set(xlabel="SINR (dB)", ylabel="% del área", title=f"CDF de SINR {capa}: antes y después")
    ax[0].legend()
    fig.savefig(carpeta / f"comparacion_cdf_{capa}.png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    print(f"\nGuardado: optimizacion_{capa}.csv, comparacion_{capa}.csv, cambios_{capa}.csv, transmisores_{capa}_opt (.csv y .gpkg), "
          f"sitios_nuevos_{capa}.gpkg y la carpeta sim_{capa}_opt (mapas, rasters y comparación de CDF)")


if __name__ == "__main__":
    main()
