"""Paso 9: diagnóstico de zonas débiles (cobertura y SINR) para LTE o NR.

Lee lo que dejó el script 08 y responde: ¿dónde está lo débil, cuánto mide, qué lo causa (relieve, distancia al
sitio, apuntado de la antena) y qué conviene probar primero? También mide la brecha contra el objetivo del 95 %
y revisa cuánta difracción por relieve vio realmente la simulación.

SE EJECUTA EN LA TERMINAL DE VS CODE (con el entorno .venv activo), después del 08:
    python 09_zonas_debiles.py LTE
    python 09_zonas_debiles.py NR
"""
import math
import os
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from openpyxl import load_workbook
from pyproj import Transformer
from rasterio.features import shapes
from scipy import ndimage as ndi
from shapely.geometry import shape

BASE = Path(__file__).resolve().parent
DATOS = Path(os.environ.get("CAJAMARCA_DATOS", BASE / "datos"))
EXCEL = Path(os.environ.get("CAJAMARCA_EXCEL", BASE / "Planificacion_LinkBudget_Cajamarca_v1.xlsx"))
CRS = "EPSG:32717"
UMBRAL_RSRP = -105.0     # dBm, ficha
OBJETIVO = 0.95          # ficha: al menos el 95 % del área
SINR_MIN = -3.0          # dB, umbral de SINR para el diagnóstico (SUPUESTO: la consigna no da un número)
LD_RELIEVE = 3.0         # dB, desde aquí la causa se marca como relieve
FRAC_LEJOS = 0.85        # fracción del radio de celda desde la que se considera "lejos del sitio"
FUERA_EJE = 40.0         # grados entre el eje del sector y la dirección al punto débil


def radios_excel():
    wb = load_workbook(EXCEL, data_only=True)
    out, capa = {}, None
    for fila in wb["Resumen"].iter_rows(values_only=True):
        a = fila[0]
        if isinstance(a, str) and a.startswith("Capa "):
            capa = "LTE" if "LTE" in a else "NR"
            out[capa] = {}
        elif capa and isinstance(a, str) and a[:1] == "Z" and a[1:2] in "123":
            out[capa][int(a[1])] = float(fila[4]) * 1000
    return out


def leer(ruta):
    with rasterio.open(ruta) as s:
        return s.read(1), s.transform, s.nodata


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("LTE", "NR"):
        raise SystemExit("Uso: python 09_zonas_debiles.py LTE   (o NR)")
    capa = sys.argv[1]
    sim = DATOS / f"sim_{capa}"
    rsrp, ts, nd = leer(sim / "rsrp.tif")
    sinr = leer(sim / "sinr.tif")[0]
    ld = leer(sim / "difraccion.tif")[0]
    prob = leer(sim / "prob_cobertura.tif")[0]
    serv = leer(sim / "servidor.tif")[0]
    zonas = leer(DATOS / "zonas_25.tif")[0]
    pend = leer(DATOS / "pendiente_utm25.tif")[0].astype("float32")
    h, w = rsrp.shape
    paso = int(round(zonas.shape[0] / h))
    zonas, pend = zonas[::paso, ::paso][:h, :w], pend[::paso, ::paso][:h, :w]
    S = ts.a
    ha = S * S / 1e4
    tx = pd.read_csv(sim / "indice_servidor.csv").merge(
        pd.read_csv(DATOS / f"transmisores_{capa}.csv")[["id_tx", "x_utm", "y_utm"]], on="id_tx")
    radios = radios_excel()[capa]
    tr = Transformer.from_crs(CRS, 4326, always_xy=True)
    valido = rsrp != nd
    dis = (zonas > 0) & valido
    print(f"===== Diagnóstico {capa} | malla de {S:.0f} m | zona de diseño: {dis.sum() * S * S / 1e6:.1f} km² =====")

    # ---- 1. brecha contra el objetivo
    cob_sombra = float(prob[dis].mean())
    cob_sin = float((rsrp[dis] >= UMBRAL_RSRP).mean())
    km2_dis = dis.sum() * S * S / 1e6
    print("\n1) Brecha contra el objetivo del 95 %")
    print(f"   Sin sombra: {100 * cob_sin:.2f} %  |  con sombra log-normal: {100 * cob_sombra:.2f} %")
    brecha = OBJETIVO - cob_sombra
    if brecha > 0:
        print(f"   Faltan {100 * brecha:.2f} puntos con sombra (equivale a {brecha * km2_dis:.2f} km² de probabilidad de cobertura)")
    else:
        print(f"   Con sombra el objetivo se cumple, con {100 * -brecha:.2f} puntos de holgura")

    # ---- 2. difracción realmente vista
    print("\n2) Difracción por relieve vista por el mejor servidor")
    print("   Zona: % de píxeles con > 0.5 dB | p95 | p99 | máx (dB)")
    for z in (1, 2, 3):
        m = (zonas == z) & valido
        if m.any():
            v = ld[m]
            print(f"   Z{z}: {100 * (v > 0.5).mean():5.1f} % | {np.percentile(v, 95):5.1f} | {np.percentile(v, 99):5.1f} | {v.max():5.1f}")

    # ---- 3. SINR bajo
    print(f"\n3) Área con SINR < {SINR_MIN:+.0f} dB (carga completa)")
    for z in (1, 2, 3):
        m = (zonas == z) & valido
        if m.any():
            print(f"   Z{z}: {100 * (sinr[m] < SINR_MIN).mean():5.1f} %  (p5 {np.percentile(sinr[m], 5):.1f} dB)")

    # ---- 4. zonas débiles de cobertura
    debil = dis & (rsrp < UMBRAL_RSRP)
    lab, n = ndi.label(debil, structure=np.ones((3, 3)))
    print(f"\n4) Zonas débiles (RSRP < {UMBRAL_RSRP:.0f} dBm) dentro del diseño: {n} manchas, {debil.sum() * S * S / 1e6:.2f} km²")
    if n == 0:
        print("   No hay píxeles débiles.")
        return
    filas = []
    ids = np.arange(1, n + 1)
    fi_all, ci_all = np.nonzero(lab)
    etiqueta = lab[fi_all, ci_all]
    for k in ids:
        sel = etiqueta == k
        fi, ci = fi_all[sel], ci_all[sel]
        x = ts.c + (ci + 0.5) * S
        y = ts.f - (fi + 0.5) * S
        zona = int(np.bincount(zonas[fi, ci]).argmax())
        s_idx = serv[fi, ci]
        s_idx = s_idx[s_idx >= 0]
        idx_serv = int(np.bincount(s_idx).argmax()) if len(s_idx) else -1
        fila = {"mancha": int(k), "area_ha": round(len(fi) * ha, 2), "zona": zona,
                "rsrp_medio": round(float(rsrp[fi, ci].mean()), 1), "rsrp_min": round(float(rsrp[fi, ci].min()), 1),
                "pendiente_media_pct": round(float(pend[fi, ci].mean()), 1), "difraccion_media_db": round(float(ld[fi, ci].mean()), 1),
                "x_utm": round(float(x.mean()), 1), "y_utm": round(float(y.mean()), 1)}
        lon, lat = tr.transform(fila["x_utm"], fila["y_utm"])
        fila["lon"], fila["lat"] = round(lon, 6), round(lat, 6)
        if idx_serv >= 0:
            t = tx[tx["indice"] == idx_serv].iloc[0]
            dist = float(np.hypot(x - t.x_utm, y - t.y_utm).mean())
            rumbo = math.degrees(math.atan2(fila["x_utm"] - t.x_utm, fila["y_utm"] - t.y_utm)) % 360
            fuera = abs((rumbo - t.azimut_deg + 180) % 360 - 180)
            fila.update({"sector_servidor": t.id_tx, "dist_servidor_m": round(dist), "fuera_de_eje_deg": round(fuera),
                         "tilt_servidor_deg": t.tilt_total_deg})
            r_zona = radios.get(zona if zona in (1, 2, 3) else 3, radios[3])
            if fila["difraccion_media_db"] >= LD_RELIEVE:
                causa, sug = "Relieve (difracción)", "Densificar: sitio nuevo cerca o subir el sitio vecino"
            elif dist >= FRAC_LEJOS * r_zona and fuera <= FUERA_EJE:
                causa, sug = "Borde de celda", "Bajar el tilt 1 a 2° del sector servidor o subir su potencia"
            elif fuera > FUERA_EJE:
                causa, sug = "Fuera del eje del sector", "Girar el azimut del sector servidor hacia la mancha"
            else:
                causa, sug = "Cobertura marginal", "Revisar tilt y vecinos; si persiste, sitio nuevo"
            fila.update({"causa_probable": causa, "primera_prueba": sug})
        filas.append(fila)
    df = pd.DataFrame(filas).sort_values("area_ha", ascending=False).reset_index(drop=True)
    print("   Las 12 manchas más grandes:")
    cols = ["mancha", "area_ha", "zona", "rsrp_medio", "difraccion_media_db", "dist_servidor_m", "fuera_de_eje_deg", "causa_probable"]
    print(df[cols].head(12).to_string(index=False))
    print("\n   Área débil por causa probable:")
    print(df.groupby("causa_probable")["area_ha"].agg(["count", "sum"]).rename(columns={"count": "manchas", "sum": "ha"}).round(1).to_string())
    print("\n   Área débil por zona:")
    for z in (1, 2, 3):
        m = (zonas == z) & valido
        a = (debil & (zonas == z)).sum() * S * S / 1e6
        print(f"   Z{z}: {a:.2f} km² ({100 * a / (m.sum() * S * S / 1e6):.2f} % de la zona)")

    salida = sim / f"zonas_debiles_{capa}"
    df.to_csv(str(salida) + ".csv", index=False)
    pol = [{"mancha": int(v), "geometry": shape(g)} for g, v in shapes(lab.astype("int32"), mask=lab > 0, transform=ts, connectivity=8)]
    g = gpd.GeoDataFrame(pol, crs=CRS).dissolve(by="mancha").reset_index().merge(df[["mancha", "area_ha", "zona", "causa_probable"]], on="mancha", how="left")
    if Path(str(salida) + ".gpkg").exists():
        Path(str(salida) + ".gpkg").unlink()
    g.to_file(str(salida) + ".gpkg", layer="manchas", driver="GPKG")
    print(f"\nGuardado: {salida.name}.csv y {salida.name}.gpkg (carpeta {sim.name}). Arrastra el .gpkg a QGIS para verlas.")


if __name__ == "__main__":
    main()
