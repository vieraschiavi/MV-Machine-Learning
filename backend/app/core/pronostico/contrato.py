"""Qué devuelve el pronóstico, escrito una sola vez y verificable.

La pantalla, el Excel, las tablas de Power BI y el notebook leen el mismo
diccionario. Este módulo es la definición: `validar` recorre un resultado y
devuelve lo que falta o sobra de tipo. Las pruebas pasan por acá tanto lo que
arma el motor como el ejemplo con el que se dibuja la pantalla, así ninguno de
los dos se puede correr sin que se note.

Convenciones:

* un período es el primer día del mes, `aaaa-mm-01`;
* un porcentaje va en puntos (12.5 es 12,5 %), nunca en tanto por uno;
* un número que no se pudo calcular es `None`, nunca 0 ni NaN;
* `wmape` es Σ|proyectado − real| ÷ Σ|real| en %, y `sesgo` es
  Σ(proyectado − real) ÷ Σ|real| en % (positivo: proyecta de más).
"""
from __future__ import annotations

import math
import re
from typing import Any

VERSION = 1
HORIZONTE_MIN, HORIZONTE_MAX = 12, 60
MESES_HISTORIA = 60
CLASES = ("ALTA", "MEDIA", "BAJA", "NO_PROYECTABLE")
NIVELES = ("ok", "revisar", "alerta")
TRAMOS = ("inicio", "seleccion", "holdout")
RESPALDOS = ("medido", "extrapolado")
ESTADOS = ("elegido", "componente", "descartado", "no_evaluado")

NUM, TXT, SI, ENT = "num", "txt", "si", "ent"          # número, texto, booleano, entero
MES = "mes"


class Op:
    """Un valor que puede venir vacío (`None`)."""

    def __init__(self, de: Any) -> None:
        self.de = de


class Uno:
    """Uno de una lista cerrada de textos."""

    def __init__(self, *valores: str) -> None:
        self.valores = valores


class Libre:
    """Un diccionario de claves libres (hiperparámetros)."""


METRICAS = {"wmape": Op(NUM), "mase": Op(NUM), "sesgo": Op(NUM), "r2": Op(NUM), "n": ENT}

ESQUEMA: dict[str, Any] = {
    "version": ENT,
    "meta": {"titulo": TXT, "dataset_id": Op(TXT), "columna_tiempo": TXT, "columna_valor": TXT,
             "agregacion": TXT, "dimension": Op(TXT), "explicativas": [TXT], "profundidad": TXT,
             "semilla": ENT, "segundos": NUM, "generado": TXT},
    "serie": {"desde": MES, "hasta": MES, "meses_disponibles": ENT, "meses_mostrados": ENT},
    # Los últimos 60 meses (o los que haya). `proyectado` es lo que el programa habría dicho ANTES de
    # que pasara el mes; `proyectado_12`, lo que habría dicho un año antes. Los primeros meses no
    # tienen: no había historia con qué proyectarlos.
    "historico": [{"periodo": MES, "real": Op(NUM), "proyectado": Op(NUM), "proyectado_12": Op(NUM),
                   "inferior": Op(NUM), "superior": Op(NUM), "desvio": Op(NUM), "desvio_pct": Op(NUM),
                   "meses_antes": Op(ENT), "tramo": Uno(*TRAMOS), "corregido": SI}],
    "futuro": [{"periodo": MES, "valor": NUM, "inferior": NUM, "superior": NUM, "anio_anterior": Op(NUM),
                "variacion_pct": Op(NUM), "respaldo": Uno(*RESPALDOS)}],
    "horizonte": {"meses": ENT, "hasta": MES, "minimo": ENT, "maximo": ENT, "medido_hasta": ENT,
                  "opciones": [{"meses": ENT, "hasta": MES, "etiqueta": TXT}]},
    "anual": [{"anio": ENT, "real": Op(NUM), "proyectado": Op(NUM), "total": NUM, "meses_reales": ENT,
               "meses_proyectados": ENT, "completo": SI, "variacion_pct": Op(NUM), "inferior": Op(NUM),
               "superior": Op(NUM)}],
    "kpis": {"ultimos_12": Op(NUM), "ultimos_12_var_pct": Op(NUM), "proximos_12": Op(NUM),
             "proximos_12_var_pct": Op(NUM), "cierre_anio": Op(NUM), "cierre_anio_etiqueta": TXT,
             "cierre_anio_var_pct": Op(NUM), "proximo_anio": Op(NUM), "proximo_anio_etiqueta": TXT,
             "proximo_anio_var_pct": Op(NUM), "precision_pct": Op(NUM), "mejora_vs_ingenuo_pct": Op(NUM),
             "sesgo_pct": Op(NUM), "cobertura_banda_pct": Op(NUM), "banda_nivel_pct": NUM},
    "modelo": {"elegido": TXT, "porque": TXT, "politica": TXT, "estable": SI,
               "componentes": [{"modelo": TXT, "peso_pct": NUM, "hiperparametros": Libre()}]},
    "validacion": {"seleccion": METRICAS, "holdout": Op(METRICAS), "ingenuo_seleccion": METRICAS,
                   "ingenuo_holdout": Op(METRICAS), "brecha_pct": Op(NUM), "skill_pct": Op(NUM),
                   "direccion_pct": Op(NUM),
                   "tramos": [{"tramo": Uno("entrenamiento", "seleccion", "holdout"), "desde": MES, "hasta": MES}],
                   "cortes": [{"corte": MES, "tramo": Uno("seleccion", "holdout"), "wmape": Op(NUM),
                               "wmape_ingenuo": Op(NUM)}],
                   "por_horizonte": [{"meses_adelante": ENT, "wmape": Op(NUM), "wmape_ingenuo": Op(NUM), "n": ENT}]},
    "ranking": [{"modelo": TXT, "familia": TXT, "hiperparametros": Libre(), "seleccion_wmape": Op(NUM),
                 "seleccion_mase": Op(NUM), "holdout_wmape": Op(NUM), "holdout_mase": Op(NUM),
                 "sesgo": Op(NUM), "configuraciones": ENT, "estado": Uno(*ESTADOS), "motivo": TXT}],
    "busqueda": {"probadas": ENT, "semilla": ENT, "espacio": [{"modelo": TXT, "parametro": TXT, "valores": TXT}],
                 "ensayos": [{"modelo": TXT, "n": ENT, "hiperparametros": Libre(), "wmape": Op(NUM),
                              "elegido": SI}]},
    "explicacion": Op({"metodo": TXT, "sobre": TXT, "peso_en_el_modelo_pct": NUM,
                       "variables": [{"variable": TXT, "que_es": TXT, "importancia_pct": NUM,
                                      "direccion": Uno("sube", "baja", "mixta"), "correlacion": Op(NUM)}],
                       # Una muestra para el gráfico de enjambre: impacto en % del nivel y valor de la
                       # variable de 0 (el más bajo) a 1 (el más alto).
                       "puntos": [{"variable": TXT, "impacto": NUM, "valor": Op(NUM)}],
                       # La cascada de cada mes proyectado: base + contribuciones = valor del modelo.
                       "por_mes": [{"periodo": MES, "base": NUM, "resultado": NUM,
                                    "contribuciones": [{"variable": TXT, "valor": NUM}]}]}),
    "correlaciones": {"variables": [TXT], "matriz": [[Op(NUM)]],
                      "con_objetivo": [{"variable": TXT, "rezago": ENT, "correlacion": NUM, "n": ENT,
                                        "significativa": SI}],
                      "autocorrelacion": [{"rezago": ENT, "valor": NUM}], "banda_ruido": NUM},
    # `indice_estacional`: doce valores, de enero a diciembre; 1 es un mes promedio.
    "descomposicion": Op({"periodos": [MES], "tendencia": [Op(NUM)], "estacionalidad": [Op(NUM)],
                          "residuo": [Op(NUM)], "indice_estacional": [NUM], "fuerza_tendencia_pct": NUM,
                          "fuerza_estacional_pct": NUM}),
    "segmentos": [{"segmento": TXT, "ultimos_12": Op(NUM), "proximos_12": Op(NUM), "variacion_pct": Op(NUM),
                   "participacion_pct": Op(NUM), "wmape": Op(NUM), "skill_pct": Op(NUM), "clase": Uno(*CLASES),
                   "modelo": TXT, "periodos": [MES], "real": [Op(NUM)], "proyectado": [Op(NUM)]}],
    "calidad": {"clase": Uno(*CLASES), "nivel": Uno(*NIVELES), "texto": TXT, "piso_ruido_pct": Op(NUM),
                "quiebre": Op(TXT)},
    "avisos": [{"nivel": Uno("info", "revisar", "alerta"), "texto": TXT}],
    "variables_excluidas": [{"variable": TXT, "motivo": TXT}],
}

_MES = re.compile(r"^\d{4}-(0[1-9]|1[0-2])-01$")


def _es_numero(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _mirar(regla: Any, v: Any, ruta: str, fallas: list[str]) -> None:
    if isinstance(regla, Op):
        if v is not None:
            _mirar(regla.de, v, ruta, fallas)
        return
    if isinstance(regla, Uno):
        if v not in regla.valores:
            fallas.append(f"{ruta}: «{v}» no es uno de {regla.valores}")
        return
    if isinstance(regla, Libre):
        if not isinstance(v, dict):
            fallas.append(f"{ruta}: tenía que ser un diccionario")
        return
    if isinstance(regla, dict):
        if not isinstance(v, dict):
            fallas.append(f"{ruta}: tenía que ser un diccionario")
            return
        fallas += [f"{ruta}.{k}: falta" for k in regla if k not in v]
        fallas += [f"{ruta}.{k}: no está en el contrato" for k in v if k not in regla]
        for k, sub in regla.items():
            if k in v:
                _mirar(sub, v[k], f"{ruta}.{k}", fallas)
        return
    if isinstance(regla, list):
        if not isinstance(v, list):
            fallas.append(f"{ruta}: tenía que ser una lista")
            return
        for i, x in enumerate(v):
            _mirar(regla[0], x, f"{ruta}[{i}]", fallas)
        return
    bien = {NUM: _es_numero(v), ENT: isinstance(v, int) and not isinstance(v, bool), SI: isinstance(v, bool),
            TXT: isinstance(v, str), MES: isinstance(v, str) and bool(_MES.match(v))}[regla]
    if not bien:
        fallas.append(f"{ruta}: {v!r} no es {regla}")


def validar(resultado: dict[str, Any]) -> list[str]:
    """Las diferencias entre `resultado` y el contrato. Vacío: cumple."""
    fallas: list[str] = []
    _mirar(ESQUEMA, resultado, "resultado", fallas)
    if fallas:
        return fallas
    h = resultado["horizonte"]
    if len(resultado["futuro"]) != h["meses"]:
        fallas.append(f"futuro: {len(resultado['futuro'])} meses y el horizonte dice {h['meses']}")
    if len(resultado["historico"]) != resultado["serie"]["meses_mostrados"]:
        fallas.append("historico: no coincide con serie.meses_mostrados")
    n = len(resultado["correlaciones"]["variables"])
    if any(len(f) != n for f in resultado["correlaciones"]["matriz"]) or len(resultado["correlaciones"]["matriz"]) != n:
        fallas.append("correlaciones.matriz: no es cuadrada")
    for f in resultado["futuro"]:
        if not f["inferior"] <= f["valor"] <= f["superior"]:
            fallas.append(f"futuro {f['periodo']}: el valor cae fuera de su banda")
    for s in resultado["segmentos"]:
        if not len(s["periodos"]) == len(s["real"]) == len(s["proyectado"]):
            fallas.append(f"segmento {s['segmento']}: períodos, real y proyectado no miden lo mismo")
    return fallas
