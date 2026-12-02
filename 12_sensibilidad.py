"""Paso 12: sensibilidad de la red optimizada para LTE o NR.

Simula UNA vez la red optimizada (transmisores_XXX_opt.csv, malla de 25 m) y luego recalcula los indicadores
cuando cambian los supuestos. Es una aproximación: el mejor servidor de cada píxel se mantiene fijo.
Casos:
  - sigma exterior de 10 dB (en vez del valor del Excel)
  - 3 dB y 6 dB de pérdida adicional uniforme (vegetación densa, o menos potencia en las estaciones base)
  - pérdida O2I de tipo alto (edificios con vidrio de alta pérdida) en las zonas con cobertura interior
  - sin relieve (se quita la difracción) y relieve doble (la difracción se duplica)

SE EJECUTA EN LA TERMINAL DE VS CODE (con el entorno .venv activo), después del script 10:
    python 12_sensibilidad.py LTE
    python 12_sensibilidad.py NR
"""
import importlib.util
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from openpyxl import load_workbook
from scipy.special import ndtr

BASE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("sim08", BASE / "08_simulacion.py")
sim = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sim)
DATOS, EXCEL = sim.DATOS, sim.EXCEL
SIGMA_ALTA = 10.0       # dB, sigma exterior del caso pesimista (SUPUESTO)
OBJETIVO = 0.95


def leer_excel(capa):
    wb = load_workbook(EXCEL, data_only=True)
    ent = {}
    for fila in wb["Entradas"].iter_rows(values_only=True):
        a = fila[0]
        if isinstance(a, str):
            if a.startswith("Desviación del desvanecimiento por sombra, exterior"):
                ent["sigma"] = float(fila[2])
            if a.startswith("σ de la pérdida O2I, tipo alta"):
                ent["sig_alta"] = float(fila[2])
            if a.startswith("σ de la pérdida O2I, tipo baja"):
                ent["sig_baja"] = float(fila[2])
    lb = {}
    for fila in wb[f"LinkBudget_{capa}"].iter_rows(values_only=True):
        a = fila[0]
        if isinstance(a, str):
            if a.startswith("Pérdida de pared, tipo baja"):
                lb["twl"] = float(fila[2])
            if a.startswith("Pérdida de pared, tipo alta"):
                lb["twh"] = float(fila[2])
    if len(ent) != 3 or len(lb) != 2:
        raise SystemExit("No encontré en el Excel los datos de sigma y de O2I (hojas Entradas y LinkBudget).")
    return ent, lb


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("LTE", "NR"):
        raise SystemExit("Uso: python 12_sensibilidad.py LTE   (o NR)")
    capa = sys.argv[1]
    ruta = DATOS / f"transmisores_{capa}_opt.csv"
    if not ruta.exists():
        raise SystemExit(f"Falta {ruta}. Corre antes el script 10 para {capa}.")
    ent, lb = leer_excel(capa)
    print(f"===== Sensibilidad {capa} (red optimizada, malla de 25 m) =====")
    ctx = sim.preparar(capa, 1)
    tx = pd.read_csv(ruta)
    r = sim.simular(ctx, tx)
    dis = ctx.zz > 0
    ok = r.ok
    s_lin = 10 ** (r.mejor / 10)
    i_lin = np.maximum(r.total - s_lin, 0.0)
    o2i = np.array(ctx.lb["o2i"])[np.where(ctx.zz == 0, 2, ctx.zz - 1)] > 0       # píxeles con cobertura interior
    sig_base = ctx.sigma
    sig_ext = ent["sigma"]
    sig_o2i_sq = np.maximum(sig_base ** 2 - sig_ext ** 2, 0.0)
    umbral = ctx.umbral
    ceros = np.zeros_like(r.mejor)

    def caso(nombre, pierde_s=ceros, pierde_i=None, sigma=sig_base):
        pierde_i = pierde_s if pierde_i is None else pierde_i
        mejor = r.mejor - pierde_s
        s2 = s_lin * 10 ** (-pierde_s / 10)
        i2 = i_lin * 10 ** (-pierde_i / 10)
        sinr = 10 * np.log10(s2 / np.maximum(i2 + ctx.ruido, 1e-30))
        prob = ndtr((mejor - umbral) / sigma)
        return {"caso": nombre, "cob_sin_sombra_%": 100 * float((mejor[dis] >= umbral).mean()),
                "cob_con_sombra_%": 100 * float(prob[dis].mean()), "prob_90_%": 100 * float((mejor >= umbral + 1.2816 * sigma)[dis].mean()),
                "rsrp_p5_dBm": float(np.percentile(mejor[dis], 5)), "sinr_p5_dB": float(np.percentile(sinr[dis], 5)),
                "sinr_ge_-3dB_%": 100 * float((sinr[dis] >= -3).mean()),
                "area_debil_km2": float((dis & (mejor < umbral)).sum() * ctx.S ** 2 / 1e6)}

    delta_o2i = np.where(o2i, lb["twh"] - lb["twl"], 0.0)
    sig_alta_o2i = np.where(o2i, np.sqrt(sig_ext ** 2 + ent["sig_alta"] ** 2), sig_base)
    filas = [caso("Base (red optimizada)"),
             caso(f"Sigma exterior {SIGMA_ALTA:.0f} dB", sigma=np.sqrt(sig_o2i_sq + SIGMA_ALTA ** 2)),
             caso("+3 dB de pérdida uniforme (vegetación o -3 dB de potencia)", pierde_s=ceros + 3.0),
             caso("+6 dB de pérdida uniforme", pierde_s=ceros + 6.0),
             caso(f"O2I de tipo alto (+{lb['twh'] - lb['twl']:.1f} dB) en las zonas con cobertura interior", pierde_s=delta_o2i, sigma=sig_alta_o2i),
             caso("Sin relieve (difracción = 0), aproximado", pierde_s=-r.ld, pierde_i=ceros),
             caso("Relieve doble (difracción x2), aproximado", pierde_s=r.ld, pierde_i=ceros)]
    t = pd.DataFrame(filas)
    t["cambio_cob_sombra_pts"] = (t["cob_con_sombra_%"] - t.loc[0, "cob_con_sombra_%"]).round(2)
    t["cumple_95"] = np.where(t["cob_con_sombra_%"] >= 100 * OBJETIVO, "sí", "no")
    t = t.round(2)
    pd.set_option("display.width", 250)
    pd.set_option("display.max_colwidth", 70)
    print(t[["caso", "cob_sin_sombra_%", "cob_con_sombra_%", "cambio_cob_sombra_pts", "cumple_95", "sinr_p5_dB", "sinr_ge_-3dB_%", "area_debil_km2"]].to_string(index=False))
    t.to_csv(DATOS / f"sensibilidad_{capa}.csv", index=False)
    fig, ax = plt.subplots(figsize=(10, 4.8))
    ax.barh(range(len(t)), t["cob_con_sombra_%"], color=["#1f4e79"] + ["#6fa8dc"] * (len(t) - 1))
    ax.axvline(100 * OBJETIVO, color="red", ls="--", label="objetivo 95 %")
    ax.set_yticks(range(len(t)))
    ax.set_yticklabels([c[:48] for c in t.caso], fontsize=8)
    ax.invert_yaxis()
    ax.set_xlim(min(85, t["cob_con_sombra_%"].min() - 2), 100)
    ax.set(xlabel="Cobertura de área con sombra (%)", title=f"Sensibilidad {capa}")
    ax.legend()
    fig.savefig(DATOS / f"sensibilidad_{capa}.png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    print(f"\nGuardado: sensibilidad_{capa}.csv y sensibilidad_{capa}.png (carpeta datos)")


if __name__ == "__main__":
    main()
