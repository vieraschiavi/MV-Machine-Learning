"""De cualquier tabla a un panel mensual listo para proyectar.

La fuente no importa: un Excel, una consulta SQL, un modelo semántico traído
por DAX o el DataFrame de un notebook terminan siendo filas con una fecha y un
valor. Acá se agrupan por mes y se resuelve lo que arruina una proyección sin
avisar:

* **el mes en curso**: con datos hasta el día 12, el último mes «cae» 60 % y
  cualquier modelo proyecta esa caída. Se saca y se dice;
* **un mes sin filas**: en el total no es un cero, es un agujero. Se rellena
  para entrenar y queda vacío como real;
* **un mes mal cargado**: vale menos de la mitad que sus vecinos y ese mismo
  mes, los otros años, no. Se corrige para entrenar, nunca para medir;
* **una variable que es el objetivo disfrazado**: dice lo mismo que lo que se
  proyecta y su aporte sería mentira. Se excluye y se explica.
"""
from __future__ import annotations

import datetime as dt
import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from .. import fechas as F
from .. import storage as S

AGREGACIONES = ("sum", "avg", "count", "min", "max")
ADITIVAS = ("sum", "count")
MIN_MESES = 12                  # un año entero: con menos no hay ni con qué comparar
MAX_SEGMENTOS = 12              # los más grandes; el resto se junta en «Otros»
MAX_EXPLICATIVAS = 10
OTROS = "Otros"
SIN_DATO = "(sin dato)"
#: Un mes parece mal cargado si vale menos de esta parte de la mediana de sus vecinos…
INCOMPLETO_X = 0.5
INCOMPLETO_VECINOS = 6
#: …y ese mismo mes del año, en los otros años, llega al menos a esta parte: si no, es estacionalidad.
ESTACIONAL_MIN = 0.75
#: El último mes está en curso si sus datos llegan tantos días antes que lo habitual.
DIAS_DE_MENOS = 4
#: Desde qué correlación una variable «explicativa» es el objetivo con otro nombre.
FUGA_CORRELACION = 0.97
_PROMEDIO = re.compile(r"(preci|price|tasa|rate|tipo.?de.?cambio|\btc\b|d[oó]lar|usd.?rate|cotiz|prom|avg|mean|"
                       r"[ií]ndice|index|inflaci|pct|porc|%|ratio|margen.?%|share|temperat)", re.I)


class Historia:
    """Una serie tal como la veía el programa en cada corte.

    Los huecos y los meses mal cargados se rellenan **con lo que se sabía hasta el corte**: si la limpieza
    mirara la serie entera, un corte del pasado se enteraría de cómo siguió el mes siguiente.
    """

    def __init__(self, crudo: np.ndarray, malos: Callable[[int], tuple[int, ...]]) -> None:
        self.crudo, self._malos = crudo, malos
        self._vistas: dict[int, np.ndarray] = {}

    def __len__(self) -> int:
        return len(self.crudo)

    def hasta(self, c: int) -> np.ndarray:
        """Los primeros `c` meses, sin huecos. No se modifica: la comparten todos los métodos."""
        if c not in self._vistas:
            v = _rellenar(self.crudo[:c], self._malos(c))
            v.flags.writeable = False
            self._vistas[c] = v
        return self._vistas[c]


def decimales(v: np.ndarray) -> int:
    """Con cuántos decimales se informa una serie: un margen de 0,30 con dos saldría escalonado."""
    v = np.abs(v[np.isfinite(v)])
    media = float(np.mean(v)) if len(v) else 0.0
    return int(np.clip(4 - math.floor(math.log10(media)), 2, 8)) if media > 0 else 2


@dataclass
class Panel:
    """La serie total, sus segmentos y las variables que pueden explicarla, mes a mes."""
    meses: pd.DatetimeIndex
    total: Historia
    segmentos: dict[str, Historia] = field(default_factory=dict)
    explicativas: dict[str, np.ndarray] = field(default_factory=dict)
    como_se_agrupo: dict[str, str] = field(default_factory=dict)      # variable → «suma» o «promedio»
    corregidos: tuple[int, ...] = ()
    avisos: list[tuple[str, str]] = field(default_factory=list)
    excluidas: list[tuple[str, str]] = field(default_factory=list)
    aditiva: bool = True

    @property
    def n(self) -> int:
        return len(self.meses)

    @property
    def real(self) -> np.ndarray:
        """Como vino: vacío donde no hubo filas."""
        return self.total.crudo

    @property
    def y(self) -> np.ndarray:
        """Con toda la historia a la vista: sin huecos ni meses mal cargados."""
        return self.total.hasta(self.n)

    @property
    def decimales(self) -> int:
        return decimales(self.real)

    def mide(self) -> np.ndarray:
        """Los meses contra los que se puede medir un error: con dato real y bien cargado."""
        ok = np.isfinite(self.real)
        ok[list(self.corregidos)] = False
        return ok


def rotulo(mes: pd.Timestamp) -> str:
    return f"{mes:%Y-%m}"


def _q(nombre: str) -> str:
    return '"' + nombre.replace('"', '""') + '"'


# ───────────────────────────────────────────────────────── la consulta ───────
def _consulta(con, relacion: str, tiempo: str, formato: str, valor: str, agregacion: str,
              dimension: str | None, explicativas: Sequence[str], filtro: dict[str, str] | None) -> pd.DataFrame:
    qt = F.expr_sql(_q(tiempo), formato)
    v = "count(*)" if agregacion == "count" else f"{agregacion}(CAST({_q(valor)} AS DOUBLE))"
    cols = [f"date_trunc('month', CAST({qt} AS TIMESTAMP)) AS p", f"{v} AS v", "count(*) AS n",
            f"max(day(CAST({qt} AS TIMESTAMP))) AS dia", f"count(DISTINCT CAST({qt} AS DATE)) AS dias"]
    for i, x in enumerate(explicativas):
        d = f"CAST({_q(x)} AS DOUBLE)"
        cols += [f"sum({d}) AS s{i}", f"avg({d}) AS m{i}", f"max({d}) - min({d}) AS r{i}"]
    if dimension:
        cols.append(f"coalesce(nullif(trim(CAST({_q(dimension)} AS VARCHAR)), ''), '{SIN_DATO}') AS seg")
    donde, params = [f"({qt}) IS NOT NULL"], []
    for col, val in (filtro or {}).items():
        donde.append(f"CAST({_q(col)} AS VARCHAR) = ?")
        params.append(str(val))
    grupo = "1, seg" if dimension else "1"
    df = con.execute(f"SELECT {', '.join(cols)} FROM {relacion} WHERE {' AND '.join(donde)} "
                     f"GROUP BY {grupo} ORDER BY 1", params).df()
    df["p"] = pd.to_datetime(df["p"])
    return df


def _revisar_columnas(nombres: Sequence[str], pedidas: Sequence[str | None]) -> None:
    for c in pedidas:
        if c and c not in nombres:
            raise ValueError(f"La columna «{c}» no existe. Las que hay: {', '.join(map(str, list(nombres)[:15]))}.")


def desde_dataset(ds_id: str, tiempo: str, valor: str, *, agregacion: str = "sum", dimension: str | None = None,
                  explicativas: Sequence[str] = (), filtro: dict[str, str] | None = None,
                  hoy: dt.date | None = None) -> Panel:
    """El panel de un dataset cargado. Agrupa en la base: no trae las filas a memoria."""
    _revisar_columnas([c["name"] for c in S.load_meta(ds_id).columns],
                      [tiempo, valor, dimension, *explicativas, *(filtro or {})])
    formato = S.clasificar_columnas(ds_id)["formatos"].get(tiempo)
    con = S.connect()
    try:
        return _panel(con, S.glob_expr(ds_id), tiempo, formato, valor, agregacion, dimension, explicativas, filtro, hoy)
    finally:
        con.close()


def desde_dataframe(df: pd.DataFrame, tiempo: str, valor: str, *, agregacion: str = "sum",
                    dimension: str | None = None, explicativas: Sequence[str] = (),
                    filtro: dict[str, str] | None = None, hoy: dt.date | None = None) -> Panel:
    """El panel de un DataFrame (el camino del notebook), con la misma consulta que un dataset."""
    _revisar_columnas(list(df.columns), [tiempo, valor, dimension, *explicativas, *(filtro or {})])
    usadas = list(dict.fromkeys(c for c in (tiempo, valor, dimension, *explicativas, *(filtro or {})) if c))
    tabla = df[usadas].copy()
    formato = "nativa" if pd.api.types.is_datetime64_any_dtype(tabla[tiempo]) else F.detectar(tabla[tiempo], tiempo)
    if formato is None and tabla[tiempo].dropna().map(lambda x: isinstance(x, dt.date)).all():
        tabla[tiempo], formato = pd.to_datetime(tabla[tiempo]), "nativa"
    con = S.connect()
    try:
        con.register("tabla_del_usuario", tabla)
        return _panel(con, "tabla_del_usuario", tiempo, formato, valor, agregacion, dimension, explicativas, filtro, hoy)
    finally:
        con.close()


def _panel(con, relacion: str, tiempo: str, formato: str | None, valor: str, agregacion: str, dimension: str | None,
           explicativas: Sequence[str], filtro: dict[str, str] | None, hoy: dt.date | None) -> Panel:
    if agregacion not in AGREGACIONES:
        raise ValueError(f"Agregación desconocida: «{agregacion}». Usá una de {', '.join(AGREGACIONES)}.")
    if formato is None:
        raise ValueError(f"«{tiempo}» no es una fecha: no se puede agrupar por mes.")
    explicativas = [x for x in dict.fromkeys(explicativas) if x not in (tiempo, valor, dimension)]
    avisos: list[tuple[str, str]] = []
    if len(explicativas) > MAX_EXPLICATIVAS:
        avisos.append(("info", f"Se usaron las primeras {MAX_EXPLICATIVAS} variables: con más, y pocos meses, "
                               "alguna parece explicar por casualidad."))
        explicativas = explicativas[:MAX_EXPLICATIVAS]
    try:
        total = _consulta(con, relacion, tiempo, formato, valor, agregacion, None, explicativas, filtro)
        partes = (_consulta(con, relacion, tiempo, formato, valor, agregacion, dimension, (), filtro)
                  if dimension else None)
    except Exception as exc:
        raise ValueError(f"No se pudo agrupar «{valor}» por mes: {str(exc)[:200]}") from exc
    total = total.dropna(subset=["p"])
    if total["v"].notna().sum() == 0:
        raise ValueError(f"No quedó ninguna fila con «{tiempo}» y «{valor}» para proyectar.")
    total = _sin_mes_en_curso(total, avisos, hoy or dt.date.today())
    con_dato = total.loc[total["v"].notna(), "p"]
    meses = pd.date_range(con_dato.min(), con_dato.max(), freq="MS")
    if len(meses) < MIN_MESES:
        raise ValueError(f"Hay {len(meses)} meses cerrados y hacen falta {MIN_MESES} como mínimo: sin un año entero "
                         "no se puede separar la tendencia de la estacionalidad.")
    real = total.set_index("p")["v"].reindex(meses).to_numpy(dtype=float)
    corregidos = _revisar_meses(real, meses, avisos)
    panel = Panel(meses=meses, total=Historia(real, lambda c: _mal_cargados(real[:c], meses)[0]), corregidos=corregidos,
                  avisos=avisos, aditiva=agregacion in ADITIVAS)
    _sumar_explicativas(panel, total, explicativas)
    if partes is not None:
        panel.segmentos = _segmentos(partes, meses, panel)
    return panel


# ─────────────────────────────────────────────────── limpieza con motivo ─────
def _sin_mes_en_curso(t: pd.DataFrame, avisos: list, hoy: dt.date) -> pd.DataFrame:
    """Saca los meses futuros y el que todavía no cerró, y dice cuáles."""
    este = pd.Timestamp(hoy.year, hoy.month, 1)
    futuros = t["p"] > este
    if futuros.any():
        avisos.append(("info", f"Hay filas con fecha futura (hasta {rotulo(t['p'].max())}): no son historia y no "
                               "se usaron."))
        t = t[~futuros]
    if t.empty:
        raise ValueError("Todas las fechas son futuras: no hay historia para proyectar.")
    ultimo = t.iloc[-1]
    habitual = float(t["dia"].iloc[-13:-1].median()) if len(t) > 3 else float("nan")
    con_detalle = float(t["dias"].iloc[-13:-1].median() or 0) > 1 if len(t) > 3 else False
    corto = con_detalle and ultimo["dia"] < habitual - DIAS_DE_MENOS
    if corto or (ultimo["p"] == este and not (con_detalle and ultimo["dia"] >= habitual)):
        hasta = f" (datos hasta el día {int(ultimo['dia'])})" if con_detalle else ""
        avisos.append(("info", f"El mes {rotulo(ultimo['p'])} está en curso{hasta}: se dejó afuera para no "
                               "proyectar una caída que no existe."))
        t = t.iloc[:-1]
    if t.empty:
        raise ValueError("El único mes con datos está en curso: no hay historia para proyectar.")
    return t


def _parecen_mal_cargados(v: np.ndarray, meses: pd.DatetimeIndex) -> tuple[list[int], list[int]]:
    """`(seguros, dudosos)`: meses por debajo de la mitad de sus vecinos. Seguro es el que además no se
    repite los otros años; sin otro año con qué comparar, queda en duda y no se toca."""
    n = len(v)
    parte = np.full(n, np.nan)
    for i in range(n):
        vecinos = [v[j] for j in range(max(0, i - INCOMPLETO_VECINOS), min(n, i + INCOMPLETO_VECINOS + 1))
                   if j != i and np.isfinite(v[j])]
        medio = float(np.median(vecinos)) if len(vecinos) >= 4 else 0.0
        if medio > 0 and np.isfinite(v[i]):
            parte[i] = v[i] / medio
    seguros, dudosos = [], []
    for i in np.flatnonzero(parte < INCOMPLETO_X):
        otros = [parte[j] for j in range(n) if j != i and meses[j].month == meses[i].month and np.isfinite(parte[j])]
        if not otros:
            dudosos.append(int(i))
        elif float(np.median(otros)) >= ESTACIONAL_MIN:
            seguros.append(int(i))
    return seguros, dudosos


def _rellenar(v: np.ndarray, donde: Sequence[int]) -> np.ndarray:
    """Interpola esos meses entre sus vecinos (y repite el de al lado en las puntas)."""
    y = v.copy()
    y[list(donde)] = np.nan
    return pd.Series(y).interpolate(limit_direction="both").to_numpy(dtype=float)


def _mal_cargados(real: np.ndarray, meses: pd.DatetimeIndex) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """`(seguros, dudosos)` con lo que hay en `real`. Con más de un cuarto de meses raros, lo raro es la serie."""
    if not np.isfinite(real).any() or np.nanmin(real) < 0:
        return (), ()
    seguros, dudosos = _parecen_mal_cargados(real, meses)
    if len(seguros) + int(np.sum(~np.isfinite(real))) > len(real) // 4:
        return (), ()
    return tuple(seguros), tuple(dudosos)


def _revisar_meses(real: np.ndarray, meses: pd.DatetimeIndex, avisos: list) -> tuple[int, ...]:
    huecos = np.flatnonzero(~np.isfinite(real)).tolist()
    seguros, dudosos = _mal_cargados(real, meses)
    if huecos:
        nombres = ", ".join(rotulo(meses[i]) for i in huecos[:8]) + (" y otros" if len(huecos) > 8 else "")
        avisos.append(("revisar", f"No hay ninguna fila en {nombres}. Se tomó como dato faltante, no como cero. Si de "
                                  "verdad fue cero, cargalo así."))
    for i in seguros:
        avisos.append(("revisar", f"El mes {rotulo(meses[i])} vale menos de la mitad que los vecinos y los otros años "
                                  "no pasa: parece mal cargado. Se corrigió para entrenar y no se usa para medir."))
    for i in dudosos:
        avisos.append(("info", f"El mes {rotulo(meses[i])} vale menos de la mitad que los vecinos. No hay otro año con "
                               "qué compararlo, así que se dejó como está: revisalo."))
    return seguros


# ─────────────────────────────────────────────── explicativas y segmentos ────
def _agrupada(t: pd.DataFrame, i: int, nombre: str) -> tuple[pd.Series, str]:
    """Una variable de precio, tasa o índice se promedia; una de volumen se suma. Si en cada mes trae un solo
    valor repetido (un dólar, una inflación), sumarlo contaría filas: también se promedia."""
    rango = t[f"r{i}"].abs().median()
    constante = bool(rango == 0) and float(t["n"].median()) > 1
    if _PROMEDIO.search(nombre) or constante:
        return t[f"m{i}"], "promedio"
    return t[f"s{i}"], "suma"


def _sumar_explicativas(p: Panel, total: pd.DataFrame, nombres: Sequence[str]) -> None:
    t = total.set_index("p").reindex(p.meses)
    for i, nombre in enumerate(nombres):
        serie, como = _agrupada(t, i, nombre)
        x = serie.to_numpy(dtype=float)
        hay = np.isfinite(x)
        if hay.sum() < max(MIN_MESES, p.n // 2):
            p.excluidas.append((nombre, f"Tiene dato en {int(hay.sum())} de {p.n} meses"))
            continue
        if np.nanstd(x) == 0:
            p.excluidas.append((nombre, "Vale siempre lo mismo"))
            continue
        ok = hay & p.mide()
        r = float(np.corrcoef(x[ok], p.real[ok])[0, 1]) if ok.sum() > 3 and np.std(p.real[ok]) > 0 else 0.0
        if abs(r) > FUGA_CORRELACION:
            p.excluidas.append((nombre, f"Dice casi lo mismo que lo que se proyecta (correlación {r:.2f}".replace(".", ",")
                                + "): su aporte sería engañoso"))
            continue
        p.explicativas[nombre], p.como_se_agrupo[nombre] = x, como


def _segmentos(partes: pd.DataFrame, meses: pd.DatetimeIndex, p: Panel) -> dict[str, Historia]:
    ancho = partes[partes["p"].isin(meses)].pivot_table(index="p", columns="seg", values="v", aggfunc="sum")
    ancho = ancho.reindex(meses)
    if p.aditiva:
        # Si el total tiene filas ese mes y el segmento no, ahí sí es un cero.
        ancho = ancho.apply(lambda c: c.where(c.notna() | ~np.isfinite(p.real), 0.0))
    peso = ancho.iloc[-12:].abs().sum() if p.aditiva else ancho.notna().sum()
    orden = [s for s in peso.sort_values(ascending=False, kind="stable").index if peso[s] > 0]
    entran, resto = orden[:MAX_SEGMENTOS], [s for s in ancho.columns if s not in orden[:MAX_SEGMENTOS]]
    # Un mes mal cargado del total está mal en todos sus segmentos.
    malos = p.total._malos
    fuera = {str(s): Historia(ancho[s].to_numpy(dtype=float), malos) for s in entran}
    if resto and p.aditiva:
        v = ancho[resto].sum(axis=1, min_count=1).to_numpy(dtype=float)
        if np.nansum(np.abs(v)) > 0:
            fuera[OTROS if OTROS not in fuera else f"{OTROS} (resto)"] = Historia(v, malos)
    elif resto:
        p.avisos.append(("info", f"Se muestran {MAX_SEGMENTOS} de {len(ancho.columns)} segmentos: los que tienen más "
                                 "historia. Un promedio no se puede juntar en «Otros»."))
    return fuera


# ───────────────────────────────────────────────── qué ofrecer en la pantalla ─
def sugerir(ds_id: str) -> dict[str, Any]:
    """Columnas que sirven y la combinación con la que conviene empezar."""
    c = S.clasificar_columnas(ds_id)
    medidas = S._medidas(ds_id, c["numericas"])
    numericas = medidas + [x for x in c["numericas"] if x not in medidas]
    cardinalidad: list[dict[str, Any]] = []
    if c["categoricas"]:
        sel = ", ".join(f"approx_count_distinct({_q(x)}) AS c{i}" for i, x in enumerate(c["categoricas"]))
        fila = S.query(ds_id, f"SELECT {sel} FROM {{t}}").iloc[0]
        cardinalidad = [{"nombre": x, "valores": int(fila[f"c{i}"])} for i, x in enumerate(c["categoricas"])]
    out: dict[str, Any] = {"fechas": c["fechas"], "numericas": numericas, "categoricas": cardinalidad,
                           "agregaciones": list(AGREGACIONES), "desde": None, "hasta": None, "meses": 0}
    tiempo = c["fechas"][0] if c["fechas"] else None
    valor = _medida_principal(medidas or numericas)
    if tiempo:
        qt = F.expr_sql(_q(tiempo), c["formatos"][tiempo])
        r = S.query(ds_id, f"SELECT min(CAST({qt} AS TIMESTAMP)) AS a, max(CAST({qt} AS TIMESTAMP)) AS b FROM {{t}}").iloc[0]
        if pd.notna(r["a"]):
            a, b = pd.Timestamp(r["a"]), pd.Timestamp(r["b"])
            out |= {"desde": f"{a:%Y-%m}-01", "hasta": f"{b:%Y-%m}-01",
                    "meses": (b.year - a.year) * 12 + b.month - a.month + 1}
    dims = [x["nombre"] for x in cardinalidad if 2 <= x["valores"] <= 40]
    out["sugerido"] = {"tiempo": tiempo, "valor": valor, "dimension": None,
                       "agregacion": _como_juntar(ds_id, valor),
                       "explicativas": [m for m in medidas if m != valor][:MAX_EXPLICATIVAS]}
    out["dimensiones_sugeridas"] = dims[:5]
    return out


def _como_juntar(ds_id: str, valor: str | None) -> str:
    """Sin números, se cuentan filas. Lo que vino de un modelo semántico ya trae dicho si es una suma: «Rentabilidad»
    no lo dice por el nombre."""
    if not valor:
        return "count"
    no_suman = (S.load_meta(ds_id).origin or {}).get("no_suman") or []
    return "avg" if valor in no_suman or _PROMEDIO.search(valor) else "sum"


_MONTO = re.compile(r"(venta|valor|monto|importe|factur|ingreso|cobr|neto|revenue|sales|amount|total|unidades|cantidad)", re.I)


def _medida_principal(numericas: Sequence[str]) -> str | None:
    """La que más parece «lo que se vende»; si ninguna lo dice, la primera."""
    return next((x for x in numericas if _MONTO.search(x)), numericas[0] if numericas else None)
