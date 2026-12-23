"""Los métodos de serie y los hiperparámetros que se prueban de cada uno.

Cada método recibe la historia hasta un corte y devuelve los meses siguientes.
Nada posterior al corte existe adentro de la función: es lo que se le pasa.

El catálogo es corto a propósito y cada método está por algo distinto que sabe
hacer: repetir (la vara), seguir un ritmo, sostener un nivel, suavizar, ajustar
una recta con estacionalidad, y promediar tendencia con nivel (theta). Los que
siguen una tendencia la **amortiguan** entre sus opciones: a cinco años, una
recta sin freno es la forma más común de proyectar un disparate.
"""
from __future__ import annotations

import itertools
import warnings
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

M = 12
INGENUO = "Repetir el año anterior"
RITMO = "Año anterior × ritmo"
NIVEL = "Nivel reciente con estacionalidad"
SUAVIZADO = "Suavizado exponencial (ETS)"
REGRESION = "Regresión estacional"
THETA = "Theta"
SARIMA = "SARIMA"
#: Entre cuánto y cuánto puede crecer por año «año anterior × ritmo».
RITMO_MIN, RITMO_MAX = -0.5, 1.0
#: Ningún mes proyectado pasa de estas veces el máximo de la historia (por año hacia adelante).
TOPE_ANUAL = 2.0


class NoAplicable(RuntimeError):
    """El método no corre con esta historia, y por qué. No es lo mismo que perder."""


@dataclass(frozen=True)
class Metodo:
    nombre: str
    familia: str
    f: Callable[..., np.ndarray]
    grilla: dict[str, tuple[Any, ...]]
    minimo: int                                 # meses de historia que necesita
    que_hace: str
    profundo: bool = False                      # sólo en la búsqueda normal y la profunda

    def configuraciones(self) -> list[dict[str, Any]]:
        """Todas las combinaciones, la más simple primero (ante un empate gana la simple)."""
        claves = list(self.grilla)
        return [dict(zip(claves, v, strict=True)) for v in itertools.product(*self.grilla.values())] or [{}]


# ───────────────────────────────────────────────────────────── ayudas ────────
def habiles(meses: pd.DatetimeIndex) -> np.ndarray:
    """Días de lunes a viernes de cada mes. Se saben de antemano: usarlos no es ver el futuro."""
    a = meses.values.astype("datetime64[D]")
    b = (meses + pd.offsets.MonthBegin(1)).values.astype("datetime64[D]")
    return np.busday_count(a, b).astype(float)


def _mes_objetivo(n: int, h: int) -> np.ndarray:
    """Para cada mes hacia adelante, la posición del mismo mes en el último año conocido."""
    return n - M + (np.arange(h) % M)


def _estacional(y: np.ndarray, anios: int = 5, mult: bool | None = None) -> tuple[np.ndarray, bool]:
    """Índice por posición en el ciclo (la última posición es el último mes) y si es multiplicativo.

    Sale del cociente contra la media móvil centrada de doce meses. Promediar cada mes contra el promedio de
    su año calendario es más corto y está mal: en una serie que crece, diciembre parece estacional sólo
    porque está al final.
    """
    n = len(y)
    mult = bool(np.all(y > 0)) if mult is None else mult
    peso = np.r_[0.5, np.ones(M - 1), 0.5] / M
    centrada = np.convolve(y, peso, mode="valid")                       # de la posición 6 a la n − 7
    pos = np.arange(M // 2, n - M // 2)
    pos, centrada = pos[pos >= n - M * anios - M // 2], centrada[-min(len(centrada), M * anios):]
    relacion = y[pos] / np.where(centrada != 0, centrada, 1e-9) if mult else y[pos] - centrada
    lugar = (pos - n) % M
    neutro = 1.0 if mult else 0.0
    grupos = [relacion[lugar == j] for j in range(M)]
    indice = np.array([np.mean(g) if len(g) else neutro for g in grupos])
    indice = indice / np.mean(indice) if mult else indice - np.mean(indice)
    return _encoger(indice, grupos, neutro), mult


def _encoger(indice: np.ndarray, grupos: list[np.ndarray], neutro: float) -> np.ndarray:
    """Acerca el índice a «sin estacionalidad» según cuánto de él puede ser ruido (James-Stein).

    Con tres eneros, un índice de 1,05 puede no ser nada. Si los eneros se parecen entre sí, el índice queda
    como está; si cada uno dijo otra cosa, se apaga. Reemplaza a la prueba de «es o no estacional», que
    obliga a elegir todo o nada con la misma evidencia escasa.
    """
    con = [g for g in grupos if len(g) > 1]
    if not con:
        return indice
    ruido = float(np.mean([np.var(g, ddof=1) / len(g) for g in con]))
    visto = float(np.sum((indice - neutro) ** 2)) / (M - 1)
    if visto <= 0:
        return indice
    peso = (M - 3) / (M - 1) * min(1.0, ruido / visto)
    return peso * neutro + (1 - peso) * indice


def acotar(pred: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Un piso y un techo de cordura: una serie que nunca fue negativa no proyecta negativos, y ningún
    ajuste numérico que se dispara sale como proyección."""
    if not np.all(np.isfinite(pred)):
        raise NoAplicable("devolvió valores no finitos")
    anio = 1 + np.arange(len(pred)) // M
    techo = np.max(np.abs(y)) * np.minimum(TOPE_ANUAL ** anio, 32.0)
    if np.max(np.abs(y)) == 0:
        return np.zeros_like(pred)
    return np.clip(pred, 0.0 if np.min(y) >= 0 else -techo, techo)


# ──────────────────────────────────────────────────────────── los métodos ────
def _ingenuo(y: np.ndarray, h: int, meses: pd.DatetimeIndex) -> np.ndarray:
    return y[_mes_objetivo(len(y), h)]


def _ritmo(y: np.ndarray, h: int, meses: pd.DatetimeIndex, *, ventana: int, conserva: float) -> np.ndarray:
    """El mismo mes del último año por el crecimiento reciente, que se apaga año a año si `conserva` < 1."""
    if len(y) < M + ventana:
        raise NoAplicable(f"necesita {M + ventana} meses para medir el ritmo")
    ahora, antes = float(np.sum(y[-ventana:])), float(np.sum(y[-M - ventana: -M]))
    if not (ahora > 0 and antes > 0):
        raise NoAplicable("el ritmo de crecimiento necesita sumas positivas")
    g = float(np.clip(ahora / antes - 1.0, RITMO_MIN, RITMO_MAX))
    anio = np.arange(h) // M
    factor = np.cumprod(1.0 + g * conserva ** np.arange(1, anio.max() + 2))
    return y[_mes_objetivo(len(y), h)] * factor[anio]


def _nivel(y: np.ndarray, h: int, meses: pd.DatetimeIndex, *, ventana: int, anios: int) -> np.ndarray:
    """El promedio reciente, desestacionalizado, con la forma del año. Sin tendencia: para series que no la tienen."""
    indice, mult = _estacional(y, anios)
    pos = np.arange(len(y) - ventana, len(y)) - len(y)
    s = indice[pos % M]
    cola = y[-ventana:]
    nivel = float(np.mean(cola / s)) if mult else float(np.mean(cola - s))
    futuro = indice[np.arange(h) % M]
    return nivel * futuro if mult else nivel + futuro


#: Los suavizados que se evalúan juntos en cada ajuste (nivel, tendencia, estacionalidad).
_ALFAS = (0.05, 0.1, 0.2, 0.3, 0.45, 0.6, 0.8)
_BETAS = (0.0, 0.01, 0.03, 0.1)
_GAMAS = (0.0, 0.03, 0.1, 0.25)
_FRENO = 0.97                                   # cuánto conserva la tendencia amortiguada por mes


def _ets(y: np.ndarray, h: int, meses: pd.DatetimeIndex, *, tendencia: str, estacional: str) -> np.ndarray:
    """Holt-Winters con sus tres suavizados elegidos por el error a un mes dentro de la historia.

    Recorre la serie una sola vez con todas las combinaciones en paralelo. El optimizador de statsmodels
    llega casi al mismo lugar tardando cien veces más, y acá hay cientos de ajustes por proyección.
    """
    mult = estacional == "multiplicativa"
    if mult and np.any(y <= 0):
        raise NoAplicable("la estacionalidad multiplicativa necesita valores positivos")
    combos = np.array(list(itertools.product(_ALFAS, _BETAS if tendencia != "sin" else (0.0,), _GAMAS)))
    al, be, ga = combos.T
    fi = {"sin": 0.0, "lineal": 1.0, "amortiguada": _FRENO}[tendencia]
    k, dos = len(combos), y[: 2 * M]
    crece = float(np.mean(dos[M:]) - np.mean(dos[:M])) / M if tendencia != "sin" else 0.0
    paso = np.full(k, crece)
    nivel = np.full(k, float(np.mean(y[:M])) - crece * (M + 1) / 2)     # el nivel al arrancar, no a mitad de año
    indice, _ = _estacional(y, mult=mult)
    indice = np.roll(indice, len(y) % M)                                # de «contando desde el final» a «desde el principio»
    s = np.tile(indice[:, None], (1, k)).astype(float)
    error = np.zeros(k)
    for i, v in enumerate(y):
        base, j = nivel + fi * paso, i % M
        previsto = base * s[j] if mult else base + s[j]
        if i >= M:
            error += (v - previsto) ** 2
        sin_estacion = v / np.where(np.abs(s[j]) > 1e-9, s[j], 1e-9) if mult else v - s[j]
        nuevo = al * sin_estacion + (1 - al) * base
        paso = be * (nuevo - nivel) + (1 - be) * fi * paso
        piso = np.where(np.abs(nuevo) > 1e-9, nuevo, 1e-9)
        s[j] = ga * (v / piso if mult else v - nuevo) + (1 - ga) * s[j]
        nivel = nuevo
    b = int(np.argmin(np.where(np.isfinite(error), error, np.inf)))
    pasos = np.cumsum(fi ** np.arange(1, h + 1)) if tendencia != "sin" else np.zeros(h)
    futuro = s[(len(y) + np.arange(h)) % M, b]
    base = nivel[b] + pasos * paso[b]
    return base * futuro if mult else base + futuro


def _regresion(y: np.ndarray, h: int, meses: pd.DatetimeIndex, *, escala: str, vida_media: int, alpha: float,
               amortigua: float) -> np.ndarray:
    """Tendencia + mes del año + días hábiles, por mínimos cuadrados con pesos que se apagan hacia atrás.

    En logaritmos, deshacer el logaritmo proyecta la mediana y no la media: se corrige con el factor de
    Duan (el promedio de los residuos ya sin logaritmo), que sale sólo de la historia.
    """
    logs = escala == "log"
    if logs and np.any(y <= 0):
        raise NoAplicable("en logaritmos necesita valores positivos")
    n = len(y)
    z = np.log(y) if logs else y / (np.mean(np.abs(y)) or 1.0)
    t = np.arange(n + h, dtype=float) - (n - 1)
    # Hacia adelante la pendiente se frena: suma geométrica en vez de una recta.
    pasos = np.arange(1, h + 1, dtype=float)
    t[n:] = pasos if amortigua == 1.0 else amortigua * (1 - amortigua ** pasos) / (1 - amortigua)
    todos = meses[:n].append(pd.date_range(meses[n - 1] + pd.offsets.MonthBegin(1), periods=h, freq="MS"))
    x = np.zeros((n + h, 2 + M + 1))
    x[:, 0], x[:, 1] = 1.0, t / M
    x[np.arange(n + h), 2 + todos.month.to_numpy() - 1] = 1.0
    x[:, -1] = (habiles(todos) - 21.0) / 21.0
    w = 0.5 ** ((n - 1 - np.arange(n)) / vida_media)
    a = x[:n]
    castigo = np.diag([0.0, 0.0, *([alpha] * M), alpha])
    beta = np.linalg.solve(a.T @ (a * w[:, None]) + castigo + 1e-9 * np.eye(x.shape[1]), a.T @ (w * z))
    pred = x[n:] @ beta
    if not logs:
        return pred * (np.mean(np.abs(y)) or 1.0)
    duan = float(np.average(np.exp(z - a @ beta), weights=w))
    return np.exp(np.clip(pred, -700, 700)) * duan


_ALFAS_THETA = np.linspace(0.05, 0.95, 19)


def _theta(y: np.ndarray, h: int, meses: pd.DatetimeIndex, *, pendiente: float) -> np.ndarray:
    """La serie sin estacionalidad, mitad suavizada y mitad recta: un nivel que sigue parte de la tendencia.

    Cuánto pesa lo último lo decide el error a un mes dentro de la historia, no los cortes: son decenas de
    datos contra cinco o seis.
    """
    indice, mult = _estacional(y)
    s = indice[(np.arange(len(y)) - len(y)) % M]
    d = y / s if mult else y - s
    nivel, error = np.full(len(_ALFAS_THETA), d[0]), np.zeros(len(_ALFAS_THETA))
    for v in d[1:]:
        error += (v - nivel) ** 2
        nivel = nivel + _ALFAS_THETA * (v - nivel)
    k = int(np.argmin(error))
    recta = float(np.polyfit(np.arange(len(d)), d, 1)[0])
    # La recta arranca corrida por lo que el suavizado va atrasado: así la usa el método original.
    atraso = (1 - (1 - _ALFAS_THETA[k]) ** len(d)) / _ALFAS_THETA[k]
    pred = nivel[k] + pendiente * recta * (np.arange(h) + atraso)
    f = indice[np.arange(h) % M]
    return pred * f if mult else pred + f


def _sarima(y: np.ndarray, h: int, meses: pd.DatetimeIndex, *, orden: str) -> np.ndarray:
    from statsmodels.tsa.statespace.sarimax import SARIMAX
    p, d, q = (int(v) for v in orden)
    logs = bool(np.all(y > 0))
    z = np.log(y) if logs else y
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            r = SARIMAX(z, order=(p, d, q), seasonal_order=(0, 1, 1, M), enforce_stationarity=False,
                        enforce_invertibility=False).fit(disp=False, maxiter=60)
            pred = np.asarray(r.forecast(h), dtype=float)
        except (ValueError, np.linalg.LinAlgError, IndexError) as exc:
            raise NoAplicable(f"no ajustó: {type(exc).__name__}") from exc
    # Con diferencia estacional, los primeros residuos son el arranque del filtro: no cuentan.
    duan = float(np.mean(np.exp(r.resid[M + d:]))) if logs else 1.0
    return np.exp(np.clip(pred, -700, 700)) * duan if logs else pred


CATALOGO: tuple[Metodo, ...] = (
    Metodo(INGENUO, "referencia", _ingenuo, {}, M, "Repite el mismo mes del último año: la vara que hay que pasar"),
    Metodo(RITMO, "referencia", _ritmo, {"ventana": (12, 6, 3), "conserva": (1.0, 0.7, 0.4)}, 15,
           "El mismo mes del año anterior por el crecimiento reciente"),
    Metodo(NIVEL, "nivel", _nivel, {"ventana": (12, 6, 3), "anios": (3, 2)}, 24,
           "El promedio reciente con la forma del año, sin tendencia"),
    Metodo(SUAVIZADO, "suavizado", _ets, {"tendencia": ("amortiguada", "sin", "lineal"),
                                          "estacional": ("aditiva", "multiplicativa")}, 24,
           "Nivel, tendencia y estacionalidad que se actualizan mes a mes"),
    Metodo(REGRESION, "regresion", _regresion, {"escala": ("log", "nivel"), "vida_media": (60, 24, 12),
                                                "alpha": (0.1, 1.0, 5.0), "amortigua": (0.97, 0.9, 1.0)}, 18,
           "Tendencia, mes del año y días hábiles, con más peso en lo reciente"),
    Metodo(THETA, "theta", _theta, {"pendiente": (0.5, 0.25, 1.0)}, 24,
           "Un nivel suavizado que sigue sólo parte de la tendencia"),
    Metodo(SARIMA, "arima", _sarima, {"orden": ("011", "111")}, 36,
           "Autorregresivo con diferencia estacional", profundo=True),
)
POR_NOMBRE = {m.nombre: m for m in CATALOGO}


def proyectar(nombre: str, y: np.ndarray, h: int, meses: pd.DatetimeIndex, config: dict[str, Any]) -> np.ndarray:
    """Los `h` meses que siguen a `y` con ese método, ya acotados. `NoAplicable` si no corre."""
    m = POR_NOMBRE[nombre]
    if len(y) < m.minimo:
        raise NoAplicable(f"necesita {m.minimo} meses de historia y hay {len(y)}")
    return acotar(np.asarray(m.f(y, h, meses[: len(y)], **config), dtype=float), y)
