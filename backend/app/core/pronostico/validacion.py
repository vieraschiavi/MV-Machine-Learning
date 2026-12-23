"""Elegir sin hacerse trampa: cortes hacia atrás, error cruzado y holdout ciego.

Tres reglas sostienen el número que se muestra:

1. **Cada corte ve sólo el pasado.** Todo método recibe la serie recortada.
2. **Ninguna elección se mide con los datos con que se eligió.** Los
   hiperparámetros de un corte interno se eligen con los *otros* cortes, y los
   integrantes de un ensamble también. Sin eso, un método con cincuenta
   configuraciones le gana a uno con una sólo por haber tirado más dados.
3. **El tramo ciego se mira una vez.** ``decidir`` se corre parada doce meses
   atrás y lo que habría proyectado se compara con lo que pasó. Después el mismo
   procedimiento se repite con todos los datos para proyectar de verdad: el
   número que se informa es el del procedimiento, medido donde nadie eligió nada.

Por qué se promedia y no se corona a un campeón: se midió, con series mensuales
reales de la competencia M3 y 18 meses a ciegas. En las 150 con las que se
eligió esta regla, promediar los modelos que quedaron cerca erró 6,3 % menos que
quedarse con el ganador de las pruebas; en otras 180, que no se usaron para
elegir nada, 1,6 % menos (y 21 % menos que repetir el año anterior). La ventaja
es chica y va siempre para el mismo lado: con cinco o seis cortes, el ganador es
en parte suerte. Uno solo se usa cuando le gana al promedio por mucho. El
detalle está en ``docs/PRONOSTICO.md``.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from . import arboles as A
from . import metodos as T
from .datos import Historia
from .metodos import INGENUO, M, NoAplicable

PASO = 3                                          # cada cuántos meses hay un corte
DISTANCIAS = (3, 6, 9, 12, 18, 24, 36)            # cortes internos, en meses antes del corte
CERCA = 1.5                                       # entran al promedio los que erran hasta esto por el mejor
MARGEN_SOLO = 0.25                                # y uno solo reemplaza al promedio si le gana por esto
SOLO, PROMEDIO = "Un solo modelo", "Promedio de los modelos que menos erraron"
CALIBRA_MIN, CALIBRA_MAX, CALIBRA_MEJORA = 0.7, 1.4, 0.02
NIVEL_BANDA = 0.80
ERRORES_MIN = 8                                   # con menos errores medidos, una banda es un invento
MIN_DECISION = 30                                 # meses para elegir con validación interna
HILOS = 4


# ───────────────────────────────────────────────────────────── métricas ──────
@dataclass
class Tramo:
    """Lo proyectado desde un corte contra lo que pasó, con el peso de cada mes."""
    corte: int
    real: np.ndarray
    pred: np.ndarray
    peso: np.ndarray
    escala: float                                 # error de repetir el año anterior dentro de la historia (MASE)


def _escala_mase(y: np.ndarray) -> float:
    e = float(np.mean(np.abs(y[M:] - y[:-M]))) if len(y) > M else 0.0
    return e if e > 0 else float(np.mean(np.abs(np.diff(y)))) if len(y) > 1 else 0.0


def wmape(tramos: Sequence[Tramo]) -> float:
    """Σ|proyectado − real| ÷ Σ|real| en %. `inf` si no hay con qué medir."""
    num = den = 0.0
    for t in tramos:
        ok = np.isfinite(t.real) & np.isfinite(t.pred)
        num += float(np.sum(t.peso[ok] * np.abs(t.pred[ok] - t.real[ok])))
        den += float(np.sum(t.peso[ok] * np.abs(t.real[ok])))
    return 100.0 * num / den if den > 0 else math.inf


def metricas(tramos: Sequence[Tramo]) -> dict[str, Any]:
    """Las del contrato: wmape, mase, sesgo, r2 y cuántos meses se midieron."""
    if not tramos:
        return {"wmape": None, "mase": None, "sesgo": None, "r2": None, "n": 0}
    real, pred, peso = (np.concatenate([getattr(t, k) for t in tramos]) for k in ("real", "pred", "peso"))
    esc = np.concatenate([np.full(len(t.real), t.escala) for t in tramos])
    ok = np.isfinite(real) & np.isfinite(pred)
    real, pred, peso, esc = real[ok], pred[ok], peso[ok], esc[ok]
    total = float(np.sum(peso * np.abs(real))) if ok.any() else 0.0
    if total <= 0:
        return {"wmape": None, "mase": None, "sesgo": None, "r2": None, "n": int(ok.sum())}
    e = pred - real
    medio = float(np.average(real, weights=peso))
    var = float(np.sum(peso * (real - medio) ** 2))
    con = esc > 0
    return {"wmape": redondo(100 * np.sum(peso * np.abs(e)) / total, 2),
            "mase": redondo(np.average(np.abs(e[con]) / esc[con], weights=peso[con]), 3) if con.any() else None,
            "sesgo": redondo(100 * np.sum(peso * e) / total, 2),
            "r2": redondo(1 - np.sum(peso * e ** 2) / var, 3) if var > 0 and len(real) > 3 else None, "n": len(real)}


def redondo(v: Any, d: int = 2) -> float | None:
    v = float(v) if v is not None else math.nan
    return round(v, d) + 0.0 if math.isfinite(v) else None


# ──────────────────────────────────────────────────────── cortes internos ────
def pliegues(c: int, h: int) -> list[tuple[int, int]]:
    """`(corte, meses a medir)` anteriores a `c`. Pide dos años de historia y afloja sólo si no hay."""
    for minimo in (24, 18, 15, M):
        out = [(c - d, min(d, h)) for d in DISTANCIAS if c - d >= minimo and (d <= M or d <= h + 6)]
        if len(out) >= 3:
            return out
    return out


def _pesos(pl: Sequence[tuple[int, int]]) -> list[np.ndarray]:
    """El mes 1 lo miden todos los cortes y el 24 uno solo: cada distancia tiene que pesar lo mismo."""
    veces = np.zeros(max(h for _, h in pl))
    for _, h in pl:
        veces[:h] += 1
    return [1.0 / veces[:h] for _, h in pl]


class Bosque:
    """Los ajustes del modelo de árboles, guardados por corte y configuración.

    El modelo es global: aprende del total y de los segmentos juntos, así que un mismo ajuste sirve para
    elegir el del total y el de cada segmento.
    """

    def __init__(self, series: dict[str, Historia], explicativas: dict[str, np.ndarray], meses: pd.DatetimeIndex,
                 semilla: int) -> None:
        # El total primero y los segmentos por nombre. Vienen ordenados por tamaño de hoy, y el orden de las filas
        # mueve un poco a los árboles: un corte del pasado se enteraba así de cuál iba a ser el más grande.
        self.series = {k: series[k] for k in sorted(series)}
        self.x, self.meses, self.semilla = list(explicativas.values()), meses, semilla
        self._tablas: dict[int, A.Filas] = {}
        self._hechos: dict[tuple, A.Ajustado] = {}

    def _tabla(self, c: int) -> A.Filas:
        """Los ejemplos que existían en `c`: su mes objetivo ya había pasado."""
        if c not in self._tablas:
            h_max = max(1, min(A.BLOQUE, c - A.HISTORIA_MIN - 6))
            f = A.filas({k: v.hasta(c) for k, v in self.series.items()}, self.x, self.meses[:c],
                        range(A.HISTORIA_MIN, c), h_max)
            self._tablas[c] = f.parte(np.isfinite(f.objetivo) & (f.corte + f.h <= c))
        return self._tablas[c]

    def ajuste(self, c: int, config: dict[str, Any]) -> A.Ajustado:
        clave = (c, *config.values())
        if clave not in self._hechos:
            self._hechos[clave] = A.ajustar(self._tabla(c), config, self.semilla)
        return self._hechos[clave]

    def ejemplos(self, c: int) -> A.Filas:
        return self._tabla(c)

    def proyectar(self, y: Historia, c: int, h: int, config: dict[str, Any], nivel: float = 1.0) -> np.ndarray:
        m = self.ajuste(c, config)
        return A.proyectar(A.Ajustado(m.modelo, m.motor, m.h_max, nivel, config), y.hasta(c), self.x, self.meses, h)


# ──────────────────────────────────────────────────────────── la decisión ────
@dataclass
class Familia:
    """Un método con todas sus configuraciones medidas en los cortes internos."""
    nombre: str
    configs: list[dict[str, Any]]
    preds: list[list[np.ndarray]]                 # [configuración][corte]
    elegida: int = 0
    cruzada: list[np.ndarray] = field(default_factory=list)        # por corte, con la configuración que eligen los OTROS
    error: float = math.inf                       # el cruzado
    nivel: float = 1.0
    probadas: int = 0
    ensayos: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class Decision:
    corte: int
    pesos: dict[str, float]                       # método → peso en la proyección
    configs: dict[str, dict[str, Any]]
    niveles: dict[str, float]
    politica: str
    nombre: str
    tramos: list[Tramo]                           # lo proyectado (cruzado) en los cortes internos
    tramos_ingenuo: list[Tramo]
    por_familia: dict[str, dict[str, Any]]        # método → métricas de selección
    ensayos: list[dict[str, Any]]
    motivos: dict[str, str]                       # por qué no se evaluó
    error_solo: float = math.inf                  # el error cruzado del mejor modelo solo…
    error_junto: float = math.inf                 # …y el del promedio
    mejor_solo: str = ""

    @property
    def medida(self) -> bool:
        """¿Se eligió midiendo, o faltaba historia y se promedió lo que hubiera?"""
        return bool(self.por_familia)


def _medidor(y: Historia, mide: np.ndarray, pl: Sequence[tuple[int, int]]) -> Callable[[list[np.ndarray]], list[Tramo]]:
    pesos = _pesos(pl)
    reales = [np.where(mide[v: v + h], y.crudo[v: v + h], np.nan) for v, h in pl]
    escalas = [_escala_mase(y.hasta(v)) for v, _ in pl]
    return lambda preds: [Tramo(v, r, p, w, e) for (v, _), r, p, w, e in zip(pl, reales, preds, pesos, escalas, strict=True)]


def _cerrar(f: Familia, medir: Callable) -> Familia:
    """Elige la configuración con todos los cortes, y mide la familia con la que eligen los otros."""
    tramos = [medir(p) for p in f.preds]
    errores = [wmape(t) for t in tramos]
    f.elegida = int(np.argmin(errores))
    k = len(f.preds[0])
    for i in range(k):
        sin_i = [wmape(t[:i] + t[i + 1:]) for t in tramos] if k > 1 else errores
        f.cruzada.append(f.preds[int(np.argmin(sin_i))][i])
    f.error = wmape(medir(f.cruzada))
    f.probadas = f.probadas or len(f.configs)
    f.ensayos = [{"modelo": f.nombre, "n": i + 1, "hiperparametros": c, "wmape": redondo(e, 2), "elegido": i == f.elegida}
                 for i, (c, e) in enumerate(zip(f.configs, errores, strict=True))]
    return f


def _familia_clasica(m: T.Metodo, y: Historia, meses: pd.DatetimeIndex, pl, medir) -> Familia:
    configs, preds, motivo = [], [], ""
    for c in m.configuraciones():
        try:
            preds.append([T.proyectar(m.nombre, y.hasta(v), h, meses, c) for v, h in pl])
            configs.append(c)
        except NoAplicable as exc:
            motivo = str(exc)
    if not configs:
        raise NoAplicable(motivo)
    return _cerrar(Familia(m.nombre, configs, preds), medir)


def _familia_arboles(b: Bosque, y: Historia, pl, medir, configs: list[dict[str, Any]]) -> Familia:
    """Dos rondas: todas las configuraciones en dos cortes, y las mejores en todos."""
    ronda = sorted({0, len(pl) - 1})

    def en(cuales: Sequence[int], c: dict[str, Any]) -> list[np.ndarray]:
        return [b.proyectar(y, pl[i][0], pl[i][1], c) for i in cuales]

    for i in ronda:                                # la tabla se arma una vez, antes de abrir los hilos
        b.ejemplos(pl[i][0])
    ensayos: list[dict[str, Any]] = []
    if len(configs) > A.FINALISTAS:
        with ThreadPoolExecutor(HILOS) as ex:
            primera = list(ex.map(lambda c: en(ronda, c), configs))
        vacios = [np.full(h, np.nan) for _, h in pl]
        notas = [wmape(medir([p[ronda.index(i)] if i in ronda else vacios[i] for i in range(len(pl))])) for p in primera]
        orden = sorted(range(len(configs)), key=lambda i: notas[i])
        ensayos = [{"modelo": A.ARBOLES, "n": i + 1, "hiperparametros": configs[i], "wmape": redondo(notas[i], 2),
                    "elegido": False} for i in range(len(configs))]
        quedan = sorted(orden[: A.FINALISTAS])
    else:
        quedan = list(range(len(configs)))
    for v, _ in pl:
        b.ejemplos(v)
    with ThreadPoolExecutor(HILOS) as ex:
        preds = list(ex.map(lambda i: en(range(len(pl)), configs[i]), quedan))
    f = _cerrar(Familia(A.ARBOLES, [configs[i] for i in quedan], preds, probadas=len(configs)), medir)
    if ensayos:
        for i, fin in zip(quedan, f.ensayos, strict=True):
            ensayos[i] |= {"wmape": fin["wmape"], "elegido": fin["elegido"]}
        f.ensayos = ensayos
    return _calibrar(f, medir)


def _calibrar(f: Familia, medir: Callable) -> Familia:
    """Corrige el nivel (real ÷ proyectado en los otros cortes) sólo si eso baja el error cruzado."""
    t = medir(f.cruzada)
    sumas = [(float(np.nansum(x.peso * np.where(np.isfinite(x.real), x.real, 0))),
              float(np.nansum(x.peso * np.where(np.isfinite(x.real), x.pred, 0)))) for x in t]

    def factor(sin: int | None) -> float:
        r, p = (sum(s[j] for i, s in enumerate(sumas) if i != sin) for j in (0, 1))
        return float(np.clip(r / p, CALIBRA_MIN, CALIBRA_MAX)) if r > 0 and p > 0 else 1.0

    if len(t) < 3:
        return f
    corregida = [p * factor(i) for i, p in enumerate(f.cruzada)]
    error = wmape(medir(corregida))
    if error < f.error * (1 - CALIBRA_MEJORA):
        f.cruzada, f.error, f.nivel = corregida, error, factor(None)
    return f


def pesos_del_ensamble(errores: dict[str, float]) -> dict[str, float]:
    """Partes iguales entre los que no erraron más de `CERCA` veces lo que el mejor."""
    vivos = {n: e for n, e in errores.items() if math.isfinite(e)}
    if not vivos:
        return {n: 1 / len(errores) for n in errores}
    entran = [n for n in vivos if vivos[n] <= CERCA * max(min(vivos.values()), 1e-9)]
    return {n: 1 / len(entran) for n in entran}


def _combinar(pesos: dict[str, float], de: Callable[[str], np.ndarray]) -> np.ndarray:
    return np.sum([w * de(n) for n, w in pesos.items()], axis=0)


def decidir(y: Historia, mide: np.ndarray, meses: pd.DatetimeIndex, c: int, h: int, *, bosque: Bosque | None,
            configs_arboles: list[dict[str, Any]], profundo: bool = False,
            avisar: Callable[[str], None] = lambda _t: None) -> Decision:
    """Elige método, hiperparámetros y combinación con lo que se sabía en `c` (los primeros `c` meses)."""
    pl = pliegues(c, h)
    if len(pl) < 2 or c < 18:
        return _sin_validacion(y.hasta(c), meses, c, "Con esta historia no alcanza para medir modelos hacia atrás")
    medir = _medidor(y, mide, pl)
    familias, motivos = {}, {}
    for m in T.CATALOGO:
        if m.profundo and not profundo:
            motivos[m.nombre] = "Sólo se prueba en la búsqueda profunda"
            continue
        avisar(m.nombre)
        try:
            familias[m.nombre] = _familia_clasica(m, y, meses, pl, medir)
        except NoAplicable as exc:
            motivos[m.nombre] = str(exc)
    if bosque is not None and configs_arboles:
        avisar(A.ARBOLES)
        try:
            familias[A.ARBOLES] = _familia_arboles(bosque, y, pl, medir, configs_arboles)
        except NoAplicable as exc:
            motivos[A.ARBOLES] = str(exc)
    if not math.isfinite(familias[INGENUO].error):
        return _sin_validacion(y.hasta(c), meses, c, "En los meses para medir la serie vale cero")
    return _elegir(c, familias, motivos, medir, len(pl))


def _elegir(c: int, familias: dict[str, Familia], motivos: dict[str, str], medir: Callable, k: int) -> Decision:
    errores = {n: f.error for n, f in familias.items()}
    # Repetir el año anterior es la vara: compite solo, pero no se cuela en el promedio.
    pool = {n: f for n, f in familias.items() if n != INGENUO}
    solo = min(errores, key=errores.get)
    pesos, politica, cruzada, error_junto = {solo: 1.0}, SOLO, familias[solo].cruzada, math.inf
    if len(pool) >= 2:
        por_corte = {n: medir(f.cruzada) for n, f in pool.items()}
        preds = []
        for i in range(k):
            otros = {n: wmape(t[:i] + t[i + 1:]) for n, t in por_corte.items()}
            preds.append(_combinar(pesos_del_ensamble(otros), lambda n, i=i: pool[n].cruzada[i]))
        error_junto = wmape(medir(preds))
        if errores[solo] >= error_junto * (1 - MARGEN_SOLO):
            pesos, politica, cruzada = pesos_del_ensamble({n: f.error for n, f in pool.items()}), PROMEDIO, preds
    if len(pesos) == 1:
        politica = SOLO
    pesos = dict(sorted(pesos.items(), key=lambda t: errores[t[0]]))
    return Decision(
        corte=c, pesos=pesos, configs={n: f.configs[f.elegida] for n, f in familias.items()},
        niveles={n: f.nivel for n, f in familias.items()}, politica=politica, nombre=nombre_de(pesos),
        tramos=medir(cruzada), tramos_ingenuo=medir(familias[INGENUO].cruzada),
        por_familia={n: metricas(medir(f.cruzada)) | {"probadas": f.probadas} for n, f in familias.items()},
        ensayos=[e for f in familias.values() if len(f.ensayos) > 1 for e in f.ensayos], motivos=motivos,
        error_solo=errores[solo], error_junto=error_junto, mejor_solo=solo)


def nombre_de(pesos: dict[str, float]) -> str:
    if len(pesos) == 1:
        return next(iter(pesos))
    cortos = [n.split(" (")[0] for n in pesos]
    return "Ensamble: " + " + ".join(cortos[:3]) + (f" y {len(cortos) - 3} más" if len(cortos) > 3 else "")


def _sin_validacion(y: np.ndarray, meses: pd.DatetimeIndex, c: int, motivo: str) -> Decision:
    """Poca historia: no se elige nada. Un promedio fijo de lo que corra, sin pretender que se midió."""
    pesos: dict[str, float] = {}
    configs = {T.RITMO: {"ventana": 6, "conserva": 0.7}, T.NIVEL: {"ventana": 6, "anios": 3}}
    for n, cfg in configs.items():
        try:
            T.proyectar(n, y, 1, meses, cfg)
            pesos[n] = 1.0
        except NoAplicable:
            continue
    pesos = {n: 1 / len(pesos) for n in pesos} if pesos else {INGENUO: 1.0}
    return Decision(corte=c, pesos=pesos, configs=configs | {INGENUO: {}}, niveles={}, politica="Promedio fijo, sin elegir",
                    nombre=nombre_de(pesos), tramos=[], tramos_ingenuo=[], por_familia={}, ensayos=[],
                    motivos={"todos": motivo})


def proyectar_con(d: Decision, y: Historia, meses: pd.DatetimeIndex, c: int, h: int, bosque: Bosque | None,
                  metodos: Sequence[str] | None = None) -> dict[str, np.ndarray]:
    """Desde `c`, con lo decidido en `d`: cada método pedido y, en la clave vacía, la combinación."""
    out: dict[str, np.ndarray] = {}
    for n in metodos if metodos is not None else d.pesos:
        try:
            out[n] = (bosque.proyectar(y, c, h, d.configs[n], d.niveles.get(n, 1.0)) if n == A.ARBOLES
                      else T.proyectar(n, y.hasta(c), h, meses, d.configs[n]))
        except NoAplicable:
            continue
    vivos = {n: w for n, w in d.pesos.items() if n in out}
    if vivos:
        out[""] = _combinar({n: w / sum(vivos.values()) for n, w in vivos.items()}, lambda n: out[n])
    else:
        out[""] = T.proyectar(INGENUO, y.hasta(c), h, meses, {})
    return out


# ──────────────────────────────────────────────────────── recorrer el pasado ─
def meses_ciegos(n: int) -> int:
    """Cuánto se reserva para medir sin haber elegido nada: un año si la historia alcanza."""
    return 12 if n >= 42 else 6 if n >= 36 else 0


@dataclass
class Recorrido:
    """Lo que el programa habría dicho en cada corte del pasado."""
    ciegos: int
    decisiones: dict[int, Decision]
    lineas: dict[int, dict[str, np.ndarray]]      # corte → método → meses siguientes («» es lo elegido)

    def decision_en(self, corte: int) -> Decision:
        return self.decisiones[max(c for c in self.decisiones if c <= corte)]


def cortes_de_decision(n: int, ciegos: int, atras: int = 60) -> list[int]:
    """Cada doce meses hacia atrás se vuelve a elegir, como se haría en la vida real."""
    primero = n - ciegos if ciegos else n - PASO
    out = []
    c = primero
    while c >= 24 and c > n - atras - M:
        out.append(c)
        c -= M
    return sorted(out)


def recorrer(y: Historia, mide: np.ndarray, meses: pd.DatetimeIndex, h: int, *, bosque: Bosque | None,
             profundidad: str, semilla: int, solo_ciegos: bool = False, configs: list[dict[str, Any]] | None = None,
             avisar: Callable[[int, int, str], None] = lambda *_: None) -> Recorrido:
    """Decide y proyecta parado en cada corte. `solo_ciegos` mide nada más que el tramo ciego (segmentos)."""
    n, ciegos = len(y), meses_ciegos(len(y))
    cortes = cortes_de_decision(n, ciegos)
    if solo_ciegos:
        cortes = [n - ciegos] if ciegos else []
    decisiones, lineas = {}, {}
    for i, c in enumerate(cortes):
        ultima = c == cortes[-1]
        probar = configs if configs is not None else A.configuraciones(
            A.CONFIGURACIONES[profundidad if ultima else "rapida"], semilla)
        if c < MIN_DECISION:
            decisiones[c] = _sin_validacion(y.hasta(c), meses, c, "Poca historia en ese momento")
        else:
            decisiones[c] = decidir(y, mide, meses, c, h, bosque=bosque, configs_arboles=probar,
                                    profundo=profundidad == "profunda" and ultima,
                                    avisar=lambda t, i=i: avisar(i, len(cortes), t))
        tope = cortes[i + 1] if i + 1 < len(cortes) else n
        d = decisiones[c]
        for o in range(c, tope, PASO):
            # En el tramo ciego se miden todos los métodos, para el ranking; antes, sólo el elegido.
            todos = [*d.configs] if ultima and d.por_familia else None
            lineas[o] = proyectar_con(d, y, meses, o, min(max(M, min(h, 36)), n - o), bosque, todos)
    return Recorrido(ciegos, decisiones, lineas)


def tramos_ciegos(r: Recorrido, y: Historia, mide: np.ndarray, metodo: str) -> list[Tramo]:
    """Un método en el tramo ciego, con el mismo peso por distancia que en la selección."""
    n = len(y)
    cortes = [o for o in sorted(r.lineas) if o >= n - r.ciegos and metodo in r.lineas[o]]
    if not r.ciegos or not cortes:
        return []
    pl = [(o, n - o) for o in cortes]
    return [Tramo(o, np.where(mide[o:n], y.crudo[o:n], np.nan), r.lineas[o][metodo][: n - o], w,
                  _escala_mase(y.hasta(o)))
            for (o, _), w in zip(pl, _pesos(pl), strict=True)]


# ─────────────────────────────────────────────────────────────── las bandas ──
class Banda:
    """El rango sale de cuánto se equivocó el programa a cada distancia, no de una campana supuesta."""

    def __init__(self, errores: Sequence[tuple[int, float]], nivel: float = NIVEL_BANDA) -> None:
        self.medido = max((h for h, _ in errores), default=0) if len(errores) >= ERRORES_MIN else 0
        h_e = np.array([h for h, _ in errores], dtype=float)
        e = np.abs(np.array([v for _, v in errores], dtype=float))
        anchos = []
        for h in range(1, self.medido + 1):
            radio = 2
            while (np.abs(h_e - h) <= radio).sum() < ERRORES_MIN:
                radio += 1
            cerca = np.sort(e[np.abs(h_e - h) <= radio])
            # Con pocos errores, el cuantil se corrige hacia arriba (predicción conforme).
            anchos.append(cerca[min(len(cerca) - 1, math.ceil((len(cerca) + 1) * nivel) - 1)])
        self.anchos = np.maximum.accumulate(anchos) if anchos else np.zeros(0)

    def ancho(self, h: np.ndarray) -> np.ndarray:
        """Medio ancho relativo a `h` meses. Más lejos de lo medido, crece con la raíz de la distancia."""
        if not self.medido:
            return np.full(len(h), np.nan)
        dentro = self.anchos[np.minimum(h, self.medido) - 1]
        return dentro * np.sqrt(np.maximum(h / self.medido, 1.0))


def base_relativa(pred: np.ndarray, escala: float) -> np.ndarray:
    """Contra qué se mide un error relativo: lo proyectado, con un piso para los meses casi en cero."""
    return np.maximum(np.abs(pred), 0.2 * escala)


def errores_relativos(r: Recorrido, y: Historia, mide: np.ndarray, hasta: int) -> list[tuple[int, float]]:
    """`(meses adelante, error)` de todo lo proyectado cuyo mes ya había pasado en `hasta`."""
    out = []
    for o, linea in r.lineas.items():
        p = linea[""]
        base = base_relativa(p, float(np.mean(np.abs(y.hasta(o)[-M:]))))
        for i in range(min(len(p), hasta - o)):
            if mide[o + i] and base[i] > 0:
                out.append((i + 1, float((y.crudo[o + i] - p[i]) / base[i])))
    return out
