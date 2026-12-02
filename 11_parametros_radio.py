"""Paso 11: plan de parámetros de radio para LTE o NR: PCI, PRACH, Timing Advance y Tracking Areas.

Usa la red optimizada (script 10) y su mapa de mejor servidor (script 10 -> carpeta sim_XXX_opt).
  - Vecinos: dos sectores son vecinos si sus zonas de mejor servidor se tocan (al menos MIN_CONTACTO pares de
    píxeles) o si son del mismo sitio.
  - PCI = 3*N1 + N2. Duras: sin colisión (vecinos distintos) y sin confusión (los vecinos de un sector tienen PCI
    distintos entre sí). Blandas, reducidas al mínimo: mismo PCI mod 3 entre vecinos (PSS) y mismo PCI mod 30
    entre vecinos (secuencias de referencia de subida); en NR también mod 4 (DMRS del PBCH).
  - PRACH: raíz Zadoff-Chu y N_CS dimensionados con el radio efectivo de cada celda; vecinos con raíces distintas.
  - Timing Advance: pasos máximos según la distancia a la que se sirve a los usuarios.
  - Tracking Areas: k-means de los sitios (unos SITIOS_POR_TA por TA) y lista de TA (TAL) con las TA vecinas.

SE EJECUTA EN LA TERMINAL DE VS CODE (con el entorno .venv activo), después del script 10:
    python 11_parametros_radio.py LTE
    python 11_parametros_radio.py NR
"""
import math
import os
import sys
from collections import Counter
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import rasterio
from openpyxl import load_workbook
from sklearn.cluster import KMeans

BASE = Path(__file__).resolve().parent
DATOS = Path(os.environ.get("CAJAMARCA_DATOS", BASE / "datos"))
EXCEL = Path(os.environ.get("CAJAMARCA_EXCEL", BASE / "Planificacion_LinkBudget_Cajamarca_v1.xlsx"))
PX = 25.0
C_LUZ = 299792458.0

# ---- Supuestos y parámetros (SUPUESTOS de diseño; las tablas de la norma hay que verificarlas contra el PDF) ----
MIN_CONTACTO = 3                    # pares de píxeles en contacto para que dos sectores sean vecinos
SITIOS_POR_TA = 45                  # sitios por Tracking Area (aprox.)
TAC_BASE = {"LTE": 1001, "NR": 2001}
N1_MAX = {"LTE": 168, "NR": 336}    # N_ID^(1): 0..167 en LTE (504 PCI) y 0..335 en NR (1008 PCI)
PESO_MOD30, PESO_MOD4 = 1, 1
DELAY_SPREAD_US = 2.0               # microsegundos de dispersión de retardo que se reserva en el PRACH
GUARDA_MUESTRAS = 2                 # muestras de guarda en el N_CS
N_PREAMBULOS = 64                   # preámbulos por celda
# N_CS del conjunto sin restricción (zeroCorrelationZoneConfig 0..15). Verificar: TS 36.211 tabla 5.7.2-2 y
# TS 38.211 tablas 6.3.3.1-5 (L=839) y 6.3.3.1-7 (L=139)
NCS_839 = [0, 13, 15, 18, 22, 26, 32, 38, 46, 59, 76, 93, 119, 167, 279, 419]
NCS_139 = [0, 2, 4, 6, 8, 10, 12, 13, 15, 17, 19, 23, 27, 34, 46, 69]
# (nombre, longitud ZC, separación de subportadora del PRACH en Hz, raíces lógicas disponibles, tabla de N_CS)
FORMATOS = {
    "LTE": [("larga 839 (formato 0)", 839, 1250.0, 838, NCS_839)],
    "NR": [("corta 139 (SCS 30 kHz)", 139, 30000.0, 138, NCS_139), ("larga 839 (formato 0)", 839, 1250.0, 838, NCS_839)],
}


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


def adyacencia(serv, n):
    """Aristas entre sectores cuyas zonas de mejor servidor se tocan. Devuelve {(u, v): contactos}."""
    pares = []
    for a, b in ((serv[:, :-1], serv[:, 1:]), (serv[:-1, :], serv[1:, :])):
        m = (a >= 0) & (b >= 0) & (a != b)
        pares.append(np.stack([np.minimum(a[m], b[m]), np.maximum(a[m], b[m])], axis=1))
    pares = np.concatenate(pares)
    u, cnt = np.unique(pares, axis=0, return_counts=True)
    return {(int(a), int(b)): int(c) for (a, b), c in zip(u, cnt) if c >= MIN_CONTACTO}


def vecinos(tx, aristas):
    n = len(tx)
    nbr = [dict() for _ in range(n)]
    for (u, v), c in aristas.items():
        nbr[u][v] = c
        nbr[v][u] = c
    por_sitio = tx.groupby("id_sitio").indices
    for idx in por_sitio.values():          # sectores del mismo sitio: siempre vecinos
        for a in idx:
            for b in idx:
                if a != b:
                    nbr[a][b] = max(nbr[a].get(b, 0), 10 ** 6)
    return nbr


def dos_saltos(nbr):
    d2 = []
    for v in range(len(nbr)):
        s = set(nbr[v])
        for u in nbr[v]:
            s |= set(nbr[u])
        s.discard(v)
        d2.append(s)
    return d2


def asignar_n2(tx, nbr, reinicios=40):
    """N_ID^(2) (PCI mod 3): permutación 0/1/2 por sitio que minimiza los vecinos con el mismo valor.
    Se prueba el patrón por número de sector y varios arranques al azar; se queda el de menor conflicto."""
    n = len(tx)
    sitios = [list(idx) for idx in tx.groupby("id_sitio").indices.values()]
    perms = [(0, 1, 2), (1, 2, 0), (2, 0, 1), (0, 2, 1), (2, 1, 0), (1, 0, 2)]
    rng = np.random.default_rng(1)

    def descenso(n2):
        for _ in range(40):
            mejoro = False
            for idx in sitios:
                propios = set(idx)

                def costo(p):
                    return sum(w for i, pi in zip(idx, p) for u, w in nbr[i].items() if u not in propios and n2[u] == pi)
                actual = tuple(n2[i] for i in idx)
                mejor_p, mejor_c = actual, costo(actual)
                for p in perms:
                    p = p[:len(idx)]
                    if len(set(p)) < len(p):
                        continue
                    c = costo(p)
                    if c < mejor_c:
                        mejor_p, mejor_c = p, c
                if mejor_p != actual:
                    for i, pi in zip(idx, mejor_p):
                        n2[i] = pi
                    mejoro = True
            if not mejoro:
                break
        return n2

    def total(n2):
        return sum(w for v in range(n) for u, w in nbr[v].items() if u > v and n2[u] == n2[v] and w < 10 ** 6)

    mejor, mejor_c = None, None
    for r in range(reinicios):
        n2 = ((tx.sector.values - 1) % 3).copy()
        if r > 0:
            for idx in sitios:
                p = perms[rng.integers(6)][:len(idx)]
                for i, pi in zip(idx, p):
                    n2[i] = pi
        n2 = descenso(n2)
        c = total(n2)
        if mejor is None or c < mejor_c:
            mejor, mejor_c = n2.copy(), c
    return mejor


def asignar_pci(capa, nbr, d2, n2, xs, ys):
    n = len(nbr)
    pci = np.full(n, -1)
    usados = {}

    def mejor_pci(v):
        prohibidos = {pci[u] for u in d2[v] if pci[u] >= 0}
        c30 = Counter(pci[u] % 30 for u in nbr[v] if pci[u] >= 0)
        c4 = Counter(pci[u] % 4 for u in nbr[v] if pci[u] >= 0)
        mejor = None
        for n1 in range(N1_MAX[capa]):
            p = 3 * n1 + int(n2[v])
            if p in prohibidos:
                continue
            costo = PESO_MOD30 * c30.get(p % 30, 0) + (PESO_MOD4 * c4.get(p % 4, 0) if capa == "NR" else 0)
            otros = [i for i in usados.get(p, []) if i != v]
            dist = float(np.min(np.hypot(xs[otros] - xs[v], ys[otros] - ys[v]))) if otros else 1e9
            clave = (costo, -dist, n1)
            if mejor is None or clave < mejor[0]:
                mejor = (clave, p)
        if mejor is None:
            raise SystemExit(f"No hay PCI libre para el sector {v}: hay demasiados vecinos a dos saltos.")
        return mejor

    orden = sorted(range(n), key=lambda v: (-len(d2[v]), v))
    for v in orden:
        _, p = mejor_pci(v)
        pci[v] = p
        usados.setdefault(p, []).append(v)
    for _ in range(4):                      # reparación de conflictos blandos
        cambios = 0
        for v in orden:
            c30 = sum(1 for u in nbr[v] if pci[u] % 30 == pci[v] % 30)
            c4 = sum(1 for u in nbr[v] if pci[u] % 4 == pci[v] % 4) if capa == "NR" else 0
            if c30 + c4 == 0:
                continue
            usados[pci[v]].remove(v)
            clave, p = mejor_pci(v)
            if p != pci[v] and clave[0] < PESO_MOD30 * c30 + PESO_MOD4 * c4:
                pci[v] = p
                cambios += 1
            usados.setdefault(pci[v], []).append(v)
        if cambios == 0:
            break
    return pci


def verificar_pci(capa, pci, nbr, dis):
    colisiones = sum(1 for v in range(len(nbr)) for u in nbr[v] if u > v and pci[u] == pci[v])
    confusiones = 0
    for v in range(len(nbr)):
        cuenta = Counter(pci[u] for u in nbr[v])
        confusiones += sum(1 for c in cuenta.values() if c > 1)
    aristas = [(v, u) for v in range(len(nbr)) for u in nbr[v] if u > v]
    ext = [(v, u, nbr[v][u]) for v, u in aristas if nbr[v][u] < 10 ** 6]       # vecindades entre sitios distintos
    peso_total = sum(w for _, _, w in ext)
    peso_mod3 = sum(w for v, u, w in ext if pci[v] % 3 == pci[u] % 3)
    en_dis = [(v, u, w) for v, u, w in ext if dis[v] and dis[u]]               # ambos sectores en la zona de diseño
    return {"aristas": len(aristas), "colisiones": colisiones, "confusiones": confusiones,
            "mod3_peso": 100.0 * peso_mod3 / max(peso_total, 1),
            "mod3_fuertes": sum(1 for v, u, w in ext if w >= 10 and pci[v] % 3 == pci[u] % 3),
            "mod3": sum(1 for v, u in aristas if pci[v] % 3 == pci[u] % 3),
            "mod30": sum(1 for v, u in aristas if pci[v] % 30 == pci[u] % 30),
            "mod4": sum(1 for v, u in aristas if pci[v] % 4 == pci[u] % 4) if capa == "NR" else None,
            "dis_aristas": len(en_dis), "dis_mod3": sum(1 for v, u, w in en_dis if pci[v] % 3 == pci[u] % 3),
            "dis_fuertes": sum(1 for v, u, w in en_dis if w >= 10),
            "dis_mod3_fuertes": sum(1 for v, u, w in en_dis if w >= 10 and pci[v] % 3 == pci[u] % 3),
            "dis_mod4": sum(1 for v, u, w in en_dis if pci[v] % 4 == pci[u] % 4) if capa == "NR" else None}


def plan_prach(tx, nbr, d2, d_eff, xs, ys, fmt):
    nombre, L, df_ra, n_raices, tabla = fmt
    ts = 1.0 / (df_ra * L)                                   # duración de una muestra de la secuencia (s)
    req = np.ceil((2 * d_eff / C_LUZ + DELAY_SPREAD_US * 1e-6) / ts) + GUARDA_MUESTRAS
    ncs_req = int(req[tx.dentro_diseno.values].max())
    idx = next((i for i, v in enumerate(tabla) if v >= ncs_req), None)
    if idx is None:
        return {"formato": nombre, "ok": False, "motivo": f"N_CS necesario ({ncs_req}) mayor que el máximo de la tabla"}
    ncs = tabla[idx]
    por_raiz = L // ncs
    raices = math.ceil(N_PREAMBULOS / por_raiz)
    bloques = n_raices // raices
    n = len(tx)
    blq = np.full(n, -1)
    usados = {}
    orden = sorted(range(n), key=lambda v: (-len(nbr[v]), v))
    sin_color = 0
    for v in orden:
        prohibidos = {blq[u] for u in nbr[v] if blq[u] >= 0}
        mejor = None
        for b in range(bloques):
            if b in prohibidos:
                continue
            otros = usados.get(b, [])
            dist = float(np.min(np.hypot(xs[otros] - xs[v], ys[otros] - ys[v]))) if otros else 1e9
            en_d2 = sum(1 for u in d2[v] if blq[u] == b)
            clave = (en_d2, -dist, b)
            if mejor is None or clave < mejor[0]:
                mejor = (clave, b)
        if mejor is None:
            sin_color += 1
            continue
        blq[v] = mejor[1]
        usados.setdefault(mejor[1], []).append(v)
    if sin_color:
        return {"formato": nombre, "ok": False, "motivo": f"{sin_color} sectores sin bloque libre ({bloques} bloques de raíces)"}
    conflictos = sum(1 for v in range(n) for u in nbr[v] if u > v and blq[u] == blq[v])
    dmin = min((float(np.min(np.hypot(xs[i] - xs[j], ys[i] - ys[j]))) for b, l in usados.items() if len(l) > 1
                for i in l for j in l if i != j), default=0.0)
    rango_m = ((ncs - GUARDA_MUESTRAS) * ts - DELAY_SPREAD_US * 1e-6) * C_LUZ / 2
    return {"formato": nombre, "ok": conflictos == 0, "L": L, "ncs": ncs, "zczc": idx, "por_raiz": por_raiz, "raices": raices,
            "bloques": bloques, "n_raices": n_raices, "blq": blq, "conflictos": conflictos, "reuso_min_m": dmin,
            "rango_m": rango_m, "ncs_req": ncs_req, "en_d2": int(sum(1 for v in range(n) for u in d2[v] if u > v and blq[u] == blq[v]))}


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("LTE", "NR"):
        raise SystemExit("Uso: python 11_parametros_radio.py LTE   (o NR)")
    capa = sys.argv[1]
    sim = DATOS / f"sim_{capa}_opt"
    for ruta in (DATOS / f"transmisores_{capa}_opt.csv", sim / "servidor.tif", sim / "indice_servidor.csv"):
        if not ruta.exists():
            raise SystemExit(f"Falta {ruta}. Corre antes el script 10 para {capa}.")
    tx = pd.read_csv(DATOS / f"transmisores_{capa}_opt.csv").reset_index(drop=True)
    ind = pd.read_csv(sim / "indice_servidor.csv").sort_values("indice")
    pos = {k: i for i, k in enumerate(tx.id_tx)}
    mapa = np.array([pos[k] for k in ind.id_tx])
    with rasterio.open(sim / "servidor.tif") as s:
        serv, t = s.read(1), s.transform
    serv = np.where(serv >= 0, mapa[np.clip(serv, 0, len(mapa) - 1)], -1)
    zonas = rasterio.open(DATOS / "zonas_25.tif").read(1)
    radios = radios_excel(capa)
    n = len(tx)
    xs, ys = tx.x_utm.values.astype(float), tx.y_utm.values.astype(float)
    print(f"===== Plan de radio {capa} =====")
    print(f"Sectores: {n} | sitios: {tx.id_sitio.nunique()} (en la zona de diseño: {tx[tx.dentro_diseno].id_sitio.nunique()})")

    aristas = adyacencia(serv, n)
    nbr = vecinos(tx, aristas)
    d2 = dos_saltos(nbr)
    grados = np.array([len(v) for v in nbr])
    print(f"Vecinos por sector: media {grados.mean():.1f}, máximo {grados.max()} | a dos saltos: máximo {max(len(s) for s in d2)}")

    # ---- PCI
    n2 = asignar_n2(tx, nbr)
    pci = asignar_pci(capa, nbr, d2, n2, xs, ys)
    v = verificar_pci(capa, pci, nbr, tx.dentro_diseno.values)
    print(f"\n1) PCI (rango {3 * N1_MAX[capa]}): {len(set(pci))} valores distintos usados")
    print(f"   Aristas de vecindad: {v['aristas']}")
    print(f"   Colisiones: {v['colisiones']} | confusiones: {v['confusiones']}")
    print(f"   Vecinos con el mismo mod 3: {v['mod3']} ({v['mod3_peso']:.1f} % del contacto entre sitios; {v['mod3_fuertes']} con frontera de 10 o más pares de píxeles) | mod 30: {v['mod30']}"
          + (f" | mod 4 (NR): {v['mod4']}" if capa == "NR" else ""))
    print(f"   Solo entre sectores de la zona de diseño: {v['dis_aristas']} vecindades; mod 3 igual en {v['dis_mod3']} "
          f"({100 * v['dis_mod3'] / max(v['dis_aristas'], 1):.1f} %), de ellas con frontera fuerte (10 o más pares): {v['dis_mod3_fuertes']} de {v['dis_fuertes']}"
          + (f"; mod 4 igual en {v['dis_mod4']}" if capa == "NR" else ""))

    # ---- radio efectivo de cada celda (percentil 99 de la distancia a la que sirve píxeles de la zona de diseño)
    fi, ci = np.nonzero((zonas > 0) & (serv >= 0))
    sv = serv[fi, ci]
    x = t.c + (ci + 0.5) * PX
    y = t.f - (fi + 0.5) * PX
    df = pd.DataFrame({"s": sv, "d": np.hypot(x - xs[sv], y - ys[sv])})
    g = df.groupby("s")["d"]
    p99, cuenta = g.quantile(0.99), g.size()
    d_eff = np.array([float(p99[i]) if i in p99.index and cuenta[i] >= 20 else radios[int(tx.zona[i]) if int(tx.zona[i]) in (1, 2, 3) else 3]
                      for i in range(n)])
    dis = tx.dentro_diseno.values
    print(f"\n   Radio efectivo de las celdas de la zona de diseño (p99 de la distancia servida): mediana {np.median(d_eff[dis]):.0f} m, "
          f"p95 {np.percentile(d_eff[dis], 95):.0f} m, máximo {d_eff[dis].max():.0f} m")

    # ---- PRACH
    print("\n2) PRACH (secuencias Zadoff-Chu)")
    elegido = None
    for fmt in FORMATOS[capa]:
        r = plan_prach(tx, nbr, d2, d_eff, xs, ys, fmt)
        if not r["ok"]:
            print(f"   Formato {r['formato']}: no sirve ({r.get('motivo', str(r.get('conflictos')) + ' vecinos con la misma raíz')})")
            continue
        elegido = r
        break
    if elegido is None:
        raise SystemExit("Ningún formato de PRACH permite un plan sin conflictos con vecinos.")
    r = elegido
    print(f"   Formato elegido: secuencia {r['formato']}")
    print(f"   N_CS necesario {r['ncs_req']} muestras -> N_CS = {r['ncs']} (zeroCorrelationZoneConfig {r['zczc']}); "
          f"alcance que cubre: {r['rango_m']:.0f} m (radio efectivo máximo {d_eff[dis].max():.0f} m)")
    print(f"   Preámbulos por raíz: {r['por_raiz']} -> raíces por celda: {r['raices']} | bloques de raíces disponibles: {r['bloques']} de {r['n_raices']} raíces lógicas")
    print(f"   Vecinos con raíces en común: {r['conflictos']} | pares a dos saltos con el mismo bloque: {r['en_d2']} | distancia mínima de reúso: {r['reuso_min_m']:.0f} m")

    # ---- Timing Advance
    if capa == "LTE":
        paso_ta = C_LUZ * (16 / (15000 * 2048)) / 2
    else:
        tc = 1 / (480e3 * 4096)
        paso_ta = C_LUZ * (16 * 64 * tc / 2) / 2          # SCS de 30 kHz (mu = 1)
    ta_max = np.ceil(d_eff / paso_ta).astype(int)
    print(f"\n3) Timing Advance: un paso equivale a {paso_ta:.1f} m; pasos máximos en la zona de diseño: mediana {int(np.median(ta_max[dis]))}, máximo {int(ta_max[dis].max())}")

    # ---- Tracking Areas
    sitios = tx.drop_duplicates("id_sitio")[["id_sitio", "x_utm", "y_utm"]].reset_index(drop=True)
    en_dis = sitios.id_sitio.isin(tx[tx.dentro_diseno].id_sitio)
    k = max(1, round(en_dis.sum() / SITIOS_POR_TA))        # las TA se arman con los sitios de la zona de diseño
    km = KMeans(n_clusters=k, n_init=10, random_state=1).fit(sitios.loc[en_dis, ["x_utm", "y_utm"]])
    orden_ta = np.lexsort((km.cluster_centers_[:, 1], km.cluster_centers_[:, 0]))
    renum = {int(old): i + 1 for i, old in enumerate(orden_ta)}
    sitios["ta"] = [renum[int(c)] for c in km.predict(sitios[["x_utm", "y_utm"]])]   # los del borde van a la TA más cercana
    ta_sitio = dict(zip(sitios.id_sitio, sitios.ta))
    tx["ta"] = tx.id_sitio.map(ta_sitio)
    tx["tac"] = TAC_BASE[capa] + tx["ta"] - 1
    peso = Counter()
    total_w = cruce_w = 0
    for (a, b), w in aristas.items():
        ta_a, ta_b = tx.ta[a], tx.ta[b]
        total_w += w
        if ta_a != ta_b:
            cruce_w += w
            peso[(ta_a, ta_b)] += w
            peso[(ta_b, ta_a)] += w
    filas_ta = []
    for ta in range(1, k + 1):
        vec = sorted(((w, o) for (a, o), w in peso.items() if a == ta), reverse=True)[:2]
        tal = [ta] + [o for _, o in vec]
        sub = tx[tx.ta == ta]
        filas_ta.append({"TA": ta, "TAC": TAC_BASE[capa] + ta - 1, "sitios": sub.id_sitio.nunique(), "sectores": len(sub),
                         "sitios_en_diseno": sub[sub.dentro_diseno].id_sitio.nunique(),
                         "TAL_TAC": " ".join(str(TAC_BASE[capa] + o - 1) for o in tal)})
    tabla_ta = pd.DataFrame(filas_ta)
    print(f"\n4) Tracking Areas: {k} (objetivo de {SITIOS_POR_TA} sitios de la zona de diseño por TA); sitios de diseño por TA: "
          f"mín {tabla_ta.sitios_en_diseno.min()}, máx {tabla_ta.sitios_en_diseno.max()}")
    print(f"   Vecindades que cruzan el borde de una TA: {100 * cruce_w / max(total_w, 1):.1f} % del contacto entre sectores")
    print(tabla_ta.to_string(index=False))

    # ---- salidas
    tx["pci"], tx["n1"], tx["n2"] = pci, (pci - n2) // 3, n2
    tx["pci_mod3"], tx["pci_mod30"] = pci % 3, pci % 30
    if capa == "NR":
        tx["pci_mod4"] = pci % 4
    tx["prach_raiz_inicial"] = r["blq"] * r["raices"]
    tx["prach_raices"] = r["raices"]
    tx["prach_ncs"], tx["prach_zczc"] = r["ncs"], r["zczc"]
    tx["radio_efectivo_m"] = d_eff.round(0)
    tx["ta_max_pasos"] = ta_max
    cols = ["id_tx", "id_sitio", "sector", "zona", "dentro_diseno", "x_utm", "y_utm", "lon", "lat", "azimut_deg", "tilt_total_deg",
            "pci", "n1", "n2", "pci_mod3", "pci_mod30"] + (["pci_mod4"] if capa == "NR" else []) + \
           ["prach_raiz_inicial", "prach_raices", "prach_ncs", "prach_zczc", "radio_efectivo_m", "ta_max_pasos", "ta", "tac"]
    tx[cols].to_csv(DATOS / f"plan_radio_{capa}.csv", index=False)
    tabla_ta.to_csv(DATOS / f"tracking_areas_{capa}.csv", index=False)
    resumen = pd.DataFrame([{"capa": capa, "sectores": n, "sitios": tx.id_sitio.nunique(), "pci_distintos": len(set(pci)),
                             "colisiones": v["colisiones"], "confusiones": v["confusiones"], "mod3": v["mod3"], "mod30": v["mod30"],
                             "mod4": v["mod4"], "prach_formato": r["formato"], "prach_ncs": r["ncs"], "prach_raices_por_celda": r["raices"],
                             "prach_bloques": r["bloques"], "prach_conflictos_vecinos": r["conflictos"], "tracking_areas": k,
                             "paso_ta_m": round(paso_ta, 1)}])
    resumen.to_csv(DATOS / f"plan_radio_resumen_{capa}.csv", index=False)

    fig, ax = plt.subplots(1, 2, figsize=(16, 7))
    sc = ax[0].scatter(sitios.x_utm, sitios.y_utm, c=sitios.ta, cmap="tab20", s=22)
    for ta in range(1, k + 1):
        m = sitios.ta == ta
        ax[0].annotate(f"TA{ta}", (sitios.x_utm[m].mean(), sitios.y_utm[m].mean()), fontsize=9, weight="bold")
    ax[0].set_title(f"Tracking Areas {capa} ({k})")
    ax[0].set_aspect("equal")
    az = np.radians(tx.azimut_deg.values)
    ax[1].scatter(xs + 70 * np.sin(az), ys + 70 * np.cos(az), c=n2, cmap="brg", s=9)
    ax[1].set_title(f"PCI mod 3 por sector {capa} (cada punto es un sector)")
    ax[1].set_aspect("equal")
    fig.savefig(DATOS / f"mapa_plan_radio_{capa}.png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    print(f"\nGuardado en la carpeta datos: plan_radio_{capa}.csv, tracking_areas_{capa}.csv, plan_radio_resumen_{capa}.csv y mapa_plan_radio_{capa}.png")


if __name__ == "__main__":
    main()
