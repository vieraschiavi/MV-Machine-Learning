"""El modelo de árboles: aprende de todas las series juntas y se explica con SHAP.

Una fila por serie × corte × meses hacia adelante. Aprende la venta del mes
objetivo **como proporción del nivel de los últimos doce meses**, por dos
motivos: un árbol no sabe seguir una tendencia fuera de lo que vio, y así una
serie grande y una chica enseñan lo mismo.

Sin fuga por construcción: toda variable de un corte se calcula sobre los datos
recortados en ese corte, y para entrenar sólo entran filas cuyo mes objetivo ya
había pasado.

La búsqueda se mide en **configuraciones y no en segundos**: con un tope de
reloj, la misma tabla daba un modelo distinto según lo ocupada que estuviera la
máquina. Por la misma razón cada ajuste usa un solo hilo; el paralelismo está en
probar varias configuraciones a la vez.

SHAP sale del propio motor (LightGBM y XGBoost calculan las contribuciones
exactas de sus árboles), así que no depende de la librería ``shap``.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from .metodos import M, NoAplicable, acotar, habiles

ARBOLES = "Árboles de decisión (gradient boosting)"
SEMILLA = 42
HISTORIA_MIN = 13               # para tener el mismo mes del año anterior
FILAS_MIN = 60
FILAS_MAX = 12_000
BLOQUE = 24                     # más lejos, se proyecta de a bloques sobre lo ya proyectado
CONFIGURACIONES = {"rapida": 6, "normal": 14, "profunda": 40}
FINALISTAS = 4

VARIABLES = {
    "ref": ("Mismo mes del año anterior", "El mismo mes del último año conocido, contra el nivel de 12 meses"),
    "ref3": ("Mismo trimestre del año anterior", "Ese mes con sus dos vecinos, contra el nivel de 12 meses"),
    "mes": ("Mes del año", "De enero a diciembre: la estacionalidad"),
    "h": ("Meses hacia adelante", "A cuántos meses del último dato está lo que se proyecta"),
    "r1": ("Último mes", "El último mes contra el nivel de 12 meses"),
    "r3": ("Últimos 3 meses", "El promedio de los últimos 3 meses contra el nivel de 12"),
    "r6": ("Últimos 6 meses", "El promedio de los últimos 6 meses contra el nivel de 12"),
    "pend": ("Tendencia de 6 meses", "Los últimos 6 meses contra los 6 anteriores"),
    "crec3": ("Crecimiento de 3 meses", "Los últimos 3 meses contra los mismos del año anterior"),
    "crec12": ("Crecimiento de 12 meses", "Los últimos 12 meses contra los 12 anteriores"),
    "vol": ("Volatilidad", "Cuánto se movió la serie en los últimos 12 meses"),
    "habiles": ("Días hábiles del mes", "Días de lunes a viernes del mes que se proyecta"),
}
BASE = ("ref", "ref3", "mes", "h", "r1", "r3", "r6", "pend", "crec3", "crec12", "vol", "habiles")

ESPACIO: dict[str, tuple[Any, ...]] = {
    "motor": ("lightgbm", "xgboost"),
    "arboles": (80, 160, 320),
    "tasa_de_aprendizaje": (0.02, 0.04, 0.08, 0.15),
    "hojas": (4, 8, 15, 31),
    "minimo_por_hoja": (5, 10, 20, 40),
    "variables_por_arbol": (0.6, 0.8, 1.0),
    "regularizacion": (0.0, 1.0, 5.0, 20.0),
    "criterio": ("cuadrático", "absoluto"),
}
PUNTO_DE_PARTIDA = {"motor": "lightgbm", "arboles": 160, "tasa_de_aprendizaje": 0.04, "hojas": 8,
                    "minimo_por_hoja": 10, "variables_por_arbol": 0.8, "regularizacion": 1.0, "criterio": "cuadrático"}


def configuraciones(n: int, semilla: int = SEMILLA) -> list[dict[str, Any]]:
    """La de partida y `n − 1` sorteadas. Con la misma semilla, siempre las mismas."""
    rng = np.random.default_rng(semilla)
    out, vistas = [dict(PUNTO_DE_PARTIDA)], {tuple(PUNTO_DE_PARTIDA.values())}
    while len(out) < n:
        c = {k: v[int(rng.integers(len(v)))] for k, v in ESPACIO.items()}
        if tuple(c.values()) not in vistas:
            vistas.add(tuple(c.values()))
            out.append(c)
    return out


# ──────────────────────────────────────────────────────────── variables ──────
@dataclass
class Filas:
    x: np.ndarray
    objetivo: np.ndarray                          # mes objetivo ÷ escala (vacío si todavía no pasó)
    escala: np.ndarray
    serie: np.ndarray
    corte: np.ndarray                             # cantidad de meses conocidos
    h: np.ndarray

    def __len__(self) -> int:
        return len(self.escala)

    def parte(self, cuales: np.ndarray) -> Filas:
        return Filas(*(getattr(self, k)[cuales] for k in ("x", "objetivo", "escala", "serie", "corte", "h")))


def _cociente(a: float, b: float) -> float:
    return float(np.clip(a / b - 1.0, -0.95, 5.0)) if b > 0 and np.isfinite(a) else np.nan


def rasgos(y: np.ndarray, explicativas: Sequence[np.ndarray]) -> tuple[np.ndarray, float]:
    """Lo que se sabía de la serie al cierre del último mes de `y` (y nada más), y su escala."""
    n, u12 = len(y), y[-M:]
    escala = float(np.mean(np.abs(u12)))
    if not escala > 0:
        return np.zeros(0), 0.0
    r = [y[-1] / escala, np.mean(y[-3:]) / escala, np.mean(y[-6:]) / escala,
         _cociente(np.sum(y[-6:]), np.sum(y[-12:-6])),
         _cociente(np.sum(y[-3:]), np.sum(y[-15:-12])) if n >= 15 else np.nan,
         _cociente(np.sum(u12), np.sum(y[-24:-12])) if n >= 24 else np.nan,
         float(np.std(u12)) / escala]
    for x in explicativas:
        v = x[:n]
        medio, cerca = np.nanmean(np.abs(v[-M:])) if np.isfinite(v[-M:]).any() else 0.0, v[-3:]
        r.append(float(np.nanmean(cerca) / medio) if medio > 0 and np.isfinite(cerca).any() else np.nan)
        antes = v[-M - 3: -M]
        r.append(_cociente(float(np.nanmean(cerca)), float(np.nanmean(antes)))
                 if n >= M + 3 and np.isfinite(cerca).any() and np.isfinite(antes).any() else np.nan)
    return np.array(r, dtype=float), escala


def nombres(explicativas: Sequence[str]) -> list[tuple[str, str]]:
    """`(nombre, qué es)` de cada columna, en el orden de la matriz."""
    out = [VARIABLES[k] for k in BASE]
    for x in explicativas:
        out += [(f"{x} (nivel reciente)", f"«{x}» en los últimos 3 meses contra su promedio de 12"),
                (f"{x} (crecimiento)", f"«{x}» en los últimos 3 meses contra los mismos del año anterior")]
    return out


def _fila(r: np.ndarray, y: np.ndarray, escala: float, h: int, mes: int, dias: float) -> list[float]:
    n = len(y)
    k = n - M + (h - 1) % M                       # el mismo mes del último año conocido
    vecinos = y[max(0, k - 1): min(n, k + 2)]
    return [y[k] / escala, float(np.mean(vecinos)) / escala, float(mes), float(h), *r[:7], dias, *r[7:]]


def filas(series: dict[str, np.ndarray], explicativas: Sequence[np.ndarray], meses: pd.DatetimeIndex,
          cortes: Sequence[int], h_max: int) -> Filas:
    """Las filas de esos cortes. `corte` cuenta meses conocidos: el primero que se proyecta es `corte` + 1."""
    largo = max(max(cortes, default=0) + h_max, len(meses))
    todos = pd.date_range(meses[0], periods=largo, freq="MS")
    dias, mes = habiles(todos), todos.month.to_numpy()
    x, obj, esc, ser, cor, hs = [], [], [], [], [], []
    for i, y in enumerate(series.values()):
        for c in cortes:
            if c < HISTORIA_MIN:
                continue
            r, escala = rasgos(y[:c], explicativas)
            if escala <= 0:
                continue
            for h in range(1, h_max + 1):
                m = c + h - 1
                x.append(_fila(r, y[:c], escala, h, mes[m], dias[m]))
                obj.append(y[m] / escala if m < len(y) else np.nan)
                esc.append(escala)
                ser.append(i)
                cor.append(c)
                hs.append(h)
    if not x:
        return Filas(np.zeros((0, len(BASE) + 2 * len(explicativas))), *(np.zeros(0) for _ in range(5)))
    return Filas(np.array(x), np.array(obj), np.array(esc), np.array(ser), np.array(cor), np.array(hs))


# ───────────────────────────────────────────────────────────── el modelo ─────
@dataclass
class Ajustado:
    modelo: Any
    motor: str
    h_max: int                                    # hasta dónde aprendió a mirar
    nivel: float = 1.0                            # corrección medida en cortes anteriores
    config: dict[str, Any] = field(default_factory=dict)

    def predecir(self, x: np.ndarray) -> np.ndarray:
        if self.motor == "xgboost":
            import xgboost as xgb
            return self.modelo.predict(xgb.DMatrix(x))
        return self.modelo.predict(x, num_threads=1)

    def contribuciones(self, x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """SHAP exacto de cada fila: `(contribuciones, base)`. Base + suma de contribuciones = predicción."""
        if self.motor == "xgboost":
            import xgboost as xgb
            c = self.modelo.predict(xgb.DMatrix(x), pred_contribs=True)
        else:
            c = self.modelo.predict(x, pred_contrib=True, num_threads=1)
        c = np.asarray(c, dtype=float)
        return c[:, :-1], c[:, -1]


def ajustar(f: Filas, config: dict[str, Any], semilla: int = SEMILLA) -> Ajustado:
    """Entrena con esas filas. Cada serie pesa por su tamaño, con un piso para que las chicas enseñen algo."""
    if len(f) < FILAS_MIN:
        raise NoAplicable(f"hay {len(f)} ejemplos para aprender y hacen falta {FILAS_MIN}")
    if len(f) > FILAS_MAX:
        f = f.parte(np.sort(np.random.default_rng(semilla).choice(len(f), FILAS_MAX, replace=False)))
    peso = np.clip(f.escala / f.escala.max(), 0.05, 1.0)
    y = np.clip(f.objetivo, -10.0, 10.0)
    absoluto = config["criterio"] == "absoluto"
    if config["motor"] == "xgboost":
        import xgboost as xgb
        d = xgb.DMatrix(f.x, label=y, weight=peso)
        m = xgb.train({"objective": "reg:absoluteerror" if absoluto else "reg:squarederror",
                       "eta": config["tasa_de_aprendizaje"], "max_leaves": config["hojas"], "max_depth": 6,
                       "grow_policy": "lossguide", "tree_method": "hist", "min_child_weight": config["minimo_por_hoja"] / 4,
                       "colsample_bytree": config["variables_por_arbol"], "lambda": config["regularizacion"],
                       "seed": semilla, "nthread": 1, "verbosity": 0}, d, num_boost_round=config["arboles"])
    else:
        import lightgbm as lgb
        m = lgb.train({"objective": "l1" if absoluto else "l2", "learning_rate": config["tasa_de_aprendizaje"],
                       "num_leaves": config["hojas"], "min_data_in_leaf": config["minimo_por_hoja"],
                       "feature_fraction": config["variables_por_arbol"], "lambda_l2": config["regularizacion"],
                       "seed": semilla, "num_threads": 1, "deterministic": True, "force_col_wise": True, "verbose": -1},
                      lgb.Dataset(f.x, label=y, weight=peso), num_boost_round=config["arboles"])
    return Ajustado(m, config["motor"], int(f.h.max()), config=config)


def proyectar(m: Ajustado, y: np.ndarray, explicativas: Sequence[np.ndarray], meses: pd.DatetimeIndex,
              h: int) -> np.ndarray:
    """Los `h` meses que siguen a `y`. Más allá de lo que aprendió a mirar, sigue sobre lo que ya proyectó."""
    historia, hecho = np.asarray(y, dtype=float), 0
    while hecho < h:
        tramo = min(m.h_max, h - hecho)
        # Las explicativas del futuro no se conocen: en el segundo bloque van vacías, y el modelo lo sabe manejar.
        f = filas({"s": historia}, [np.r_[x[: len(y)], np.full(hecho, np.nan)] for x in explicativas], meses,
                  [len(historia)], tramo)
        if not len(f):
            raise NoAplicable("la serie está en cero en los últimos doce meses")
        historia = np.r_[historia, m.predecir(f.x) * f.escala * m.nivel]
        hecho += tramo
    return acotar(historia[len(y):], y)
