"""El pronóstico afuera del programa: tablas planas, Excel y modelo para Power BI o Fabric.

Entra el diccionario de ``contrato`` y no se recalcula nada: ninguna salida
puede decir un número distinto del que muestra la pantalla.

* ``tablas`` — nueve DataFrames ``pronostico_*`` con las mismas columnas y los
  mismos tipos siempre, aunque vengan vacíos: si una columna cambiara de tipo de
  una corrida a la otra, la carga siguiente rompería el modelo semántico;
* ``a_excel`` — el libro para mostrar, con gráficos nativos;
* ``para_powerbi`` — tablas, medidas DAX, la celda que las carga en un Lakehouse
  y el modelo semántico en TMDL (Direct Lake).

Sobre «Total»: ``pronostico_mensual`` trae la fila del total además de una por
segmento, porque el total se proyecta y se mide aparte: es el único con banda.
Las medidas usan una u otra, nunca las dos.

El archivo es largo a propósito: tablas, Excel y Power BI comparten los rótulos y
la descripción de cada columna, y separarlos obligaría a mantenerlos dos veces.
"""
from __future__ import annotations

import math
import re
import tempfile
import zipfile
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

from .. import fabric_relacionamiento as FR
from ..powerbi_portafolio import FORMATOS, _escribir

TOTAL = "Total"
#: Agregaciones en las que doce meses se suman. Con las demás (un margen, un precio) se promedian.
ADITIVAS = ("sum", "count")
MODELO_SEMANTICO = "Pronostico"
#: El esquema por defecto de un Lakehouse: existe tenga o no habilitados los esquemas.
ESQUEMA = "dbo"
HOJA_GRAFICO = "Datos del grafico"

Resultado = dict[str, Any]
_MESES = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")
_TRAMOS = {"inicio": "Inicio (sin proyección)", "entrenamiento": "Entrenamiento", "seleccion": "Selección",
           "holdout": "Meses ciegos"}
_ESTADOS = {"elegido": "Elegido", "componente": "Entra en la combinación", "descartado": "Descartado",
            "no_evaluado": "No evaluado"}
_SEMAFORO = {"ok": "OK", "info": "INFO", "revisar": "REVISAR", "alerta": "ALERTA"}

# ═════════════════════════════════════════════════════════════════ tablas ════
_TIPOS = {"texto": "string", "numero": "float64", "entero": "Int64", "logico": "boolean", "fecha": "datetime64[us]"}


def _columnas(**por_tipo: str) -> dict[str, str]:
    return {c: tipo for tipo, nombres in por_tipo.items() for c in nombres.split()}


#: Orden y tipo de cada columna. Es el contrato con Power BI: agregar está bien, cambiar un tipo no.
COLUMNAS: dict[str, tuple[str, dict[str, str]]] = {
    "pronostico_mensual": (
        "periodo segmento es_total tipo real proyectado valor proyectado_un_anio_antes inferior superior desvio "
        "desvio_pct mismo_mes_anio_anterior variacion_pct mes_relativo meses_antes tramo respaldo corregido",
        _columnas(fecha="periodo", logico="es_total corregido", entero="mes_relativo meses_antes",
                  numero="real proyectado valor proyectado_un_anio_antes inferior superior desvio desvio_pct "
                         "mismo_mes_anio_anterior variacion_pct")),
    "pronostico_anual": (
        "anio real proyectado total inferior superior variacion_pct meses_reales meses_proyectados completo en_mensual",
        _columnas(entero="anio meses_reales meses_proyectados", logico="completo en_mensual",
                  numero="real proyectado total inferior superior variacion_pct")),
    "pronostico_modelos": (
        "orden modelo familia estado peso_pct seleccion_wmape seleccion_mase holdout_wmape holdout_mase sesgo "
        "configuraciones hiperparametros motivo",
        _columnas(entero="orden configuraciones",
                  numero="peso_pct seleccion_wmape seleccion_mase holdout_wmape holdout_mase sesgo")),
    "pronostico_hiperparametros": (
        "origen modelo ensayo parametro valor valor_numerico wmape elegido",
        _columnas(entero="ensayo", numero="valor_numerico wmape", logico="elegido")),
    "pronostico_variables": (
        "orden variable que_es estado importancia_pct direccion correlacion metodo sobre peso_en_el_modelo_pct motivo",
        _columnas(entero="orden", numero="importancia_pct correlacion peso_en_el_modelo_pct")),
    "pronostico_correlaciones": (
        "tipo orden_a variable_a orden_b variable_b rezago correlacion n significativa",
        _columnas(entero="orden_a orden_b rezago n", numero="correlacion", logico="significativa")),
    "pronostico_segmentos": (
        "orden segmento ultimos_12 proximos_12 variacion_pct participacion_pct wmape skill_pct clase modelo",
        _columnas(entero="orden", numero="ultimos_12 proximos_12 variacion_pct participacion_pct wmape skill_pct")),
    "pronostico_validacion": (
        "bloque tramo corte meses_adelante desde hasta wmape wmape_ingenuo mase mase_ingenuo sesgo r2 n",
        _columnas(fecha="corte desde hasta", entero="meses_adelante n",
                  numero="wmape wmape_ingenuo mase mase_ingenuo sesgo r2")),
    "pronostico_ficha": ("orden clave valor numero", _columnas(entero="orden", numero="numero")),
}


def tablas(resultado: Resultado) -> dict[str, pd.DataFrame]:
    """El resultado en tablas planas y tipadas, una por tema."""
    filas: dict[str, Iterable[dict[str, Any]]] = {
        "pronostico_mensual": _filas_mensuales(resultado),
        "pronostico_anual": _filas_anuales(resultado),
        "pronostico_modelos": _filas_modelos(resultado),
        "pronostico_hiperparametros": _filas_hiperparametros(resultado),
        "pronostico_variables": _filas_variables(resultado),
        "pronostico_correlaciones": _filas_correlaciones(resultado),
        "pronostico_segmentos": [{"orden": i, **s, "segmento": n} for i, (n, s) in enumerate(_segmentos(resultado), 1)],
        "pronostico_validacion": _filas_validacion(resultado),
        "pronostico_ficha": _filas_ficha(resultado),
    }
    return {nombre: _tabla(nombre, f) for nombre, f in filas.items()}


def _tabla(nombre: str, filas: Iterable[dict[str, Any]]) -> pd.DataFrame:
    orden, tipos = COLUMNAS[nombre]
    columnas = orden.split()
    df = pd.DataFrame([{c: f.get(c) for c in columnas} for f in filas], columns=columnas, dtype=object)
    for c in columnas:
        tipo = tipos.get(c, "texto")
        # Las fechas del contrato son texto ISO; en microsegundos porque Spark no lee Parquet en nanosegundos.
        serie = pd.to_datetime(df[c], format="ISO8601") if tipo == "fecha" else df[c]
        df[c] = serie.astype(_TIPOS[tipo])
    return df


def _segmentos(r: Resultado) -> list[tuple[str, dict[str, Any]]]:
    """Cada segmento con un nombre que no se confunda con la fila del total."""
    return [(f"{s['segmento']} (segmento)" if s["segmento"].strip().casefold() == TOTAL.casefold() else s["segmento"], s)
            for s in r["segmentos"]]


def _distancia(desde: str, hasta: str) -> int:
    """Meses de `desde` a `hasta`."""
    return (int(hasta[:4]) - int(desde[:4])) * 12 + int(hasta[5:7]) - int(desde[5:7])


def _un_anio_antes(periodo: str) -> str:
    return f"{int(periodo[:4]) - 1:04d}{periodo[4:]}"


def _variacion(nuevo: float | None, viejo: float | None) -> float | None:
    """Variación en puntos. Sobre el valor absoluto: con una base negativa el signo saldría al revés."""
    return None if nuevo is None or not viejo else round((nuevo - viejo) / abs(viejo) * 100, 2)


def _con_anio_anterior(filas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    valor = {f["periodo"]: f["valor"] for f in filas}
    fuera = []
    for f in filas:
        antes = valor.get(_un_anio_antes(f["periodo"]))
        fuera.append({"mismo_mes_anio_anterior": antes, "variacion_pct": _variacion(f["valor"], antes), **f})
    return fuera


def _filas_mensuales(r: Resultado) -> list[dict[str, Any]]:
    hasta = r["serie"]["hasta"]
    total = [{**h, "tipo": "real", "valor": h["real"], "proyectado_un_anio_antes": h["proyectado_12"]}
             for h in r["historico"]]
    total += [{**f, "tipo": "proyectado", "proyectado": f["valor"], "mismo_mes_anio_anterior": f["anio_anterior"]}
              for f in r["futuro"]]
    filas = [{**f, "segmento": TOTAL, "es_total": True} for f in _con_anio_anterior(total)]
    tramo = {h["periodo"]: h["tramo"] for h in r["historico"]}
    for nombre, s in _segmentos(r):
        filas += [{**f, "segmento": nombre, "es_total": False}
                  for f in _con_anio_anterior(_meses_del_segmento(s, hasta, tramo))]
    return [{**f, "mes_relativo": _distancia(hasta, f["periodo"]), "corregido": bool(f.get("corregido"))}
            for f in filas]


def _filas_anuales(r: Resultado) -> list[dict[str, Any]]:
    """`en_mensual`: si todos los meses reales del año están en `pronostico_mensual`. Con más historia que la que
    se muestra, el primer año trae meses que ahí no se listan, y sumar el mensual da menos."""
    reales = [h["periodo"][:4] for h in r["historico"] if h["real"] is not None]
    return [{**a, "en_mensual": reales.count(str(a["anio"])) == a["meses_reales"]} for a in r["anual"]]


def _meses_del_segmento(s: dict[str, Any], hasta: str, tramo: dict[str, str]) -> list[dict[str, Any]]:
    """Sin banda ni respaldo: el contrato los mide sólo para el total y acá no se inventan."""
    fuera = []
    for periodo, real, proyectado in zip(s["periodos"], s["real"], s["proyectado"], strict=True):
        futuro = periodo > hasta
        hay_par = not futuro and real is not None and proyectado is not None
        fuera.append({"periodo": periodo, "tipo": "proyectado" if futuro else "real",
                      "real": None if futuro else real, "proyectado": proyectado,
                      "valor": proyectado if futuro else real, "tramo": tramo.get(periodo),
                      "desvio": round(proyectado - real, 2) if hay_par else None,
                      "desvio_pct": _variacion(proyectado, real) if hay_par else None})
    return fuera


def _texto(v: Any) -> str:
    """Un valor de configuración para leer: coma decimal, y una raya cuando no se fijó."""
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return "—"
    if isinstance(v, bool):
        return "sí" if v else "no"
    if isinstance(v, float):
        return f"{v:.10f}".rstrip("0").rstrip(".").replace(".", ",") if abs(v) >= 1e-6 or v == 0 else f"{v:.3g}"
    if isinstance(v, (list, tuple)):
        return ", ".join(_texto(x) for x in v)
    if isinstance(v, dict):
        return _config(v)
    return str(v)


def _numero(v: Any) -> float | None:
    es = isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
    return float(v) if es else None


def _config(hiperparametros: dict[str, Any]) -> str:
    return " · ".join(f"{k} = {_texto(v)}" for k, v in hiperparametros.items())


def _filas_modelos(r: Resultado) -> list[dict[str, Any]]:
    peso = {c["modelo"]: c["peso_pct"] for c in r["modelo"]["componentes"]}
    return [{**m, "orden": i, "peso_pct": peso.get(m["modelo"]), "hiperparametros": _config(m["hiperparametros"])}
            for i, m in enumerate(r["ranking"], 1)]


def _filas_hiperparametros(r: Resultado) -> list[dict[str, Any]]:
    def filas(origen: str, de: dict[str, Any], **extra: Any) -> list[dict[str, Any]]:
        return [{"origen": origen, "modelo": de["modelo"], "parametro": k, "valor": _texto(v),
                 "valor_numerico": _numero(v), **extra} for k, v in de["hiperparametros"].items()]

    fuera = [f for c in r["modelo"]["componentes"] for f in filas("componente", c, elegido=True)]
    fuera += [{"origen": "espacio", **e, "elegido": False} for e in r["busqueda"]["espacio"]]
    for e in r["busqueda"]["ensayos"]:
        fuera += filas("ensayo", e, ensayo=e["n"], wmape=e["wmape"], elegido=e["elegido"])
    return fuera


def _filas_variables(r: Resultado) -> list[dict[str, Any]]:
    x = r["explicacion"]
    usadas = [] if x is None else [
        {**v, "orden": i, "estado": "usada", "metodo": x["metodo"], "sobre": x["sobre"],
         "peso_en_el_modelo_pct": x["peso_en_el_modelo_pct"]} for i, v in enumerate(x["variables"], 1)]
    return usadas + [{**v, "orden": i, "estado": "excluida"}
                     for i, v in enumerate(r["variables_excluidas"], len(usadas) + 1)]


def _filas_correlaciones(r: Resultado) -> list[dict[str, Any]]:
    c, objetivo = r["correlaciones"], r["meta"]["columna_valor"]
    nombres = c["variables"]
    fuera = [{"tipo": "matriz", "orden_a": i, "variable_a": a, "orden_b": j, "variable_b": b, "correlacion": v}
             for i, (a, fila) in enumerate(zip(nombres, c["matriz"], strict=True), 1)
             for j, (b, v) in enumerate(zip(nombres, fila, strict=True), 1)]
    fuera += [{**x, "tipo": "objetivo", "orden_a": i, "variable_a": x["variable"], "variable_b": objetivo}
              for i, x in enumerate(c["con_objetivo"], 1)]
    fuera += [{"tipo": "autocorrelacion", "variable_a": objetivo, "variable_b": objetivo, "rezago": x["rezago"],
               "correlacion": x["valor"], "significativa": abs(x["valor"]) > c["banda_ruido"]}
              for x in c["autocorrelacion"]]
    return fuera


def _filas_validacion(r: Resultado) -> list[dict[str, Any]]:
    v = r["validacion"]
    fuera = []
    for tramo in ("seleccion", "holdout"):
        modelo, ingenuo = v[tramo], v[f"ingenuo_{tramo}"] or {}
        if modelo is not None:
            fuera.append({**modelo, "bloque": "resumen", "tramo": tramo, "wmape_ingenuo": ingenuo.get("wmape"),
                          "mase_ingenuo": ingenuo.get("mase")})
    fuera += [{**t, "bloque": "tramo"} for t in v["tramos"]]
    fuera += [{**c, "bloque": "corte"} for c in v["cortes"]]
    return fuera + [{**h, "bloque": "meses_adelante"} for h in v["por_horizonte"]]


def _filas_ficha(r: Resultado) -> list[dict[str, Any]]:
    m, c, s, h, meta = r["modelo"], r["calidad"], r["serie"], r["horizonte"], r["meta"]
    pares: list[tuple[str, Any]] = [
        ("titulo", meta["titulo"]), ("modelo_elegido", m["elegido"]), ("porque", m["porque"]),
        ("politica", m["politica"]), ("estable", m["estable"]), ("veredicto", c["texto"]), ("nivel", c["nivel"]),
        ("clase", c["clase"]), ("piso_ruido_pct", c["piso_ruido_pct"]), ("quiebre", c["quiebre"]),
        *r["kpis"].items(),
        *((f"{k}_{tramo}", (r["validacion"][tramo] or {}).get(k)) for tramo in ("seleccion", "holdout")
          for k in ("wmape", "mase", "sesgo", "r2", "n")),
        *((k, r["validacion"][k]) for k in ("brecha_pct", "skill_pct", "direccion_pct")),
        ("desde", s["desde"]), ("hasta", s["hasta"]), ("meses_disponibles", s["meses_disponibles"]),
        ("horizonte_meses", h["meses"]), ("horizonte_hasta", h["hasta"]), ("medido_hasta_meses", h["medido_hasta"]),
        *((k, meta[k]) for k in ("columna_tiempo", "columna_valor", "agregacion", "dimension", "explicativas",
                                 "profundidad", "semilla", "generado")),
        *((f"aviso_{i}", a["texto"]) for i, a in enumerate(r["avisos"], 1))]
    return [{"orden": i, "clave": k, "valor": None if v in (None, "", []) else _texto(v), "numero": _numero(v)}
            for i, (k, v) in enumerate(pares, 1)]


# ═══════════════════════════════════════════════════════════════════ Excel ════
AZUL_REAL, NARANJA = "#2A78D6", "#EB6834"          # se distinguen también con daltonismo
TINTA, GRIS_TEXTO, FONDO = "#1F2937", "#5B6472", "#F5F7FB"
#: Hasta acá el desvío de un mes va en verde; hasta el segundo, en ámbar; más allá, en rojo. En puntos.
DESVIO_BIEN, DESVIO_REVISAR = 5, 15
_FECHA = "[$-2C0A]mmm yyyy"                         # en castellano, sea cual sea el idioma de Excel
_SIGNO = '+0.0"%";-0.0"%";0.0"%"'
#: La grilla del resumen: cuatro tarjetas de tres columnas, separadas por una angosta.
GRILLA_RESUMEN = [12, 12, 11, 1.5] * 3 + [12, 12, 11]


@dataclass(frozen=True)
class _Col:
    """Una columna de un cuadro: su título, de dónde sale, cómo se escribe y cuántas columnas ocupa."""
    titulo: str
    campo: str
    formato: str = "cell"
    ocupa: int = 1


@dataclass
class _Libro:
    wb: Any
    f: dict[str, Any]
    r: Resultado
    t: dict[str, pd.DataFrame]
    aditiva: bool
    anchos: dict[str, Sequence[float]] = field(default_factory=dict)

    def hoja(self, nombre: str, titulo: str, bajada: str, anchos: Sequence[float], congelar: int = 1) -> Any:
        from .. import exporter as X
        ws = self.wb.add_worksheet(nombre)
        self.anchos[nombre] = anchos
        for j, ancho in enumerate(anchos):
            ws.set_column(j, j, ancho)
        X._title(ws, self.f, titulo, len(anchos))
        ws.write_string(1, 0, bajada, self.f["sub"])
        ws.freeze_panes(congelar, 0)
        ws.hide_gridlines(2)
        ws.set_landscape()
        ws.set_paper(9)
        ws.center_horizontally()
        ws.fit_to_pages(1, 0)
        return ws

    def alto(self, ws: Any, texto: str, desde: int, hasta: int) -> int:
        """Alto de fila para un texto que da la vuelta: Excel no lo calcula en celdas combinadas."""
        ancho = sum(self.anchos[ws.name][desde:hasta + 1])
        return 15 * sum(math.ceil(max(len(p), 1) / ancho) for p in texto.split("\n")) + 3


def _decimales(r: Resultado) -> int:
    """Un margen de 0,35 con formato de miles se vería como «0»; un conteo de visitas no lleva decimales."""
    reales = [h["real"] for h in r["historico"] if h["real"] is not None]
    mayor = max(map(abs, reales), default=0.0)
    if mayor >= 1000 or (mayor >= 10 and all(float(v).is_integer() for v in reales)):
        return 0
    return 1 if mayor >= 20 else 3


def _formatos(wb: Any, r: Resultado) -> dict[str, Any]:
    from .. import exporter as X
    f, borde = X._fmts(wb), {"border": 1, "border_color": "#D5DAE3", "valign": "vcenter"}
    d = _decimales(r)
    numero = "#,##0" + ("." + "0" * d if d else "")
    tarjeta = {"bg_color": FONDO, "align": "left", "indent": 1}
    f |= {"cell": wb.add_format({"indent": 1, **borde}),
          "wrap": wb.add_format({"text_wrap": True, "indent": 1, **borde}),
          "centro": wb.add_format({"align": "center", **borde}),
          "num": wb.add_format({"num_format": numero, **borde}), "int": wb.add_format({"num_format": "#,##0", **borde}),
          "pct": wb.add_format({"num_format": '0.0"%"', **borde}), "var": wb.add_format({"num_format": _SIGNO, **borde}),
          "dif": wb.add_format({"num_format": f"+{numero};-{numero};0", **borde}),
          "dec": wb.add_format({"num_format": "0.00", **borde}),
          "mes": wb.add_format({"num_format": _FECHA, "align": "left", "indent": 1, **borde}),
          "anio": wb.add_format({"num_format": "0", "align": "left", "indent": 1, "bold": True, **borde}),
          "fila": wb.add_format({"bold": True, "indent": 1, **borde}),
          "seccion": wb.add_format({"bold": True, "font_size": 12, "font_color": X.AZUL}),
          "nota": wb.add_format({"italic": True, "font_color": GRIS_TEXTO, "text_wrap": True, "valign": "top"}),
          "texto": wb.add_format({"text_wrap": True, "valign": "vcenter", "font_color": TINTA, "indent": 1}),
          "fuerte": wb.add_format({"bold": True, "text_wrap": True, "valign": "vcenter", "font_color": TINTA, "indent": 1}),
          "kpi_t": wb.add_format({"font_size": 9, "font_color": GRIS_TEXTO, "top": 5, "top_color": X.AZUL, **tarjeta}),
          "kpi_s": wb.add_format({"font_size": 9, "font_color": GRIS_TEXTO, **tarjeta})}
    for nivel, fondo in (("ok", X.VERDE), ("warn", X.AMBAR), ("bad", X.ROJO), ("grey", X.GRIS)):
        f[nivel] = wb.add_format({"bg_color": fondo, "align": "center", **borde})
    grande = {"bold": True, "font_size": 18, "font_color": X.AZUL, "valign": "vcenter", **tarjeta}
    f |= {"kpi_num": wb.add_format({"num_format": numero, **grande}),
          "kpi_pct": wb.add_format({"num_format": '0.0"%"', **grande}),
          "kpi_var": wb.add_format({"num_format": _SIGNO, **grande})}
    return f


def _poner(ws: Any, fila: int, col: int, v: Any, formato: Any) -> None:
    """Escribe con el tipo que corresponde. El texto va siempre como texto: un segmento que se llame
    «=1+1» no puede terminar siendo una fórmula, y lo que falta queda en blanco."""
    if v is None or v is pd.NaT or v is pd.NA or (isinstance(v, float) and not math.isfinite(v)):
        ws.write_blank(fila, col, None, formato)
    elif isinstance(v, bool):
        ws.write_string(fila, col, "Sí" if v else "No", formato)
    elif isinstance(v, pd.Timestamp):
        ws.write_datetime(fila, col, v.to_pydatetime(), formato)
    elif isinstance(v, str):
        ws.write_string(fila, col, v, formato)
    else:
        ws.write_number(fila, col, float(v), formato)


def _combinar(ws: Any, fila: int, desde: int, hasta: int, v: Any, formato: Any) -> None:
    if hasta > desde:
        ws.merge_range(fila, desde, fila, hasta, "", formato)
    _poner(ws, fila, desde, v, formato)


def _cuadro(h: _Libro, ws: Any, fila: int, columnas: Sequence[_Col], filas: Iterable[dict[str, Any]],
            filtro: bool = False) -> int:
    """Escribe un cuadro y devuelve la primera fila libre."""
    desde = [sum(c.ocupa for c in columnas[:i]) for i in range(len(columnas))]
    for j, c in zip(desde, columnas, strict=True):
        _combinar(ws, fila, j, j + c.ocupa - 1, c.titulo, h.f["head"])
    ws.set_row(fila, 30)
    n = fila
    for n, x in enumerate(filas, fila + 1):
        alto = 15
        for j, c in zip(desde, columnas, strict=True):
            v = x.get(c.campo)
            _combinar(ws, n, j, j + c.ocupa - 1, v, h.f[c.formato])
            if c.formato == "wrap" and isinstance(v, str):
                alto = max(alto, h.alto(ws, v, j, j + c.ocupa - 1))
        if alto > 18:
            ws.set_row(n, alto)
    if filtro and n > fila:
        ws.autofilter(fila, 0, n, desde[-1] + columnas[-1].ocupa - 1)
    return n + 1


def _parrafo(h: _Libro, ws: Any, fila: int, texto: str, formato: str = "texto", desde: int = 0, hasta: int = 7) -> int:
    _combinar(ws, fila, desde, hasta, texto, h.f[formato])
    ws.set_row(fila, h.alto(ws, texto, desde, hasta))
    return fila + 1


def _seccion(h: _Libro, ws: Any, fila: int, texto: str) -> int:
    ws.write_string(fila, 0, texto, h.f["seccion"])
    ws.set_row(fila, 22)
    return fila + 1


def _filas(df: pd.DataFrame) -> list[dict[str, Any]]:
    """Las filas con tipos de Python: `Int64` y `boolean` de pandas no los entiende xlsxwriter."""
    return df.astype(object).where(df.notna(), None).to_dict("records")


def _mes(periodo: str) -> str:
    return f"{_MESES[int(periodo[5:7]) - 1]} {periodo[:4]}"


def _del_total(h: _Libro, tipo: str) -> list[dict[str, Any]]:
    m = h.t["pronostico_mensual"]
    return _filas(m[m["es_total"] & (m["tipo"] == tipo)])


def a_excel(resultado: Resultado, ruta: str | Path) -> Path:
    """El informe en Excel, para abrir y mostrar. Devuelve la ruta escrita."""
    import xlsxwriter

    from .. import exporter as X

    destino = Path(ruta).expanduser()
    destino.parent.mkdir(parents=True, exist_ok=True)
    wb = xlsxwriter.Workbook(str(destino), {"strings_to_formulas": False, "strings_to_urls": False,
                                            "strings_to_numbers": False})
    h = _Libro(wb, _formatos(wb, resultado), resultado, tablas(resultado),
               resultado["meta"]["agregacion"] in ADITIVAS)
    hojas: list[Callable[[_Libro], None]] = [
        _hoja_resumen, _hoja_comparacion, _hoja_futuro, _hoja_anual, _hoja_modelo, _hoja_variables, _hoja_segmentos,
        _hoja_metodologia, _hoja_grafico]
    for hoja in hojas:
        hoja(h)
    X._marca_de_agua(wb, h.f)
    wb.close()
    return destino


# ── Resumen ─────────────────────────────────────────────────────────────────
def _kpis(h: _Libro) -> list[tuple[str, Any, str, str]]:
    """Rótulo, valor, formato y la línea de abajo de cada tarjeta."""
    k = h.r["kpis"]
    junta = "" if h.aditiva else " (promedio)"
    donde = "en los meses ciegos" if h.r["validacion"]["holdout"] else "en la selección (no hubo meses ciegos)"

    def contra(clave: str, base: str) -> str:
        v = k[clave]
        return "" if v is None else f"{'+' if v > 0 else ''}{_texto(float(round(v, 1)))} % contra {base}"

    return [
        (f"Últimos 12 meses{junta}", k["ultimos_12"], "kpi_num", contra("ultimos_12_var_pct", "los 12 anteriores")),
        (f"Próximos 12 meses{junta}", k["proximos_12"], "kpi_num", contra("proximos_12_var_pct", "los últimos 12")),
        (f"Cierre {k['cierre_anio_etiqueta']}{junta}", k["cierre_anio"], "kpi_num",
         contra("cierre_anio_var_pct", "el año anterior")),
        (f"Año {k['proximo_anio_etiqueta']}{junta}", k["proximo_anio"], "kpi_num",
         contra("proximo_anio_var_pct", "el año anterior")),
        ("Precisión", k["precision_pct"], "kpi_pct", f"100 menos el error (WMAPE) {donde}"),
        ("Mejora contra repetir el año anterior", k["mejora_vs_ingenuo_pct"], "kpi_pct", "cuánto menos se equivoca"),
        ("Sesgo", k["sesgo_pct"], "kpi_var", "positivo: proyecta de más"),
        ("Meses dentro de la banda", k["cobertura_banda_pct"], "kpi_pct",
         f"la banda busca contener el {_texto(k['banda_nivel_pct'])} %")]


def _tarjetas(h: _Libro, ws: Any, fila: int) -> int:
    for i, (rotulo, valor, formato, abajo) in enumerate(_kpis(h)):
        f0, c0 = fila + (i // 4) * 4, (i % 4) * 4
        for salto, v, fmt in ((0, rotulo, "kpi_t"), (1, valor, formato),
                              (2, abajo if valor is not None else "No se pudo calcular con esta historia", "kpi_s")):
            _combinar(ws, f0 + salto, c0, c0 + 2, v, h.f[fmt])
        ws.set_row(f0 + 1, 28)
        ws.set_row(f0 + 3, 8)
    return fila + 8


def _hoja_resumen(h: _Libro) -> None:
    r, s, hz = h.r, h.r["serie"], h.r["horizonte"]
    recorte = f"; se muestran los últimos {s['meses_mostrados']}" if s["meses_mostrados"] < s["meses_disponibles"] else ""
    ws = h.hoja("Resumen", f"PRONÓSTICO — {r['meta']['titulo'] or r['meta']['columna_valor']}",
                f"Datos de {_mes(s['desde'])} a {_mes(s['hasta'])} ({s['meses_disponibles']} meses{recorte}). Proyección de "
                f"{hz['meses']} meses, hasta {_mes(hz['hasta'])}. Generado el {r['meta']['generado'][:10]}.",
                GRILLA_RESUMEN)
    ws.fit_to_pages(1, 1)
    from .. import exporter as X
    ultima = len(GRILLA_RESUMEN) - 1

    def renglon(fila: int, nivel: str, texto: str, formato: str = "texto") -> int:
        siguiente = _parrafo(h, ws, fila, texto, formato, desde=1, hasta=ultima)
        estado = _SEMAFORO[nivel]
        ws.write_string(fila, 0, estado, X._sem(h.f, estado))
        return siguiente

    fila = renglon(3, r["calidad"]["nivel"], r["calidad"]["texto"], "fuerte")
    ws.write_string(fila, 0, "Modelo", h.f["fuerte"])
    fila = _parrafo(h, ws, fila, f"{r['modelo']['elegido']}. {r['modelo']['porque']}", desde=1, hasta=ultima)
    fila = _tarjetas(h, ws, fila + 1)
    ws.insert_chart(fila, 0, _grafico_principal(h), {"object_position": 1, "description": (
        "Línea mensual con lo real, lo que se habría proyectado antes de cada mes y los meses futuros con su banda")})
    fila += 21
    if r["avisos"]:
        fila = _seccion(h, ws, fila, "Para tener en cuenta")
        for a in r["avisos"]:
            fila = renglon(fila, a["nivel"], a["texto"])


def _hoja_grafico(h: _Libro) -> None:
    """Los datos del gráfico, en una hoja oculta: una sola escala de meses para la historia y el futuro."""
    ws = h.wb.add_worksheet(HOJA_GRAFICO)
    ws.hide()
    ws.freeze_panes(1, 0)
    ws.set_column(0, 5 + len(h.r["segmentos"]), 16)
    nombres = [n for n, _ in _segmentos(h.r)]
    for j, t in enumerate(["Mes", "Real", "Proyectado antes de cada mes", "Futuro", "Piso de la banda",
                           "Ancho de la banda", *nombres]):
        ws.write_string(0, j, t, h.f["head"])
    m = h.t["pronostico_mensual"]
    por_segmento = m[~m["es_total"]].pivot(index="periodo", columns="segmento", values="valor") if nombres else None
    ultimo = _ultimo_real(h.r)
    for i, x in enumerate([*h.r["historico"], *h.r["futuro"]], 1):
        futuro = "valor" in x
        # La banda es un área apilada: donde no hay, va pegada a la línea y sin ancho, así no cae a cero.
        # El futuro arranca en el último real para que las dos líneas se toquen.
        fila = ([None, None, x["valor"], x["inferior"], x["superior"] - x["inferior"]] if futuro else
                [x["real"], x["proyectado"], x["real"] if x is ultimo else None,
                 x["real"] if x["real"] is not None else ultimo["real"] if ultimo else None, 0.0])
        mes = pd.Timestamp(x["periodo"])
        _poner(ws, i, 0, mes, h.f["mes"])
        for j, v in enumerate(fila, 1):
            _poner(ws, i, j, v, h.f["num"])
        if por_segmento is not None and mes in por_segmento.index:
            for j, n in enumerate(nombres, 6):
                _poner(ws, i, j, _limpio(por_segmento.at[mes, n]), h.f["num"])


def _limpio(v: Any) -> Any:
    return None if pd.isna(v) else v


def _ultimo_real(r: Resultado) -> dict[str, Any] | None:
    return next((x for x in reversed(r["historico"]) if x["real"] is not None), None)


def _piso_del_eje(r: Resultado) -> float | None:
    """Desde dónde arranca el eje. Sólo se corta el cero cuando la serie vive lejos de él."""
    v = [x[k] for x in r["historico"] for k in ("real", "proyectado") if x[k] is not None]
    v += [x[k] for x in r["futuro"] for k in ("inferior", "superior")]
    menor, mayor = min(v), max(v)
    if menor <= 0 or menor < 0.35 * mayor:
        return None
    paso = 10 ** math.floor(math.log10(mayor - menor or mayor))
    return max(0.0, math.floor((menor - 0.1 * (mayor - menor)) / paso) * paso)


def _grafico_principal(h: _Libro) -> Any:
    n = len(h.r["historico"]) + len(h.r["futuro"])

    def serie(col: int, **estilo: Any) -> dict[str, Any]:
        return {"name": [HOJA_GRAFICO, 0, col], "categories": [HOJA_GRAFICO, 1, 0, n, 0],
                "values": [HOJA_GRAFICO, 1, col, n, col], **estilo}

    banda = h.wb.add_chart({"type": "area", "subtype": "stacked"})
    banda.add_series(serie(4, fill={"none": True}, border={"none": True}))
    banda.add_series(serie(5, name=f"Banda del {_texto(h.r['kpis']['banda_nivel_pct'])} %",
                           fill={"color": NARANJA, "transparency": 78}, border={"none": True}))
    lineas = h.wb.add_chart({"type": "line"})
    lineas.add_series(serie(1, line={"color": AZUL_REAL, "width": 2.25}))
    lineas.add_series(serie(2, line={"color": NARANJA, "width": 1.25, "dash_type": "dash"}))
    lineas.add_series(serie(3, line={"color": NARANJA, "width": 2.25}))
    banda.combine(lineas)
    piso = _piso_del_eje(h.r)
    banda.set_title({"name": f"{h.r['meta']['columna_valor']}: lo real contra lo proyectado, y lo que viene",
                     "name_font": {"size": 12, "color": TINTA, "bold": True}, "overlay": False})
    banda.set_x_axis({"date_axis": True, "num_format": "[$-2C0A]mmm yy", "major_unit": 6, "major_unit_type": "months",
                      "num_font": {"color": GRIS_TEXTO, "size": 9}, "line": {"color": "#C9CFDA"}, "label_position": "low"})
    banda.set_y_axis({"num_format": h.f["kpi_num"].num_format, "major_gridlines": {"visible": True, "line": {
        "color": "#E7EAF0", "width": 0.75}}, "num_font": {"color": GRIS_TEXTO, "size": 9}, "line": {"none": True},
        **({} if piso is None else {"min": piso})})
    banda.set_legend({"position": "bottom", "delete_series": [0], "font": {"color": TINTA, "size": 9}})
    banda.set_size({"width": 1088, "height": 400})
    banda.show_hidden_data()
    return banda


# ── hojas de detalle ────────────────────────────────────────────────────────
def _hoja_comparacion(h: _Libro) -> None:
    ws = h.hoja("Real vs proyectado", "REAL CONTRA PROYECTADO — mes a mes",
                "«Proyectado» es lo que el programa habría dicho antes de que pasara el mes, no un ajuste posterior. "
                f"Diferencia: verde hasta {DESVIO_BIEN} %, ámbar hasta {DESVIO_REVISAR} %, rojo más allá.",
                [13, 14, 14, 14, 14, 14, 14, 14, 16, 14, 24, 28], congelar=4)

    def dentro(x: dict[str, Any]) -> bool | None:
        if x["real"] is None or x["inferior"] is None or x["superior"] is None:
            return None
        return x["inferior"] <= x["real"] <= x["superior"]

    filas = [{**x, "dentro": dentro(x), "ventana": _TRAMOS.get(x["tramo"], x["tramo"]),
              "nota": "Mes corregido para entrenar" if x["corregido"] else "Sin dato real" if x["real"] is None else None}
             for x in _del_total(h, "real")]
    fin = _cuadro(h, ws, 3, [
        _Col("Mes", "periodo", "mes"), _Col("Real", "real", "num"), _Col("Proyectado", "proyectado", "num"),
        _Col("Diferencia", "desvio", "dif"), _Col("Diferencia %", "desvio_pct", "var"), _Col("Mínimo", "inferior", "num"),
        _Col("Máximo", "superior", "num"), _Col("¿Cayó en la banda?", "dentro", "centro"),
        _Col("Proyectado un año antes", "proyectado_un_anio_antes", "num"),
        _Col("Meses de anticipación", "meses_antes", "int"), _Col("Ventana", "ventana"),
        _Col("Observación", "nota")], filas, filtro=True)
    rango = (4, 4, fin - 1, 4)
    ws.conditional_format(*rango, {"type": "blanks", "stop_if_true": True, "format": None})
    for tope, formato in ((DESVIO_BIEN, "ok"), (DESVIO_REVISAR, "warn")):
        ws.conditional_format(*rango, {"type": "cell", "criteria": "between", "minimum": -tope, "maximum": tope,
                                       "stop_if_true": True, "format": _solo_fondo(h, formato)})
    ws.conditional_format(*rango, {"type": "no_blanks", "format": _solo_fondo(h, "bad")})
    ws.repeat_rows(3)


def _solo_fondo(h: _Libro, cual: str) -> Any:
    clave = f"fondo_{cual}"
    if clave not in h.f:
        from .. import exporter as X
        h.f[clave] = h.wb.add_format({"bg_color": {"ok": X.VERDE, "warn": X.AMBAR, "bad": X.ROJO}[cual]})
    return h.f[clave]


def _hoja_futuro(h: _Libro) -> None:
    medido, nivel = h.r["horizonte"]["medido_hasta"], _texto(h.r["kpis"]["banda_nivel_pct"])
    respaldo = ("El error se pudo medir a todas estas distancias." if medido >= len(h.r["futuro"]) else
                f"Hasta {medido} meses adelante el error se midió con la historia; más lejos es extrapolación.")
    ws = h.hoja("Futuro", f"LO QUE VIENE — {len(h.r['futuro'])} meses hasta {_mes(h.r['horizonte']['hasta'])}",
                f"Mínimo y máximo: banda del {nivel} %. {respaldo} Desde el mes 13, el año anterior también es proyectado.",
                [13, 16, 16, 16, 20, 16, 18], congelar=4)
    filas = [{**x, "respaldo": {"medido": "Medido", "extrapolado": "Extrapolado"}[x["respaldo"]]}
             for x in _del_total(h, "proyectado")]
    fin = _cuadro(h, ws, 3, [
        _Col("Mes", "periodo", "mes"), _Col("Proyectado", "proyectado", "num"), _Col("Mínimo", "inferior", "num"),
        _Col("Máximo", "superior", "num"), _Col("Mismo mes del año anterior", "mismo_mes_anio_anterior", "num"),
        _Col("Variación %", "variacion_pct", "var"), _Col("Respaldo", "respaldo")], filas, filtro=True)
    ws.conditional_format(4, 6, fin - 1, 6, {"type": "cell", "criteria": "==", "value": '"Extrapolado"',
                                             "format": _solo_fondo(h, "warn")})
    ws.repeat_rows(3)


def _hoja_anual(h: _Libro) -> None:
    total = "Total" if h.aditiva else "Valor del año"
    ws = h.hoja("Por año", "POR AÑO — lo real más lo que falta proyectar",
                "Un año incompleto no se compara con uno entero: mirá la columna «Meses reales»." + (
                    "" if h.t["pronostico_anual"]["en_mensual"].all() else
                    " El primer año incluye meses anteriores a los que se listan en «Real vs proyectado»."),
                [13, 16, 16, 16, 14, 16, 16, 13, 13, 13], congelar=4)
    filas = _filas(h.t["pronostico_anual"])
    fin = _cuadro(h, ws, 3, [
        _Col("Año", "anio", "anio"), _Col("Real", "real", "num"), _Col("Proyectado", "proyectado", "num"),
        _Col(total, "total", "num"), _Col("Variación %", "variacion_pct", "var"), _Col("Mínimo", "inferior", "num"),
        _Col("Máximo", "superior", "num"), _Col("Meses reales", "meses_reales", "int"),
        _Col("Meses proyectados", "meses_proyectados", "int"), _Col("Año completo", "completo", "centro")], filas, filtro=True)
    g = h.wb.add_chart({"type": "column", "subtype": "stacked"})
    # Un promedio no se apila: ahí va una sola barra con el valor del año.
    barras = ((1, AZUL_REAL), (2, NARANJA)) if h.aditiva else ((3, AZUL_REAL),)
    for col, color in barras:
        g.add_series({"name": [ws.name, 3, col], "categories": [ws.name, 4, 0, fin - 1, 0],
                      "values": [ws.name, 4, col, fin - 1, col], "fill": {"color": color}, "border": {"color": "#FFFFFF"},
                      "gap": 60})
    g.set_title({"name": f"{h.r['meta']['columna_valor']} por año", "name_font": {"size": 12, "color": TINTA}})
    g.set_x_axis({"num_font": {"color": GRIS_TEXTO}, "line": {"color": "#C9CFDA"}, "label_position": "low"})
    g.set_y_axis({"num_format": h.f["kpi_num"].num_format, "num_font": {"color": GRIS_TEXTO, "size": 9},
                  "line": {"none": True}, "major_gridlines": {"visible": True, "line": {"color": "#E7EAF0", "width": 0.75}}})
    g.set_legend({"position": "bottom"} if h.aditiva else {"none": True})
    g.set_size({"width": 900, "height": 340})
    ws.insert_chart(fin + 1, 0, g, {"description": "Barras por año: lo real y lo que falta proyectar"})


def _hoja_modelo(h: _Libro) -> None:
    r, m = h.r, h.r["modelo"]
    ws = h.hoja("Modelo elegido", f"MODELO ELEGIDO — {m['elegido']}",
                "WMAPE: error total sobre el total real; menos es mejor. MASE: debajo de 1 le gana a la referencia.",
                [46, 23, 13, 13, 13, 13, 13, 15, 42])
    fila = _seccion(h, ws, 3, "Por qué éste")
    fila = _parrafo(h, ws, fila, m["porque"])
    fila = _parrafo(h, ws, fila, f"Cómo se arma: {m['politica']}. " + (
        "La elección es estable." if m["estable"] else
        "La elección no es estable: con otros meses podría ganar otro modelo. Mirá la banda tanto como la línea."))
    fila = _seccion(h, ws, fila + 1, "De qué está hecho")
    inicio = fila + 1
    fila = _cuadro(h, ws, fila, [_Col("Componente", "modelo"), _Col("Peso %", "peso_pct", "pct"),
                                 _Col("Hiperparámetros elegidos", "hp", "wrap", 7)],
                   [{**c, "hp": _config(c["hiperparametros"]) or "Sin hiperparámetros"} for c in m["componentes"]])
    _barras(ws, inicio, 1, fila - 1, NARANJA)
    fila = _seccion(h, ws, fila + 1, "Todos los que compitieron")
    fila = _cuadro(h, ws, fila, [
        _Col("Modelo probado", "modelo"), _Col("Estado", "estado"), _Col("WMAPE selección", "seleccion_wmape", "pct"),
        _Col("WMAPE meses ciegos", "holdout_wmape", "pct"), _Col("MASE selección", "seleccion_mase", "dec"),
        _Col("MASE meses ciegos", "holdout_mase", "dec"), _Col("Sesgo", "sesgo", "var"),
        _Col("Configuraciones", "configuraciones", "int"), _Col("Motivo", "motivo", "wrap")],
        [{**x, "estado": _ESTADOS[x["estado"]]} for x in r["ranking"]], filtro=True)
    b = r["busqueda"]
    fila = _seccion(h, ws, fila + 1, "Ajuste automático de hiperparámetros")
    fila = _parrafo(h, ws, fila, f"Se probaron {b['probadas']} configuraciones, con la semilla {b['semilla']}.")
    if b["espacio"]:
        fila = _cuadro(h, ws, fila, [_Col("Modelo ajustado", "modelo"), _Col("Hiperparámetro", "parametro"),
                                     _Col("Valores que se exploraron", "valores", "wrap", 7)], b["espacio"]) + 1
    if b["ensayos"]:
        ensayos = sorted(b["ensayos"], key=lambda e: (e["modelo"], e["wmape"] is None, e["wmape"] or 0))
        _cuadro(h, ws, fila, [_Col("Ensayo de", "modelo"), _Col("Número", "n", "centro"), _Col("WMAPE", "wmape", "pct"),
                              _Col("Elegido", "elegido", "centro"), _Col("Configuración", "hp", "wrap", 5)],
                [{**e, "hp": _config(e["hiperparametros"])} for e in ensayos])


def _barras(ws: Any, desde: int, col: int, hasta: int, color: str) -> None:
    if hasta >= desde:
        ws.conditional_format(desde, col, hasta, col, {
            "type": "data_bar", "bar_color": color, "bar_solid": True, "min_type": "num", "min_value": 0,
            "max_type": "num", "max_value": 100})


def _escala(ws: Any, f0: int, c0: int, f1: int, c1: int) -> None:
    """Escala divergente de −1 a 1 con el cero en neutro."""
    if f1 >= f0 and c1 >= c0:
        ws.conditional_format(f0, c0, f1, c1, {
            "type": "3_color_scale", "min_type": "num", "mid_type": "num", "max_type": "num", "min_value": -1,
            "mid_value": 0, "max_value": 1, "min_color": "#F19A78", "mid_color": "#F7F7F8", "max_color": "#7FB0EA"})


def _hoja_variables(h: _Libro) -> None:
    r = h.r
    ws = h.hoja("Variables", "QUÉ EXPLICA LA PROYECCIÓN",
                "Importancia no es causa: dice en qué se apoyó el modelo, no qué hay que mover para cambiar el resultado.",
                [36, *[13] * max(9, len(r["correlaciones"]["variables"]))])
    fila = _cuadro_shap(h, ws, 3)
    fila = _cuadro_adelantos(h, ws, fila)
    fila = _matriz(h, ws, fila)
    if r["variables_excluidas"]:
        fila = _seccion(h, ws, fila + 1, "Variables que se dejaron afuera")
        _cuadro(h, ws, fila, [_Col("Variable excluida", "variable"), _Col("Motivo", "motivo", "wrap", 9)],
                r["variables_excluidas"])


def _cuadro_shap(h: _Libro, ws: Any, fila: int) -> int:
    x = h.r["explicacion"]
    fila = _seccion(h, ws, fila, "En qué se apoya el modelo (SHAP)")
    if x is None:
        return _parrafo(h, ws, fila, "Este resultado no trae explicación por variables: el modelo elegido se apoya sólo "
                                     "en la propia serie, o no se pudo calcular.", "nota")
    peso = x["peso_en_el_modelo_pct"]
    fila = _parrafo(h, ws, fila, f"{x['metodo']} sobre «{x['sobre']}», que " + (
        f"pesa {_texto(peso)} % en el modelo elegido." if peso > 0 else
        "no forma parte del modelo elegido. Muestra qué anticipa a esta serie según ese método, no por qué ganó el otro."),
        "nota")
    inicio = fila + 1
    sentido = {"sube": "Empuja hacia arriba", "baja": "Empuja hacia abajo", "mixta": "Depende del valor"}
    fila = _cuadro(h, ws, fila, [
        _Col("Variable", "variable"), _Col("Importancia %", "importancia_pct", "pct", 2),
        _Col("Cuando es alta", "sentido", "cell", 2), _Col("Correlación", "correlacion", "dec"),
        _Col("Qué es", "que_es", "wrap", 4)], [{**v, "sentido": sentido[v["direccion"]]} for v in x["variables"]])
    _barras(ws, inicio, 1, fila - 1, AZUL_REAL)
    _escala(ws, inicio, 5, fila - 1, 5)
    return fila


def _cuadro_adelantos(h: _Libro, ws: Any, fila: int) -> int:
    con_objetivo = h.r["correlaciones"]["con_objetivo"]
    if not con_objetivo:
        return fila
    fila = _seccion(h, ws, fila + 1, f"Cuándo se adelanta cada variable a «{h.r['meta']['columna_valor']}»")
    inicio = fila + 1
    fila = _cuadro(h, ws, fila, [
        _Col("Variable explicativa", "variable"), _Col("Meses antes", "rezago", "int"),
        _Col("Correlación", "correlacion", "dec"), _Col("Meses comparados", "n", "int"),
        _Col("Supera el ruido", "significativa", "centro")], con_objetivo)
    _escala(ws, inicio, 2, fila - 1, 2)
    return fila


def _matriz(h: _Libro, ws: Any, fila: int) -> int:
    nombres = h.r["correlaciones"]["variables"]
    if not nombres:
        return fila
    fila = _seccion(h, ws, fila + 1, "Cuadro de correlaciones (azul: van juntas; naranja: van al revés)")
    ws.set_row(fila, 48)
    for j, nombre in enumerate(["", *nombres]):
        ws.write_string(fila, j, nombre, h.f["head"])
    for i, (nombre, valores) in enumerate(zip(nombres, h.r["correlaciones"]["matriz"], strict=True), fila + 1):
        ws.write_string(i, 0, nombre, h.f["fila"])
        for j, v in enumerate(valores, 1):
            _poner(ws, i, j, v, h.f["dec"])
    _escala(ws, fila + 1, 1, fila + len(nombres), len(nombres))
    return fila + len(nombres) + 1


def _hoja_segmentos(h: _Libro) -> None:
    dimension, junta = h.r["meta"]["dimension"], "" if h.aditiva else " (promedio)"
    ws = h.hoja("Segmentos", f"POR SEGMENTO — {dimension or 'sin dimensión'}",
                "Cada segmento elige su propio modelo. El error y la confianza se miden por separado: suelen ser peores que "
                "los del total.",
                [30, 24, 16, 16, 13, 15, 13, 16, 18, 46, *[13] * max(0, len(h.r["segmentos"]) - 9)], congelar=4)
    if not h.r["segmentos"]:
        _parrafo(h, ws, 3, "Este pronóstico se hizo sin dimensión: hay un solo total. Elegí una (país, producto, canal) "
                           "para ver cada segmento.", "nota")
        return
    filas = _filas(h.t["pronostico_segmentos"])
    fin = _cuadro(h, ws, 3, [
        _Col("Segmento", "segmento"), _Col("Evolución (con el futuro)", "_"),
        _Col(f"Últimos 12 meses{junta}", "ultimos_12", "num"), _Col(f"Próximos 12 meses{junta}", "proximos_12", "num"),
        _Col("Variación %", "variacion_pct", "var"), _Col("Participación %", "participacion_pct", "pct"),
        _Col("Error (WMAPE)", "wmape", "pct"), _Col("Mejora contra repetir", "skill_pct", "pct"),
        _Col("Confianza", "clase"), _Col("Modelo", "modelo", "wrap")], filas, filtro=True)
    n = len(h.r["historico"]) + len(h.r["futuro"])
    colores = {"ALTA": "ok", "MEDIA": "warn", "BAJA": "bad", "NO_PROYECTABLE": "grey"}
    for i, x in enumerate(filas):
        ws.set_row(4 + i, max(24, h.alto(ws, x["modelo"], 9, 9)))
        ws.add_sparkline(4 + i, 1, {"range": f"'{HOJA_GRAFICO}'!{_letra(6 + i)}2:{_letra(6 + i)}{n + 1}",
                                    "series_color": AZUL_REAL, "last_point": True, "last_color": NARANJA,
                                    "show_hidden": True})
        ws.write_string(4 + i, 8, x["clase"].replace("_", " "), h.f[colores[x["clase"]]])
    _barras(ws, 4, 5, fin - 1, AZUL_REAL)
    fila = _seccion(h, ws, fin + 1, "Lo proyectado, mes a mes")
    m = h.t["pronostico_mensual"]
    futuro = m[~m["es_total"] & (m["tipo"] == "proyectado")]
    nombres = [n for n, _ in _segmentos(h.r)]
    ancho = futuro.pivot(index="periodo", columns="segmento", values="proyectado").reindex(columns=nombres).reset_index()
    # Los segmentos viajan por posición: su nombre podría ser «periodo».
    ancho.columns = ["periodo", *map(str, range(len(nombres)))]
    _cuadro(h, ws, fila, [_Col("Mes", "periodo", "mes"), *(_Col(n, str(i), "num") for i, n in enumerate(nombres))],
            _filas(ancho))


def _letra(col: int) -> str:
    from xlsxwriter.utility import xl_col_to_name
    return xl_col_to_name(col, col_abs=False)


# ── Metodología ─────────────────────────────────────────────────────────────
def _como_se_midio(r: Resultado) -> list[tuple[str, str]]:
    v, meta = r["validacion"], r["meta"]
    junta = {"sum": "sumando", "count": "contando filas", "avg": "promediando"}.get(meta["agregacion"], meta["agregacion"])
    fuera = [("Qué se proyectó", f"«{meta['columna_valor']}» por mes ({junta}), con la fecha «{meta['columna_tiempo']}»"
              + (f", y por «{meta['dimension']}»" if meta["dimension"] else "") + "."),
             ("Historia", f"{r['serie']['meses_disponibles']} meses, de {_mes(r['serie']['desde'])} a "
                          f"{_mes(r['serie']['hasta'])}. Se muestran los últimos {r['serie']['meses_mostrados']}."),
             ("Ventanas", " ".join(f"{_TRAMOS[t['tramo']]}: de {_mes(t['desde'])} a {_mes(t['hasta'])}."
                                   for t in v["tramos"]))]
    if v["cortes"]:
        fuera.append(("Prueba hacia atrás", f"Se repitió la proyección parado en {len({c['corte'] for c in v['cortes']})} meses distintos del "
                                            "pasado, usando sólo lo que se sabía hasta ese momento."))
    fuera.append(("Meses ciegos", (
        f"El error que se informa sale de {v['holdout']['n']} comparaciones en meses que no se usaron para elegir "
        "nada.") if v["holdout"] else
        "No hubo meses ciegos: con esta historia no alcanzó para apartarlos. El error que se muestra es el de la ventana "
        "con la que se eligió el modelo y suele ser optimista."))
    fuera.append(("Cómo se repite", f"Semilla {meta['semilla']}, profundidad «{meta['profundidad']}», "
                                    f"{_texto(float(meta['segundos']))} segundos. Generado el {meta['generado'][:16]}."))
    return fuera


def _metricas(r: Resultado) -> list[dict[str, Any]]:
    """Las métricas que este resultado trae, con lo que quieren decir. Una vacía no se define: no está."""
    v, k = r["validacion"], r["kpis"]
    ciego, sel = v["holdout"] or {}, v["seleccion"]
    ing, ing_sel = v["ingenuo_holdout"] or {}, v["ingenuo_seleccion"]
    nivel = _texto(k["banda_nivel_pct"])
    filas = [
        ("WMAPE", sel["wmape"], ciego.get("wmape"), "pct",
         "Suma de las diferencias, sin signo, sobre la suma de lo real. 5 % quiere decir que de cada 100 se erraron 5."),
        ("WMAPE de repetir el año anterior", ing_sel["wmape"], ing.get("wmape"), "pct",
         "Lo que erra la referencia más simple. Un modelo que no le gana no aporta."),
        ("MASE", sel["mase"], ciego.get("mase"), "dec",
         "El error del modelo medido en unidades del error de una referencia ingenua. Debajo de 1, el modelo aporta."),
        ("Sesgo", sel["sesgo"], ciego.get("sesgo"), "var",
         "Suma de las diferencias con su signo, sobre lo real. Positivo: proyecta de más; negativo: de menos."),
        ("R²", sel["r2"], ciego.get("r2"), "dec",
         "Qué parte de los sube y baja de la serie sigue el modelo. 1 es toda; 0, lo mismo que decir siempre el promedio."),
        ("Mejora contra repetir el año anterior", None, v["skill_pct"], "pct",
         "Cuánto menos se equivoca que esa referencia."),
        ("Brecha entre ventanas", None, v["brecha_pct"], "var",
         "Cuánto creció el error al pasar de la selección a los meses ciegos. Grande: el modelo se acomodó a la selección."),
        ("Acierto de dirección", None, v["direccion_pct"], "pct", "En qué parte de los meses acertó si subía o bajaba."),
        ("Meses dentro de la banda", None, k["cobertura_banda_pct"], "pct",
         f"La banda está armada para contener el {nivel} % de los meses. Muy por debajo: es angosta y hay que ampliarla."),
        ("Piso de ruido", None, r["calidad"]["piso_ruido_pct"], "pct",
         "La parte de la serie que ningún modelo puede anticipar: no tiene sentido pedir menos error que esto.")]
    return [{"nombre": n, "seleccion": s, "ciego": c, "formato": f, "texto": t}
            for n, s, c, f, t in filas if s is not None or c is not None]


def _limites(r: Resultado) -> list[dict[str, Any]]:
    h, c, avisos = r["horizonte"], r["calidad"], r["avisos"]
    dicho = " ".join(a["texto"] for a in avisos)               # el motor ya puede haberlo avisado: una sola vez alcanza
    lejos = sum(f["respaldo"] == "extrapolado" for f in r["futuro"])
    fuera = [{"nivel": _SEMAFORO[c["nivel"]], "texto": f"Confianza {c['clase'].replace('_', ' ').lower()}. {c['texto']}"}]
    if c["quiebre"] and c["quiebre"] not in dicho:
        fuera.append({"nivel": "REVISAR", "texto": f"Cambio de comportamiento en la serie: {c['quiebre']}"})
    if lejos and "extrapolación" not in dicho:
        fuera.append({"nivel": "REVISAR", "texto": f"{lejos} de los {h['meses']} meses proyectados están más lejos de lo "
                                                   f"que se pudo medir ({h['medido_hasta']} meses): son extrapolación."})
    fuera += [{"nivel": _SEMAFORO[a["nivel"]], "texto": a["texto"]} for a in avisos]
    return fuera + [{"nivel": "INFO", "texto": "La proyección supone que lo que movió la serie hasta ahora la sigue "
                                               "moviendo igual. No conoce decisiones, precios ni eventos que no estén en los datos."}]


def _hoja_metodologia(h: _Libro) -> None:
    from .. import exporter as X
    ws = h.hoja("Metodología", "CÓMO SE HIZO Y HASTA DÓNDE SIRVE",
                "Todo lo que sigue sale del resultado de esta corrida.", [38, 16, 16, 16, 16, 16, 16, 16])
    fila = _seccion(h, ws, 3, "Cómo se midió")
    fila = _cuadro(h, ws, fila, [_Col("Paso", "paso", "wrap"), _Col("Detalle", "detalle", "wrap", 7)],
                   [{"paso": a, "detalle": b} for a, b in _como_se_midio(h.r)])
    fila = _seccion(h, ws, fila + 1, "Qué quiere decir cada métrica")
    metricas = _metricas(h.r)
    inicio = fila + 1
    fila = _cuadro(h, ws, fila, [_Col("Métrica", "nombre", "wrap"), _Col("Selección", "seleccion", "dec"),
                                 _Col("Meses ciegos", "ciego", "dec"), _Col("Qué quiere decir", "texto", "wrap", 5)], metricas)
    for i, m in enumerate(metricas, inicio):        # cada métrica con su unidad
        _poner(ws, i, 1, m["seleccion"], h.f[m["formato"]])
        _poner(ws, i, 2, m["ciego"], h.f[m["formato"]])
    fila = _seccion(h, ws, fila + 1, "Avisos y límites")
    inicio = fila + 1
    limites = _limites(h.r)
    fila = _cuadro(h, ws, fila, [_Col("Nivel", "nivel"), _Col("Qué tener en cuenta", "texto", "wrap", 7)], limites)
    for i, x in enumerate(limites, inicio):
        ws.write_string(i, 0, x["nivel"], X._sem(h.f, x["nivel"]))
    if h.r["validacion"]["por_horizonte"]:
        fila = _seccion(h, ws, fila + 1, "Cuánto se erra según la distancia")
        _cuadro(h, ws, fila, [
            _Col("Meses hacia adelante", "meses_adelante", "centro"), _Col("WMAPE", "wmape", "pct"),
            _Col("Repetir el año anterior", "wmape_ingenuo", "pct"), _Col("Comparaciones", "n", "int")],
            h.r["validacion"]["por_horizonte"])


# ══════════════════════════════════════════════════════ Power BI y Fabric ════
_PM = "pronostico_mensual"
#: Dónde viven las medidas. No en `pronostico_mensual`: Power BI rechaza una medida con el nombre de una columna
#: de su misma tabla, y ahí están `real` y `proyectado`.
TABLA_MEDIDAS = "pronostico_ficha"
RELACIONES = [(_PM, "fecha_key", "pronostico_dim_fecha", "fecha_key"),
              (_PM, "segmento_key", "pronostico_dim_segmento", "segmento_key"),
              ("pronostico_segmentos", "segmento_key", "pronostico_dim_segmento", "segmento_key")]


def _sin_duplicar(expresion: str, previo: str = "", condicion: str = "") -> str:
    """Si la fila «Total» está en el contexto, sólo ésa; si se filtró por segmento, los segmentos elegidos."""
    cuenta = f"CALCULATE ( {expresion}, {_PM}[es_total] = hay_total )"
    return (f"VAR hay_total = CALCULATE ( COUNTROWS ( {_PM} ), {_PM}[es_total] = TRUE () ) > 0{previo} RETURN "
            + (f"IF ( {condicion}, {cuenta} )" if condicion else cuenta))


def _definir_medidas(r: Resultado) -> list[tuple[str, str, str, str]]:
    """Nombre, expresión, formato y para qué sirve. Una sola lista: de acá salen el .dax y el modelo."""
    junta = "SUM" if r["meta"]["agregacion"] in ADITIVAS else "AVERAGE"
    d = _decimales(r)
    num, pct = "#,0" + ("." + "0" * d if d else ""), "0.0%"
    # Un mes mal cargado se corrige para entrenar y no se usa para medir: tampoco acá.
    comparables = f"FILTER ( {_PM}, NOT ISBLANK ( {_PM}[desvio] ) && {_PM}[corregido] = FALSE () )"
    ano = f"{_PM}[mismo_mes_anio_anterior]"

    def col(c: str) -> str:
        return _sin_duplicar(f"{junta} ( {_PM}[{c}] )")

    def borde(c: str) -> str:
        return _sin_duplicar(
            f"{junta}X ( {_PM}, IF ( {_PM}[tipo] = \"real\", {_PM}[real], {_PM}[{c}] ) )",
            f" VAR futuro = CALCULATE ( SUM ( {_PM}[{c}] ), {_PM}[tipo] = \"proyectado\", {_PM}[es_total] = hay_total )",
            "NOT ISBLANK ( futuro )")

    def ficha(clave: str, columna: str = "valor") -> str:
        return f"CALCULATE ( MAX ( {TABLA_MEDIDAS}[{columna}] ), {TABLA_MEDIDAS}[clave] = \"{clave}\" )"

    return [
        ("Real", col("real"), num, "Lo que pasó."),
        ("Proyectado", col("proyectado"), num,
         "En los meses pasados, lo que se habría dicho antes; en los futuros, la proyección."),
        ("Proyectado a futuro", f"CALCULATE ( [Proyectado], {_PM}[tipo] = \"proyectado\" )", num,
         "Sólo los meses que todavía no pasaron."),
        ("Real + Proyectado", col("valor"), num,
         "Lo real hasta el último mes cerrado y la proyección después. Es el cierre de cada año."),
        ("Mínimo", borde("inferior"), num,
         "Piso de la banda; en un año a medio camino, lo real más el piso de lo que falta. Los segmentos no tienen banda."),
        ("Máximo", borde("superior"), num, "Techo de la banda, con el mismo criterio."),
        ("Desvío", _sin_duplicar(f"SUMX ( {comparables}, {_PM}[desvio] )"), num,
         "Proyectado menos real, en los meses que tienen los dos."),
        ("Error absoluto", _sin_duplicar(f"SUMX ( {comparables}, ABS ( {_PM}[desvio] ) )"), num,
         "Lo mismo sin el signo: un mes de más no tapa a uno de menos."),
        ("Real comparado", _sin_duplicar(f"SUMX ( {comparables}, ABS ( {_PM}[real] ) )"), num,
         "Lo real de esos mismos meses: el denominador de los errores."),
        ("Desvío %", "DIVIDE ( [Desvío], [Real comparado] )", pct, "Sesgo. Positivo: proyectó de más."),
        ("WMAPE", "DIVIDE ( [Error absoluto], [Real comparado] )", pct,
         "Error de los meses que se ven. Usa una proyección por mes; el error informado junta más comparaciones."),
        ("WMAPE meses ciegos", f"CALCULATE ( [WMAPE], {_PM}[tramo] = \"holdout\" )", pct,
         "El anterior, sólo en los meses ciegos."),
        ("WMAPE informado", "DIVIDE ( CALCULATE ( MAX ( pronostico_validacion[wmape] ), pronostico_validacion[bloque] = "
         "\"resumen\", pronostico_validacion[tramo] = \"holdout\" ), 100 )", pct,
         "El error oficial de la corrida. Vacío si no hubo meses ciegos."),
        ("Precisión", f"DIVIDE ( {ficha('precision_pct', 'numero')}, 100 )", pct,
         "La de la tarjeta del programa: 100 % menos el WMAPE."),
        ("Últimos 12 meses", f"CALCULATE ( [Real], {_PM}[mes_relativo] >= -11, {_PM}[mes_relativo] <= 0 )", num,
         "Los últimos 12 meses cerrados."),
        ("Próximos 12 meses", f"CALCULATE ( [Proyectado a futuro], {_PM}[mes_relativo] >= 1, {_PM}[mes_relativo] <= 12 )",
         num, "Los primeros 12 meses proyectados."),
        ("Próximos 12 contra últimos 12 %",
         "DIVIDE ( [Próximos 12 meses] - [Últimos 12 meses], ABS ( [Últimos 12 meses] ) )", pct, "Crecimiento esperado."),
        ("Mismo período del año anterior", _sin_duplicar(f"{junta} ( {ano} )"), num,
         "Mes contra mes: un año incompleto se compara con los mismos meses."),
        ("Diferencia anual", _sin_duplicar(f"{junta}X ( FILTER ( {_PM}, NOT ISBLANK ( {ano} ) ), {_PM}[valor] - {ano} )"),
         num, "Real + Proyectado menos el año anterior, sólo en los meses que tienen contra qué compararse."),
        ("Variación anual %", "DIVIDE ( [Diferencia anual], ABS ( [Mismo período del año anterior] ) )", pct,
         "La diferencia anterior, en porcentaje."),
        ("Modelo elegido", ficha("modelo_elegido"), "", "Para una tarjeta de texto."),
        ("Veredicto", ficha("veredicto"), "", "Si se puede usar y por qué."),
    ]


def medidas(resultado: Resultado) -> dict[str, str]:
    """Las medidas DAX del pronóstico, por nombre."""
    return {n: e for n, e, _, _ in _definir_medidas(resultado)}


_CABECERA_DAX = """\
// ─────────────────────────────────────────────────────────────────────────────
// Medidas del pronóstico mensual (MV AutoML Studio).
//
// Ya vienen en Pronostico.SemanticModel. Si armás el modelo a mano, pegalas una
// por una (Modelado → Nueva medida) con la tabla `{tabla}` seleccionada: en
// `pronostico_mensual` Power BI las rechaza, porque una medida no se puede
// llamar como una columna de su misma tabla (`real`, `proyectado`).
//
// `pronostico_mensual` trae la fila «Total» además de una por segmento. Sin
// filtro de segmento, las medidas leen esa fila; con segmentos elegidos, los
// suman. Nunca las dos cosas: así «Total» no se cuenta dos veces.{promedio}
// ─────────────────────────────────────────────────────────────────────────────
"""
_AVISO_PROMEDIO = """
//
// Este valor no se suma (se agregó con «{como}»): las medidas PROMEDIAN los
// meses, y con varios segmentos elegidos dan un promedio simple entre ellos."""


def _texto_dax(r: Resultado) -> str:
    como = r["meta"]["agregacion"]
    partes = [_CABECERA_DAX.format(tabla=TABLA_MEDIDAS,
                                   promedio="" if como in ADITIVAS else _AVISO_PROMEDIO.format(como=como))]
    for nombre, expresion, formato, para_que in _definir_medidas(r):
        renglones = re.sub(r" (VAR|RETURN) ", r"\n    \1 ", expresion)
        partes.append(f"// {para_que}" + (f" Formato: {formato}" if formato else "") + f"\n{nombre} =\n    {renglones}\n")
    return "\n".join(partes)


def _tablas_del_modelo(r: Resultado) -> dict[str, pd.DataFrame]:
    """Las tablas más las dos dimensiones. Todas con el prefijo: la carga reemplaza, y un `dim_fecha`
    a secas podría pisar el calendario corporativo del Lakehouse."""
    from ..modelo_fabric import dim_fecha

    t = tablas(r)
    seg = t["pronostico_segmentos"]
    clave = {TOTAL: 0, **dict(zip(seg["segmento"], seg["orden"], strict=True))}
    m = t[_PM]
    dim = pd.DataFrame({"segmento_key": list(clave.values()), "segmento": list(clave), "orden": list(clave.values()),
                        "es_total": [n == TOTAL for n in clave],
                        # «Total» sin clase: si la tuviera, filtrar por «ALTA» lo mezclaría con los segmentos.
                        "clase": [None, *seg["clase"]]})
    puntas = pd.Series([pd.Timestamp(m["periodo"].min().year, 1, 1), pd.Timestamp(m["periodo"].max().year, 12, 31)])
    fechas = dim_fecha(puntas)
    fechas["fecha"] = fechas["fecha"].astype(_TIPOS["fecha"])
    fechas["anio_mes"] = fechas["anio_mes"].astype("string")
    t[_PM] = m.assign(fecha_key=m["periodo"].dt.strftime("%Y%m%d").astype("int64"),
                      segmento_key=m["segmento"].map(clave).astype("int64"))
    t["pronostico_segmentos"] = seg.assign(segmento_key=seg["segmento"].map(clave).astype("int64"))
    return {**t, "pronostico_dim_fecha": fechas,
            "pronostico_dim_segmento": dim.astype({"segmento_key": "int64", "orden": "Int64", "segmento": "string",
                                                   "clase": "string", "es_total": "boolean"})}


def _propiedad(texto: str, columna: str, linea: str) -> str:
    """Agrega una propiedad a una columna del TMDL, justo después de su tipo."""
    nuevo, n = re.subn(rf"(^\tcolumn {re.escape(columna)}\n\t\tdataType: \w+\n)", rf"\1\t\t{linea}\n", texto, flags=re.M)
    if n != 1:
        raise ValueError(f"No está la columna «{columna}» en el modelo semántico.")
    return nuevo


def modelo_tmdl(resultado: Resultado, nombre: str = MODELO_SEMANTICO) -> dict[str, str]:
    """El modelo semántico (Direct Lake) en TMDL, por ruta dentro de ``<nombre>.SemanticModel``."""
    return _tmdl(_tablas_del_modelo(resultado), resultado, nombre)


def _tmdl(t: dict[str, pd.DataFrame], r: Resultado, nombre: str) -> dict[str, str]:
    archivos = FR.tmdl(t, esquema=ESQUEMA, nombre=nombre)
    propias = [(n, e, f) for n, e, f, _ in _definir_medidas(r)]
    for tabla, df in t.items():
        texto = FR._tabla_tmdl(tabla, df, propias if tabla == TABLA_MEDIDAS else [], ESQUEMA)
        # Arrastrar una columna a un visual la sumaría con «Total» incluido: se usan las medidas.
        # Una medida de texto no lleva formato, y una propiedad vacía no se puede leer.
        archivos[f"definition/tables/{tabla}.tmdl"] = (
            texto.replace("summarizeBy: sum", "summarizeBy: none").replace("\t\tformatString: \n", ""))
    ruta_fecha, ruta_seg = ("definition/tables/pronostico_dim_fecha.tmdl", "definition/tables/pronostico_dim_segmento.tmdl")
    fecha = archivos[ruta_fecha].replace("\n\n", "\n\tdataCategory: Time\n\n", 1)
    archivos[ruta_fecha] = _propiedad(fecha, "fecha", "isKey")
    archivos[ruta_seg] = _propiedad(archivos[ruta_seg], "segmento", "sortByColumn: orden")
    archivos["definition/relationships.tmdl"] = "\n".join(
        f"relationship {FR._guid('relacion', a, b, c, d)}\n\tfromColumn: {a}.{b}\n\ttoColumn: {c}.{d}\n"
        for a, b, c, d in RELACIONES)
    problemas = FR.verificar_tmdl(archivos)
    if problemas:
        raise ValueError("El modelo semántico no cierra: " + " ".join(problemas[:5]))
    return archivos


CARGA = '''# MV AutoML Studio · carga del pronóstico en un Lakehouse de Fabric.
# Subí la carpeta a Files/ del Lakehouse, ajustá CARPETA y corré esta celda.
# Cada corrida es una foto completa: las tablas `pronostico_*` se reemplazan enteras.
CARPETA = "Files/mv/pronostico"
FORMATO = "{formato}"
TABLAS = {tablas}

for tabla, tipos in TABLAS.items():
    ruta = f"{{CARPETA}}/{{tabla}}.{{FORMATO}}"
    if FORMATO == "parquet":
        df = spark.read.parquet(ruta)
    else:
        df = spark.read.option("header", True).option("multiLine", True).option("escape", '"').csv(ruta)
    # El tipo se fija acá: una columna vacía o una fecha sin zona horaria no la lee el punto de conexión SQL.
    df = df.selectExpr(*[f"CAST(`{{c}}` AS {{t}}) AS `{{c}}`" for c, t in tipos.items()])
    df.write.format("delta").mode("overwrite").option("overwriteSchema", "true").saveAsTable(tabla)
    print(f"{{tabla:<28}} {{df.count():>8,}} filas")
'''


def _texto_carga(t: dict[str, pd.DataFrame], formato: str) -> str:
    from ..modelo_fabric import _tipo_sql

    renglones = "".join(f"    {n!r}: {({c: _tipo_sql(df[c]) for c in df.columns})!r},\n" for n, df in t.items())
    return CARGA.format(formato=formato, tablas="{\n" + renglones + "}")


def para_powerbi(resultado: Resultado, carpeta: str | Path, formato: str = "parquet") -> dict[str, Path]:
    """Tablas, medidas DAX, la celda de carga y el modelo semántico. Devuelve nombre → archivo.

    El modelo es Direct Lake: antes de publicarlo hay que cargar las tablas (``cargar_en_lakehouse.py``) y
    poner el servidor y el Lakehouse propios en ``definition/expressions.tmdl``.
    """
    if formato not in FORMATOS:
        raise ValueError(f"formato «{formato}» desconocido: usá {' o '.join(FORMATOS)}.")
    ruta = Path(carpeta).expanduser()
    ruta.mkdir(parents=True, exist_ok=True)
    t = _tablas_del_modelo(resultado)
    textos = {"medidas_pronostico.dax": _texto_dax(resultado), "cargar_en_lakehouse.py": _texto_carga(t, formato)}
    textos |= {f"{MODELO_SEMANTICO}.SemanticModel/{rel}": x
               for rel, x in _tmdl(t, resultado, MODELO_SEMANTICO).items()}
    salida = {n: _escribir(df, ruta, n, formato) for n, df in t.items()}
    for nombre, texto in textos.items():
        destino = ruta / nombre
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(texto, encoding="utf-8")
        salida[nombre] = destino
    return salida


def empaquetar_powerbi(resultado: Resultado, destino_zip: str | Path) -> Path:
    """Lo mismo que ``para_powerbi`` en un zip, para bajar desde la pantalla."""
    destino = Path(destino_zip).expanduser()
    destino.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="mv-pronostico-") as tmp:
        archivos = para_powerbi(resultado, tmp)
        with zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as z:
            for p in archivos.values():
                z.write(p, p.relative_to(tmp).as_posix())
    return destino


__all__ = ["COLUMNAS", "TOTAL", "a_excel", "empaquetar_powerbi", "medidas", "modelo_tmdl", "para_powerbi", "tablas"]
