"""Paso 15: copia a informe/figuras y presentacion/figuras las imágenes que usan el informe y la presentación.

SE EJECUTA EN LA TERMINAL DE VS CODE (con el entorno .venv activo), después del script 13:
    python 15_exportar_figuras.py
"""
import os
import shutil
from pathlib import Path

import pandas as pd

BASE = Path(__file__).resolve().parent
DATOS = Path(os.environ.get("CAJAMARCA_DATOS", BASE / "datos"))
# nombre de destino: archivo de origen (relativo a datos)
FIGURAS = {
    "zona_diseno.png": "vista_zona_diseno.png",
    "sitios_inicial_LTE.png": "vista_sitios_LTE.png",
    "sitios_inicial_NR.png": "vista_sitios_NR.png",
    "rsrp_antes_LTE.png": "sim_LTE/mapa_rsrp_LTE.png",
    "rsrp_antes_NR.png": "sim_NR/mapa_rsrp_NR.png",
    "rsrp_despues_LTE.png": "sim_LTE_opt/mapa_rsrp_LTE.png",
    "rsrp_despues_NR.png": "sim_NR_opt/mapa_rsrp_NR.png",
    "sinr_antes_LTE.png": "sim_LTE/mapa_sinr_LTE.png",
    "sinr_antes_NR.png": "sim_NR/mapa_sinr_NR.png",
    "sinr_despues_LTE.png": "sim_LTE_opt/mapa_sinr_LTE.png",
    "sinr_despues_NR.png": "sim_NR_opt/mapa_sinr_NR.png",
    "thr_despues_LTE.png": "sim_LTE_opt/mapa_throughput_LTE.png",
    "thr_despues_NR.png": "sim_NR_opt/mapa_throughput_NR.png",
    "cdf_comparacion_LTE.png": "sim_LTE_opt/comparacion_cdf_LTE.png",
    "cdf_comparacion_NR.png": "sim_NR_opt/comparacion_cdf_NR.png",
    "histogramas_LTE.png": "sim_LTE_opt/histogramas_LTE.png",
    "histogramas_NR.png": "sim_NR_opt/histogramas_NR.png",
    "plan_radio_LTE.png": "mapa_plan_radio_LTE.png",
    "plan_radio_NR.png": "mapa_plan_radio_NR.png",
    "sensibilidad_LTE.png": "sensibilidad_LTE.png",
    "sensibilidad_NR.png": "sensibilidad_NR.png",
}


def tabla_sectores(capa, filas=40):
    """Escribe informe/tablas/sectores_XXX.tex con los primeros sectores de la zona de diseño (muestra para el anexo)."""
    ruta = DATOS / f"plan_radio_{capa}.csv"
    if not ruta.exists():
        print(f"No encuentro {ruta.name}; no se crea la tabla de sectores de {capa}.")
        return
    df = pd.read_csv(ruta)
    df = df[df.dentro_diseno].head(filas)
    cuerpo = []
    for r in df.itertuples(index=False):
        cuerpo.append(f"{r.id_tx.replace('_', chr(92) + '_')} & {int(r.zona)} & {r.x_utm:.0f} & {r.y_utm:.0f} & {r.azimut_deg:.0f} & "
                      f"{r.tilt_total_deg:.1f} & {int(r.pci)} & {int(r.prach_raiz_inicial)} & {int(r.prach_ncs)} & {int(r.tac)} \\\\")
    carpeta = BASE / "informe" / "tablas"
    carpeta.mkdir(parents=True, exist_ok=True)
    texto = ("\\begin{center}\\scriptsize\\begin{tabular}{lrrrrrrrrr}\\toprule\n"
             "Sector & Zona & X & Y & Azimut & Tilt & PCI & Raíz & $N_{CS}$ & TAC \\\\\\midrule\n"
             + "\n".join(cuerpo) + "\n\\bottomrule\\end{tabular}\\\\[2pt]\\textit{Sectores " + capa + " (muestra de " + str(len(df)) + ").}\\end{center}\n")
    (carpeta / f"sectores_{capa}.tex").write_text(texto, encoding="utf-8")
    print(f"Tabla de sectores {capa}: {len(df)} filas -> informe/tablas/sectores_{capa}.tex")


def main():
    for capa in ("LTE", "NR"):
        tabla_sectores(capa)
    destinos = [BASE / "informe" / "figuras", BASE / "presentacion" / "figuras"]
    for d in destinos:
        d.mkdir(parents=True, exist_ok=True)
    copiadas, faltan = 0, []
    for nombre, origen in FIGURAS.items():
        ruta = DATOS / origen
        if not ruta.exists():
            faltan.append(origen)
            continue
        for d in destinos:
            shutil.copy2(ruta, d / nombre)
        copiadas += 1
    print(f"Figuras copiadas: {copiadas} de {len(FIGURAS)} (a informe/figuras y presentacion/figuras)")
    if faltan:
        print("No encontré estas (el informe pone un recuadro en su lugar):")
        for f in faltan:
            print("  -", f)


if __name__ == "__main__":
    main()
