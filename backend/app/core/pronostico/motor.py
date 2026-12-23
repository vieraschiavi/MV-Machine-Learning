"""De los datos al pronóstico completo, en una llamada.

El orden importa y es siempre el mismo: se mide el procedimiento parado doce
meses atrás, se informa ese error, y recién después se repite con todos los
datos para proyectar. ``informe`` arma el resultado; acá se calcula.
"""
from __future__ import annotations

import datetime as dt
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from . import arboles as A
from . import datos as D
from . import validacion as V
from .contrato import HORIZONTE_MAX, HORIZONTE_MIN
from .metodos import INGENUO, M

PROFUNDIDADES = tuple(A.CONFIGURACIONES)
Progreso = Callable[[float, str], None]


def horizonte_por_defecto(ultimo: pd.Timestamp) -> int:
    """Hasta diciembre del año siguiente al último dato: entre 12 y 23 meses."""
    return M + (M - ultimo.month)


def opciones_de_horizonte(ultimo: pd.Timestamp) -> list[dict[str, Any]]:
    defecto = horizonte_por_defecto(ultimo)
    textos = {12: "12 meses", 24: "24 meses", 36: "3 años", 48: "4 años", 60: "5 años"}
    textos[defecto] = f"Hasta diciembre de {ultimo.year + 1}"
    return [{"meses": k, "hasta": f"{ultimo + pd.DateOffset(months=k):%Y-%m}-01", "etiqueta": textos[k]}
            for k in sorted(textos)]


def revisar_horizonte(h: int | None, ultimo: pd.Timestamp) -> int:
    if h is None:
        return horizonte_por_defecto(ultimo)
    if not HORIZONTE_MIN <= int(h) <= HORIZONTE_MAX:
        raise ValueError(f"Se proyecta entre {HORIZONTE_MIN} y {HORIZONTE_MAX} meses (5 años); pediste {h}.")
    return int(h)


@dataclass
class Segmento:
    nombre: str
    historia: D.Historia
    decision: V.Decision
    recorrido: V.Recorrido
    futuro: np.ndarray


@dataclass
class Calculo:
    """Todo lo calculado, antes de escribirlo como resultado."""
    panel: D.Panel
    h: int
    recorrido: V.Recorrido
    final: V.Decision
    futuro: np.ndarray
    banda: V.Banda
    bosque: V.Bosque
    segmentos: list[Segmento] = field(default_factory=list)
    segundos: float = 0.0

    @property
    def ciega(self) -> V.Decision | None:
        """La decisión con la que se midió el tramo ciego (o la última antes del final, si no hay tramo)."""
        ds = self.recorrido.decisiones
        return ds[max(ds)] if ds else None


def calcular(panel: D.Panel, h: int, profundidad: str, semilla: int, progreso: Progreso) -> Calculo:
    t0 = time.time()
    y, n, mide = panel.total, panel.n, panel.mide()
    bosque = V.Bosque({"": y, **panel.segmentos}, panel.explicativas, panel.meses, semilla)

    def avisar(i: int, de: int, metodo: str) -> None:
        cual = "El tramo ciego" if i == de - 1 else f"Año {i + 1} de {de - 1} hacia atrás"
        progreso(8 + 42 * i / max(de, 1), f"{cual}: midiendo «{metodo}»")

    progreso(6, "Parado en cada año del pasado, sin ver lo que siguió")
    rec = V.recorrer(y, mide, panel.meses, h, bosque=bosque, profundidad=profundidad, semilla=semilla, avisar=avisar)
    progreso(50, "Eligiendo el modelo con toda la historia")
    final = V.decidir(y, mide, panel.meses, n, h, bosque=bosque,
                      configs_arboles=A.configuraciones(A.CONFIGURACIONES[profundidad], semilla),
                      profundo=profundidad == "profunda", avisar=lambda m: progreso(55, f"Buscando hiperparámetros de «{m}»"))
    futuro = V.proyectar_con(final, y, panel.meses, n, h, bosque)[""]
    banda = V.Banda(V.errores_relativos(rec, y, mide, n))
    c = Calculo(panel, h, rec, final, futuro, banda, bosque)
    def arbol(d: V.Decision | None) -> list[dict[str, Any]]:
        return [d.configs[A.ARBOLES]] if d and A.ARBOLES in d.configs else []

    for i, (nombre, serie) in enumerate(panel.segmentos.items()):
        progreso(66 + 24 * i / len(panel.segmentos), f"Segmento «{nombre}» ({i + 1} de {len(panel.segmentos)})")
        c.segmentos.append(_segmento(nombre, serie, panel, h, bosque, arbol(c.ciega), arbol(final), semilla))
    if panel.aditiva and c.segmentos:
        _conciliar(c)
    c.segundos = time.time() - t0
    return c


def _segmento(nombre: str, serie: D.Historia, panel: D.Panel, h: int, bosque: V.Bosque, configs_de_antes: list,
              configs: list, semilla: int) -> Segmento:
    """Un segmento elige su propio modelo. Usa los árboles ya entrenados con todas las series, sin buscar de nuevo.

    Sus meses ciegos se miden con los hiperparámetros que el total había elegido antes de esos meses; los de hoy ya
    los vieron.
    """
    mide = panel.mide() & np.isfinite(serie.crudo)
    rec = V.recorrer(serie, mide, panel.meses, h, bosque=bosque if configs_de_antes else None, profundidad="rapida",
                     semilla=semilla, solo_ciegos=True, configs=configs_de_antes)
    d = V.decidir(serie, mide, panel.meses, panel.n, h, bosque=bosque if configs else None, configs_arboles=configs)
    return Segmento(nombre, serie, d, rec, V.proyectar_con(d, serie, panel.meses, panel.n, h, bosque if configs else None)[""])


def _conciliar(c: Calculo) -> None:
    """Lleva la suma de los segmentos al total, repartiendo la diferencia según el tamaño de cada uno. El total
    manda porque es el que se midió: sumado, los errores de los segmentos se compensan."""
    v = np.array([s.futuro for s in c.segmentos])
    peso = np.abs(v)
    parte = np.divide(peso, peso.sum(axis=0), out=np.full_like(v, 1 / len(v)), where=peso.sum(axis=0) > 0)
    for s, fila in zip(c.segmentos, v + (c.futuro - v.sum(axis=0)) * parte, strict=True):
        s.futuro = fila


def _que(columna: str, agregacion: str) -> str:
    return "Cantidad de filas" if agregacion == "count" else columna


def pronosticar(df: pd.DataFrame, columna_tiempo: str, columna_valor: str, *, agregacion: str = "sum",
                horizonte: int | None = None, dimension: str | None = None, explicativas: Sequence[str] = (),
                filtro: dict[str, str] | None = None, profundidad: str = "normal", semilla: int = A.SEMILLA,
                titulo: str = "", dataset_id: str | None = None, hoy: dt.date | None = None,
                progreso: Progreso | None = None) -> dict[str, Any]:
    """El pronóstico de un DataFrame. Sin `horizonte`, hasta diciembre del próximo año."""
    return _correr(lambda: D.desde_dataframe(df, columna_tiempo, columna_valor, agregacion=agregacion, dimension=dimension,
                                             explicativas=explicativas, filtro=filtro, hoy=hoy),
                   {"titulo": titulo or columna_valor, "dataset_id": dataset_id, "columna_tiempo": columna_tiempo,
                    "columna_valor": _que(columna_valor, agregacion), "agregacion": agregacion, "dimension": dimension},
                   horizonte, profundidad, semilla, progreso)


def pronosticar_dataset(ds_id: str, columna_tiempo: str, columna_valor: str, *, agregacion: str = "sum",
                        horizonte: int | None = None, dimension: str | None = None, explicativas: Sequence[str] = (),
                        filtro: dict[str, str] | None = None, profundidad: str = "normal", semilla: int = A.SEMILLA,
                        titulo: str = "", hoy: dt.date | None = None, progreso: Progreso | None = None) -> dict[str, Any]:
    """El pronóstico de un dataset cargado, sin traer sus filas a memoria."""
    return _correr(lambda: D.desde_dataset(ds_id, columna_tiempo, columna_valor, agregacion=agregacion, dimension=dimension,
                                           explicativas=explicativas, filtro=filtro, hoy=hoy),
                   {"titulo": titulo or columna_valor, "dataset_id": ds_id, "columna_tiempo": columna_tiempo,
                    "columna_valor": _que(columna_valor, agregacion), "agregacion": agregacion, "dimension": dimension},
                   horizonte, profundidad, semilla, progreso)


def _correr(armar: Callable[[], D.Panel], meta: dict[str, Any], horizonte: int | None, profundidad: str, semilla: int,
            progreso: Progreso | None) -> dict[str, Any]:
    from . import informe
    if profundidad not in PROFUNDIDADES:
        raise ValueError(f"Profundidad desconocida: «{profundidad}». Usá {', '.join(PROFUNDIDADES)}.")
    avisar = progreso or (lambda _p, _m: None)
    avisar(2, "Agrupando los datos por mes")
    panel = armar()
    h = revisar_horizonte(horizonte, panel.meses[-1])
    c = calcular(panel, h, profundidad, semilla, avisar)
    avisar(92, "Explicando el modelo")
    r = informe.armar(c, meta | {"profundidad": profundidad, "semilla": semilla,
                                 "explicativas": list(panel.explicativas)})
    avisar(99, "Listo")
    return r


__all__ = ["INGENUO", "PROFUNDIDADES", "calcular", "horizonte_por_defecto", "opciones_de_horizonte", "pronosticar",
           "pronosticar_dataset"]
