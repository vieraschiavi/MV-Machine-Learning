"""Por qué proyecta lo que proyecta: SHAP, correlaciones y las partes de la serie.

Dos cuidados que cambian lo que se lee:

* **SHAP explica el modelo de árboles, no el ensamble entero.** Por eso el
  resultado trae cuánto pesa ese modelo en lo proyectado: con 20 % de peso, la
  cascada cuenta un quinto de la historia.
* **Las correlaciones se miden sobre la variación contra el año anterior.** En
  niveles, dos series que crecen correlacionan 0,9 aunque no tengan nada que ver
  (las ventas y el índice de precios de cualquier país). Y como se prueban trece
  rezagos por variable, la vara para llamar «significativa» a una es más alta.
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

import numpy as np
import pandas as pd

from . import arboles as A
from .datos import Panel
from .metodos import M, _estacional, habiles
from .validacion import Bosque, redondo

REZAGOS = 12
MIN_PARES = 24
Z_REZAGOS = 2.89                # 95 % corregido por probar 13 rezagos
PUNTOS = 60
VISIBLES = 8


def periodo(m: pd.Timestamp) -> str:
    return f"{m:%Y-%m}-01"


def _spearman(a: np.ndarray, b: np.ndarray) -> float:
    ok = np.isfinite(a) & np.isfinite(b)
    if ok.sum() < 4 or np.ptp(a[ok]) == 0 or np.ptp(b[ok]) == 0:
        return math.nan
    return float(pd.Series(a[ok]).corr(pd.Series(b[ok]), method="spearman"))


# ───────────────────────────────────────────────────────────────── SHAP ──────
def shap(b: Bosque, panel: Panel, config: dict[str, Any], nivel: float, peso_pct: float, h: int) -> dict[str, Any] | None:
    """Importancia, dirección, enjambre y cascada del modelo de árboles entrenado con toda la historia."""
    n = panel.n
    m = b.ajuste(n, config)
    nombres = A.nombres(list(panel.explicativas))
    todas = b.ejemplos(n)
    propias = todas.parte(todas.serie == 0)                      # la serie total: es la que se explica
    f = A.filas({"s": panel.y}, b.x, panel.meses, [n], min(h, m.h_max))
    if not len(f) or not len(propias):
        return None                                              # doce meses en cero: no hay nada que explicar
    muestra = propias.parte(np.sort(np.random.default_rng(b.semilla).choice(
        len(propias), min(len(propias), 1500), replace=False)))
    c, _ = m.contribuciones(muestra.x)
    peso = np.abs(c).mean(axis=0)
    pct = 100 * peso / peso.sum() if peso.sum() > 0 else peso
    orden = [int(i) for i in np.argsort(-pct, kind="stable") if pct[i] >= 0.5]
    variables = []
    for i in orden:
        r = _spearman(muestra.x[:, i], c[:, i])
        variables.append({"variable": nombres[i][0], "que_es": nombres[i][1], "importancia_pct": redondo(pct[i], 1),
                          "direccion": "sube" if r > 0.3 else "baja" if r < -0.3 else "mixta",
                          "correlacion": redondo(_spearman(muestra.x[:, i], muestra.objetivo), 3)})
    top = orden[:VISIBLES]
    puntos = []
    for i in top:
        rango = pd.Series(muestra.x[:, i]).rank(pct=True).to_numpy()
        for j in np.linspace(0, len(muestra) - 1, min(PUNTOS, len(muestra))).astype(int):
            puntos.append({"variable": nombres[i][0], "impacto": redondo(100 * c[j, i], 2), "valor": redondo(rango[j], 3)})
    cf, base = m.contribuciones(f.x)
    futuros = pd.date_range(panel.meses[-1] + pd.offsets.MonthBegin(1), periods=len(f), freq="MS")
    por_mes = []
    for j in range(len(f)):
        k = f.escala[j] * nivel
        partes = [{"variable": nombres[i][0], "valor": redondo(cf[j, i] * k, panel.decimales)} for i in top]
        resto = float(cf[j].sum() - cf[j, top].sum()) * k
        if abs(resto) > 1e-9:
            partes.append({"variable": "Otras variables", "valor": redondo(resto, panel.decimales)})
        por_mes.append({"periodo": periodo(futuros[j]), "base": redondo(base[j] * k, panel.decimales),
                        "resultado": redondo((base[j] + cf[j].sum()) * k, panel.decimales), "contribuciones": partes})
    return {"metodo": f"SHAP exacto (TreeSHAP de {'LightGBM' if m.motor == 'lightgbm' else 'XGBoost'})",
            "sobre": A.ARBOLES, "peso_en_el_modelo_pct": redondo(peso_pct, 1), "variables": variables,
            "puntos": puntos, "por_mes": por_mes}


# ───────────────────────────────────────────────────────── correlaciones ─────
def _interanual(v: np.ndarray) -> np.ndarray:
    out = np.full(len(v), np.nan)
    if len(v) > M:
        antes, ahora = v[:-M], v[M:]
        positivos = np.nanmin(v) > 0 if np.isfinite(v).any() else False
        out[M:] = np.log(ahora / antes) if positivos else ahora - antes
    return out


def _autocorrelacion(v: np.ndarray, k: int) -> float:
    d = v - np.mean(v)
    den = float(np.sum(d ** 2))
    return float(np.sum(d[k:] * d[:-k]) / den) if den > 0 and 0 < k < len(d) else 0.0


def _efectivos(a: np.ndarray, b: np.ndarray) -> float:
    """Cuántas observaciones independientes hay: dos series que se mueven lento tienen menos de las que parece."""
    r = _autocorrelacion(a, 1) * _autocorrelacion(b, 1)
    return max(4.0, len(a) * (1 - r) / (1 + r)) if -1 < r < 1 else 4.0


def correlaciones(panel: Panel, objetivo: str) -> tuple[dict[str, Any], bool]:
    """El mapa, la relación de cada variable con el objetivo por rezago y la autocorrelación.
    Devuelve también si se midió sobre variaciones interanuales (`False`: sobre niveles, por falta de historia)."""
    interanual = panel.n >= MIN_PARES + M
    pasar = _interanual if interanual else (lambda v: np.asarray(v, dtype=float))
    y = panel.y
    base = pasar(y)
    columnas: dict[str, np.ndarray] = {objetivo: base}
    for nombre, x in panel.explicativas.items():
        columnas[nombre] = pasar(x)
    columnas["Días hábiles"] = pasar(habiles(panel.meses))
    for k, texto in ((1, "hace 1 mes"), (3, "hace 3 meses"), (12, "hace 12 meses")):
        if panel.n > k + 8 and np.isfinite(base[: len(base) - k]).sum() > 8:
            columnas[f"{objetivo} ({texto})"] = np.r_[np.full(k, np.nan), base[:-k]]
    nombres = list(columnas)
    matriz = [[1.0 if a == b else redondo(_spearman(columnas[a], columnas[b]), 3) for b in nombres] for a in nombres]
    con = []
    for nombre in panel.explicativas:
        mejor = _mejor_rezago(columnas[nombre], base)
        if mejor:
            con.append({"variable": nombre, **mejor})
    con.sort(key=lambda d: -abs(d["correlacion"]))
    sin_tendencia = y - np.polyval(np.polyfit(np.arange(panel.n), y, 1), np.arange(panel.n))
    auto = [{"rezago": k, "valor": redondo(_autocorrelacion(sin_tendencia, k), 3)} for k in range(1, min(24, panel.n // 2) + 1)]
    return {"variables": nombres, "matriz": matriz, "con_objetivo": con, "autocorrelacion": auto,
            "banda_ruido": redondo(1.96 / math.sqrt(panel.n), 3)}, interanual


def _mejor_rezago(x: np.ndarray, y: np.ndarray) -> dict[str, Any] | None:
    mejor = None
    for k in range(REZAGOS + 1):
        a, b = x[: len(x) - k], y[k:]
        ok = np.isfinite(a) & np.isfinite(b)
        r = _spearman(a, b) if ok.sum() >= M else math.nan
        if np.isfinite(r) and (mejor is None or abs(r) > abs(mejor["correlacion"])):
            mejor = {"rezago": k, "correlacion": redondo(r, 3), "n": int(ok.sum()),
                     "significativa": bool(abs(r) > Z_REZAGOS / math.sqrt(_efectivos(a[ok], b[ok])))}
    return mejor


# ─────────────────────────────────────────────────────────── las partes ──────
def descomponer(panel: Panel, mostrar: int) -> dict[str, Any] | None:
    """Tendencia, estacionalidad y resto (STL robusto), y cuánto manda cada una. Hacen falta dos años."""
    if panel.n < 2 * M + 1:
        return None
    from statsmodels.tsa.seasonal import STL
    y = panel.y
    if np.ptp(y) == 0:
        return None
    r = STL(y, period=M, robust=True).fit()
    t, s, e = (np.asarray(v, dtype=float) for v in (r.trend, r.seasonal, r.resid))

    def fuerza(parte: np.ndarray) -> float:
        total = float(np.var(parte + e))
        return max(0.0, 100 * (1 - float(np.var(e)) / total)) if total > 0 else 0.0

    indice, mult = _estacional(y)
    if not mult:
        nivel = float(np.mean(np.abs(y))) or 1.0
        indice = 1 + indice / nivel
    # `_estacional` cuenta desde el final de la serie; el contrato, de enero a diciembre.
    por_mes = {panel.meses[panel.n - M + j].month: indice[j] for j in range(M)}
    v = slice(-mostrar, None)
    return {"periodos": [periodo(m) for m in panel.meses[v]], "tendencia": [redondo(x, panel.decimales) for x in t[v]],
            "estacionalidad": [redondo(x, panel.decimales) for x in s[v]], "residuo": [redondo(x, panel.decimales) for x in e[v]],
            "indice_estacional": [redondo(por_mes[k], 3) for k in range(1, M + 1)],
            "fuerza_tendencia_pct": redondo(fuerza(t), 1), "fuerza_estacional_pct": redondo(fuerza(s), 1)}


def piso_de_ruido(d: dict[str, Any] | None, y: Sequence[float]) -> float | None:
    """Lo que se mueve la serie sin tendencia ni estación: ningún modelo que mire sólo la serie baja mucho de ahí."""
    if d is None:
        return None
    medio = float(np.mean(np.abs(y[-len(d["residuo"]):])))
    return redondo(100 * np.mean(np.abs(d["residuo"])) / medio, 1) if medio > 0 else None


def quiebre(panel: Panel) -> str | None:
    """Un cambio de régimen reciente: la historia larga describe otra cosa."""
    y, n = panel.y, panel.n
    if n < 3 * M or np.min(y) < 0:
        return None
    a, b, c = (float(np.sum(y[n - M * (i + 1): n - M * i])) for i in (2, 1, 0))
    if min(a, b) <= 0:
        return None
    if not 2 / 3 <= c / b <= 1.5:
        return (f"Los últimos 12 meses valen {c / b:.1f} veces los 12 anteriores: hubo un salto de nivel y la historia "
                "previa describe otra situación.").replace(".", ",", 1)
    inter = _interanual(y)[M:]
    mitad = len(inter) // 2
    if mitad >= M and np.std(inter[:mitad]) > 0 and np.std(inter[mitad:]) / np.std(inter[:mitad]) > 2:
        return "La serie se mueve más del doble que antes: el error del pasado puede quedarse corto."
    return None
