"""MV AutoML dentro de un notebook de Python (Microsoft Fabric, Jupyter, Databricks).

En un notebook de Fabric el dato ya está adentro: sale del Lakehouse a un
DataFrame de Spark y no hay archivo que subir ni servidor que levantar. Este
módulo expone el mismo motor que usa el programa de escritorio, con el mismo
protocolo de validación —entrenamiento, selección y **holdout ciego**—, para
llamarlo desde una celda::

    from app import notebook as mv

    datos = spark.sql("SELECT * FROM VentasLH.clientes").toPandas()
    modelo = mv.entrenar(datos, objetivo="compro", excluir=["cliente_id"])
    print(modelo.resumen())

    modelo.guardar("/lakehouse/default/Files/mv/modelo_compras")
    modelo.para_powerbi("/lakehouse/default/Files/mv/salida", datos=datos)

Para proyectar una serie mensual —hasta 5 años, con los últimos 60 meses reales
contra lo que se habría proyectado— alcanza con la fecha y el valor, de una tabla
o de **cualquier modelo semántico** de Power BI o Fabric::

    p = mv.proyectar(datos, fecha="fecha", valor="ventas", dimension="pais")
    p = mv.proyectar_modelo_semantico("Ventas LATAM", medida="Ventas netas",
                                      fecha="Calendario[Fecha]", dimension="Geografia[Pais]")

    p.resumen(); p.tabla(); p.futuro(); p.modelos(); p.variables()
    p.a_excel("/lakehouse/default/Files/mv/pronostico.xlsx")
    p.para_powerbi("/lakehouse/default/Files/mv/pronostico")

Dos aclaraciones que importan:

* **No es una puerta de atrás a la licencia.** Los topes del nivel (filas,
  presupuesto, familias de modelos, scoring) se aplican igual que en la API.
* **Se escribe en rutas locales o montadas**, no en URLs de OneLake. En un
  notebook de Fabric la ruta montada es ``/lakehouse/default/Files/...``; una
  ``abfss://`` se copia después con ``notebookutils``.
"""
from __future__ import annotations

import json
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from functools import cached_property
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd

from .config import settings
from .core import automl as A
from .core import fechas as F
from .core import licensing as L
from .core import registry as R
from .core.pronostico import salidas as SP
from .core.pronostico.contrato import HORIZONTE_MAX, HORIZONTE_MIN

ARCHIVO_MODELO = "modelo.joblib"
ARCHIVO_FICHA = "ficha.json"
ARCHIVO_PRONOSTICO = "pronostico.json"
FORMATOS = ("parquet", "csv")

# Esquemas que no se pueden abrir con una ruta de archivo común. Se listan para
# poder explicar qué hacer en su lugar, en vez de fallar con un ENOENT.
REMOTOS = ("abfss://", "wasbs://", "wasb://", "s3://", "s3a://", "gs://",
           "http://", "https://", "dbfs:/")

_SEMAFORO = {"ok": "Se puede usar", "revisar": "Hay que revisarlo antes de usarlo",
             "alerta": "No lo uses todavía"}


# ─────────────────────────────────────────────────────── entrada de datos ────
def a_pandas(datos: Any) -> pd.DataFrame:
    """Lo que venga del notebook, convertido a pandas.

    Fabric entrega DataFrames de Spark; Polars y PyArrow aparecen en los
    notebooks de quien ya trabaja con datos. Todos saben convertirse solos: lo
    único que hace falta es preguntarles.
    """
    if isinstance(datos, pd.DataFrame):
        return datos
    for metodo in ("toPandas", "to_pandas"):          # Spark · Polars · PyArrow
        conversor = getattr(datos, metodo, None)
        if callable(conversor):
            convertido = conversor()
            if isinstance(convertido, pd.DataFrame):
                return convertido
    if isinstance(datos, (dict, list)):
        return pd.DataFrame(datos)
    raise TypeError(
        f"No sé cómo leer un {type(datos).__name__}. Pasá un DataFrame de pandas, uno de "
        "Spark (Fabric), uno de Polars, una tabla de PyArrow, o un diccionario de columnas.")


def _tabla(datos: Any, quien: str) -> pd.DataFrame:
    df = a_pandas(datos)
    if df.empty:
        raise ValueError(f"{quien} llegó sin filas: no hay nada que procesar.")
    return df


def _columnas(df: pd.DataFrame, objetivo: str) -> None:
    if objetivo in df.columns:
        return
    cerca = [c for c in df.columns if objetivo.lower() in str(c).lower()]
    pista = f" ¿Quisiste decir «{cerca[0]}»?" if cerca else ""
    raise ValueError(
        f"La columna objetivo «{objetivo}» no está en la tabla.{pista} "
        f"Columnas disponibles: {', '.join(map(str, df.columns[:20]))}"
        + (" …" if len(df.columns) > 20 else ""))


# ──────────────────────────────────────────────────────────── escritura ──────
def _ruta_escribible(destino: str | Path, verbo: str) -> Path:
    texto = str(destino)
    for esquema in REMOTOS:
        if texto.lower().startswith(esquema):
            raise ValueError(
                f"No se puede {verbo} directo en «{texto}»: es una dirección remota, no una "
                "carpeta del sistema de archivos. En un notebook de Fabric usá la ruta montada "
                "del Lakehouse (por ejemplo «/lakehouse/default/Files/mv»); si necesitás dejarlo "
                "en otro workspace, escribí primero en la ruta montada y copiá con "
                "notebookutils.fs.cp a la dirección abfss://.")
    return Path(texto).expanduser()


def _escribir(df: pd.DataFrame, carpeta: Path, nombre: str, formato: str) -> Path:
    destino = carpeta / f"{nombre}.{formato}"
    if formato == "parquet":
        df.to_parquet(destino, index=False)
    else:
        df.to_csv(destino, index=False, encoding="utf-8")
    return destino


def _json_seguro(valor: Any) -> Any:
    if isinstance(valor, np.generic):
        return valor.item()
    if isinstance(valor, np.ndarray):
        return valor.tolist()
    if isinstance(valor, Path):
        return str(valor)
    return str(valor)


# ─────────────────────────────────────────────────────────── entrenamiento ───
def entrenar(datos: Any, objetivo: str, *,
             excluir: Sequence[str] = (),
             tiempo: str | None = None,
             tarea: str = "auto",
             metrica: str | None = None,
             presupuesto_segundos: int = 120,
             max_modelos: int = 6,
             seleccion_de_variables: bool = True,
             explicacion_shap: bool = True,
             progreso: bool = False) -> Resultado:
    """Entrena sobre una tabla del notebook y devuelve el modelo con su informe.

    ``tiempo`` es la columna de fecha: si se declara, las tres ventanas quedan
    consecutivas (walk-forward) en vez de repartidas al azar. Entrenar con el
    futuro y predecir el pasado infla todas las métricas, y en una tabla de
    negocio ese error es la regla, no la excepción.
    """
    df = _tabla(datos, "La tabla de entrenamiento")
    _columnas(df, objetivo)

    # Los topes del nivel se aplican antes de empezar, no después de que el
    # notebook se pasó tres minutos entrenando.
    L.check_rows(len(df))

    # Sin tope configurado se entrena con la tabla entera. El muestreo sólo
    # ocurre si alguien puso `MV_MAX_TRAIN_ROWS` — acá era mudo, ni siquiera
    # el `progress` de la API que sí lo avisa.
    tope = settings.max_train_rows
    if tope is not None and len(df) > tope:
        df = df.sample(n=tope, random_state=42).reset_index(drop=True)

    cfg = A.TrainConfig(
        target=objetivo, task=tarea, time_column=tiempo, exclude=list(excluir),
        metric=metrica,
        budget_seconds=L.cap_budget(presupuesto_segundos),
        max_models=L.cap_families(max_modelos) or max_modelos,
        feature_selection=seleccion_de_variables,
        shap=explicacion_shap,
    )

    def avisar(pct: float, msg: str) -> None:
        if progreso:
            print(f"{pct:3.0f}%  {msg}")      # noqa: T201 - en un notebook, la salida es print

    salida = A.train(df, cfg, avisar)
    return Resultado(salida["report"], salida["bundle"])


def cargar(carpeta: str | Path) -> Resultado:
    """Vuelve a levantar un modelo guardado con :meth:`Resultado.guardar`."""
    ruta = _ruta_escribible(carpeta, "leer")
    modelo, ficha = ruta / ARCHIVO_MODELO, ruta / ARCHIVO_FICHA
    if not modelo.exists():
        raise FileNotFoundError(
            f"No hay un modelo guardado en «{ruta}»: falta el archivo {ARCHIVO_MODELO}.")
    informe = {}
    if ficha.exists():
        informe = json.loads(ficha.read_text(encoding="utf-8")).get("informe", {})
    return Resultado(informe, joblib.load(modelo))


def predecir(modelo: Resultado | str | Path, datos: Any,
             conservar: Sequence[str] | None = None) -> pd.DataFrame:
    """Aplica un modelo —ya cargado o guardado en una carpeta— a filas nuevas."""
    res = modelo if isinstance(modelo, Resultado) else cargar(modelo)
    return res.predecir(datos, conservar=conservar)


# ──────────────────────────────────────────────────────────────── resultado ──
class Resultado:
    """El modelo entrenado más su informe, con lo que se necesita en un notebook."""

    def __init__(self, informe: dict[str, Any], bundle: dict[str, Any]) -> None:
        self.informe = informe
        self.bundle = bundle

    def __repr__(self) -> str:                                  # pragma: no cover
        r = self.resumen()
        return (f"<MV AutoML · {r.get('modelo')} · {r.get('metrica')}="
                f"{r.get('holdout')} en holdout ciego>")

    # ── lectura del informe ──────────────────────────────────────────────────
    def resumen(self) -> dict[str, Any]:
        """Lo esencial en un diccionario: qué modelo ganó y cuánto rinde de verdad."""
        inf = self.informe
        campeon = inf.get("champion", {})
        metrica = inf.get("metric")
        veredicto = inf.get("verdict", {}) or {}
        notas = [n.get("text", "") for n in veredicto.get("notes", [])]
        titular = _SEMAFORO.get(veredicto.get("level", ""), "Sin veredicto")
        return {
            "objetivo": inf.get("target"),
            "tarea": inf.get("task_label") or inf.get("task"),
            "modelo": campeon.get("model"),
            "metrica": metrica,
            "seleccion": campeon.get("selection", {}).get(metrica),
            "holdout": campeon.get("holdout", {}).get(metrica),
            "brecha": campeon.get("gap"),
            "filas": inf.get("rows_used"),
            "variables": inf.get("n_features_used"),
            "particion": inf.get("split", {}).get("mode"),
            "segundos": inf.get("seconds"),
            "semaforo": veredicto.get("level"),
            "veredicto": f"{titular}. {notas[0]}" if notas else titular,
            "notas": notas,
        }

    def tabla_modelos(self) -> pd.DataFrame:
        """El leaderboard: qué midió cada familia en selección y en holdout."""
        metrica = self.informe.get("metric")
        filas = [{
            "modelo": b.get("model"),
            "tipo": b.get("type"),
            "seleccion": b.get("selection", {}).get(metrica),
            "holdout": b.get("holdout", {}).get(metrica),
            "calibrado": b.get("calibrated"),
        } for b in self.informe.get("leaderboard", [])]
        return pd.DataFrame(filas, columns=["modelo", "tipo", "seleccion", "holdout", "calibrado"])

    def importancias(self, n: int = 20) -> pd.DataFrame:
        """Qué variables sostienen el modelo, medido sobre el holdout ciego.

        El aporte es la caída de la métrica al romper la relación de esa columna
        con el objetivo (permutación). Cuando no se pudo medir por permutación
        se cae a la importancia nativa del algoritmo, y la columna «fuente» lo
        dice: no es lo mismo y no se disimula.
        """
        filas = []
        for r in self.informe.get("features", {}).get("ranking", [])[:n]:
            perm = r.get("permutation_drop_pct")
            filas.append({
                "variable": r.get("column"),
                "aporte": perm if perm is not None else r.get("native"),
                "fuente": "permutación" if perm is not None else "nativa",
                "direccion": r.get("shap_direction"),
            })
        return pd.DataFrame(filas, columns=["variable", "aporte", "fuente", "direccion"])

    def metricas(self) -> pd.DataFrame:
        """Todas las métricas del campeón, en formato largo (métrica · ventana · valor)."""
        campeon = self.informe.get("champion", {})
        filas = []
        for ventana in ("seleccion", "holdout"):
            clave = "selection" if ventana == "seleccion" else "holdout"
            for nombre, valor in (campeon.get(clave) or {}).items():
                if valor is None or (isinstance(valor, float) and not np.isfinite(valor)):
                    continue
                filas.append({"metrica": nombre, "ventana": ventana, "valor": float(valor),
                              "es_decision": nombre == self.informe.get("metric")})
        return pd.DataFrame(filas, columns=["metrica", "ventana", "valor", "es_decision"])

    # ── uso del modelo ───────────────────────────────────────────────────────
    def predecir(self, datos: Any, conservar: Sequence[str] | None = None) -> pd.DataFrame:
        """Aplica el modelo a filas nuevas; devuelve un DataFrame de pandas."""
        L.require("scoring")
        df = _tabla(datos, "La tabla a predecir").reset_index(drop=True)
        pred = R.predict_frame(self.bundle, df).reset_index(drop=True)
        if not conservar:
            return pred
        faltan = [c for c in conservar if c not in df.columns]
        if faltan:
            raise ValueError(f"No están en la tabla las columnas a conservar: {', '.join(faltan)}")
        return pd.concat([df[list(conservar)], pred], axis=1)

    # ── monitoreo ────────────────────────────────────────────────────────────
    def deriva(self, datos: Any) -> dict[str, Any]:
        """¿Los datos nuevos se parecen a los de entrenamiento? PSI por variable y veredicto.

        Pasale la tabla del último mes (o la que vayas a predecir): si el
        veredicto es ``fuerte``, el número del modelo dejó de ser confiable y
        toca reentrenar.
        """
        from .core import deriva as D
        L.require("scoring")
        df = _tabla(datos, "La tabla a monitorear").reset_index(drop=True)
        ref = self.bundle.get("referencia_deriva")
        pred = D.serie_prediccion(R.predict_frame(self.bundle, df)) if ref else None
        return D.informe(ref, df, pred)

    def tabla_deriva(self, datos: Any) -> pd.DataFrame:
        """La deriva en una tabla: una fila por variable, más la de la predicción."""
        inf = self.deriva(datos)
        filas = list(inf.get("variables") or [])
        if inf.get("prediccion"):
            filas.append({**inf["prediccion"], "importancia": None, "importante": True})
        cols = ["variable", "tipo", "psi", "nivel", "importancia", "importante",
                "nulos_ref", "nulos_nuevos", "categorias_nuevas"]
        return pd.DataFrame(filas).reindex(columns=cols)

    # ── persistencia ─────────────────────────────────────────────────────────
    def guardar(self, carpeta: str | Path) -> Path:
        """Deja el modelo y su ficha en una carpeta: sobrevive al notebook."""
        ruta = _ruta_escribible(carpeta, "guardar")
        ruta.mkdir(parents=True, exist_ok=True)
        joblib.dump(self.bundle, ruta / ARCHIVO_MODELO, compress=3)
        ficha = {"creado_en": time.time(), "resumen": self.resumen(), "informe": self.informe}
        (ruta / ARCHIVO_FICHA).write_text(
            json.dumps(ficha, ensure_ascii=False, indent=2, default=_json_seguro),
            encoding="utf-8")
        return ruta

    def para_powerbi(self, carpeta: str | Path, datos: Any = None,
                     conservar: Sequence[str] | None = None,
                     formato: str = "parquet") -> dict[str, Path]:
        """Deja los resultados en archivos que Power BI lee directo del Lakehouse.

        Tres tablas, más un resumen de una fila:

        * ``predicciones`` — una fila por caso, con la predicción y su probabilidad.
        * ``metricas`` — formato largo (métrica · ventana · valor): un visual sale
          sin pivotear nada a mano.
        * ``importancias`` — qué variable sostiene al modelo y cuánto aporta.
        * ``resumen`` — una fila con el veredicto, para la tarjeta del tablero.
        * ``deriva`` — sólo con ``datos``: PSI de cada variable contra el
          entrenamiento, para el semáforo de "¿hay que reentrenar?".

        ``datos`` es opcional: sin él escribe sólo lo que describe al modelo.
        """
        if formato not in FORMATOS:
            raise ValueError(f"formato «{formato}» desconocido: usá {' o '.join(FORMATOS)}.")
        ruta = _ruta_escribible(carpeta, "guardar")
        ruta.mkdir(parents=True, exist_ok=True)

        salida: dict[str, Path] = {}
        if datos is not None:
            datos = _tabla(datos, "La tabla a predecir")    # Spark se convierte una sola vez
            salida["predicciones"] = _escribir(
                self.predecir(datos, conservar=conservar), ruta, "predicciones", formato)
        salida["metricas"] = _escribir(self.metricas(), ruta, "metricas", formato)
        salida["importancias"] = _escribir(self.importancias(n=50), ruta, "importancias", formato)

        r = self.resumen()
        resumen = pd.DataFrame([{
            "objetivo": r["objetivo"], "tarea": r["tarea"], "modelo": r["modelo"],
            "metrica": r["metrica"], "holdout": r["holdout"], "seleccion": r["seleccion"],
            "brecha": r["brecha"], "filas": r["filas"], "variables": r["variables"],
            "semaforo": r["semaforo"], "veredicto": r["veredicto"],
            "entrenado_en": pd.Timestamp.now(tz="UTC").tz_localize(None),
        }])
        salida["resumen"] = _escribir(resumen, ruta, "resumen", formato)
        if datos is not None and self.bundle.get("referencia_deriva"):
            salida["deriva"] = _escribir(self.tabla_deriva(datos), ruta, "deriva", formato)
        return salida


# ───────────────────────────────────────────────────── portafolio y mercado ──
# Al final y no arriba: el módulo de portafolio usa los ayudantes de éste.
from .notebook_portafolio import (  # noqa: E402,F401
    contribucion,
    mercado,
    portafolio_para_powerbi,
    proponer_supuestos,
)
from .notebook_relacionamiento import (  # noqa: E402,F401
    relacionamiento,
    relacionamiento_para_powerbi,
)


# ───────────────────────────────────────────────────── pronóstico mensual ────
def _exigir_columnas(df: pd.DataFrame, pedidas: Sequence[str | None]) -> None:
    for c in pedidas:
        if c is None or c in df.columns:
            continue
        cerca = [x for x in df.columns if str(c).lower() in str(x).lower() or str(x).lower() in str(c).lower()]
        pista = f" ¿Quisiste decir «{cerca[0]}»?" if cerca else ""
        raise ValueError(f"La columna «{c}» no está en la tabla.{pista} "
                         f"Columnas disponibles: {', '.join(map(str, df.columns[:20]))}.")


def proyectar(datos: Any, fecha: str, valor: str, *, horizonte: int | None = None, dimension: str | None = None,
              explicativas: Sequence[str] = (), agregacion: str = "sum", profundidad: str = "normal",
              progreso: bool = False) -> Proyeccion:
    """Proyecta una columna mes a mes, de 12 a 60 meses, y dice cuánto se habría equivocado hasta ahora.

    La tabla puede venir por día, por comprobante o ya por mes: se agrupa sola
    con ``agregacion`` (``sum``, ``avg``, ``count``, ``min`` o ``max``). Sin
    ``horizonte`` llega hasta diciembre del próximo año. ``dimension`` proyecta
    además cada segmento (país, producto) y ``explicativas`` son columnas que
    pueden adelantar el resultado (precio, inversión, dólar).
    """
    df = _tabla(datos, "La tabla a proyectar")
    _exigir_columnas(df, [fecha, valor, dimension, *explicativas])
    if horizonte is not None and not HORIZONTE_MIN <= horizonte <= HORIZONTE_MAX:
        raise ValueError(f"El horizonte va entre {HORIZONTE_MIN} y {HORIZONTE_MAX} meses; pediste {horizonte}.")
    L.check_rows(len(df))
    # Import tardío: el motor trae los modelos, y quien sólo entrena o predice no los necesita.
    from .core.pronostico import motor

    def avisar(pct: float, msg: str) -> None:
        print(f"{pct:3.0f}%  {msg}")          # noqa: T201 - en un notebook, la salida es print

    return Proyeccion(motor.pronosticar(
        df, fecha, valor, agregacion=agregacion, horizonte=horizonte, dimension=dimension,
        explicativas=tuple(explicativas), profundidad=profundidad, progreso=avisar if progreso else None))


def cargar_proyeccion(carpeta: str | Path) -> Proyeccion:
    """Vuelve a levantar un pronóstico guardado con :meth:`Proyeccion.guardar`, sin recalcularlo."""
    archivo = _ruta_escribible(carpeta, "leer") / ARCHIVO_PRONOSTICO
    if not archivo.exists():
        raise FileNotFoundError(f"No hay un pronóstico guardado en «{archivo.parent}»: falta {ARCHIVO_PRONOSTICO}.")
    return Proyeccion(json.loads(archivo.read_text(encoding="utf-8")))


class Proyeccion:
    """El pronóstico, con lo que hace falta para leerlo en una celda y para llevárselo."""

    def __init__(self, resultado: dict[str, Any]) -> None:
        self.resultado = resultado

    def __repr__(self) -> str:                                  # pragma: no cover
        r = self.resumen()
        return f"<MV Pronóstico · {r['modelo']} · error {r['wmape']} % · hasta {r['hasta']}>"

    @cached_property
    def _tablas(self) -> dict[str, pd.DataFrame]:
        return SP.tablas(self.resultado)

    def resumen(self) -> dict[str, Any]:
        """Lo esencial: si se puede usar, qué modelo ganó, cuánto erra y qué viene."""
        r = self.resultado
        medido = r["validacion"]["holdout"] or r["validacion"]["seleccion"]
        return {
            "titulo": r["meta"]["titulo"],
            "semaforo": r["calidad"]["nivel"],
            "veredicto": f"{_SEMAFORO[r['calidad']['nivel']]}. {r['calidad']['texto']}",
            "confianza": r["calidad"]["clase"],
            "modelo": r["modelo"]["elegido"],
            "porque": r["modelo"]["porque"],
            "wmape": medido["wmape"],
            "medido_en": "meses ciegos" if r["validacion"]["holdout"] else "selección (no hubo meses ciegos)",
            **r["kpis"],
            "historia_desde": r["serie"]["desde"],
            "historia_hasta": r["serie"]["hasta"],
            "horizonte": r["horizonte"]["meses"],
            "hasta": r["horizonte"]["hasta"],
            "avisos": [a["texto"] for a in r["avisos"]],
        }

    def _meses(self, tipo: str, segmento: str | None, columnas: Sequence[str]) -> pd.DataFrame:
        m = self._tablas["pronostico_mensual"]
        if segmento is not None:
            if segmento not in set(m["segmento"]):
                raise ValueError(f"No hay un segmento «{segmento}». Los que hay: {', '.join(m['segmento'].unique())}.")
            m = m[m["segmento"] == segmento]
            columnas = [c for c in columnas if c != "segmento"]
        return m.loc[m["tipo"] == tipo, list(columnas)].reset_index(drop=True)

    def tabla(self, segmento: str | None = SP.TOTAL) -> pd.DataFrame:
        """Los últimos meses: lo real contra lo que se habría proyectado. Con ``None``, todos los segmentos."""
        return self._meses("real", segmento, [
            "periodo", "segmento", "real", "proyectado", "desvio", "desvio_pct", "inferior", "superior",
            "proyectado_un_anio_antes", "tramo"])

    def futuro(self, segmento: str | None = SP.TOTAL) -> pd.DataFrame:
        """Los meses que vienen, con su banda. Con ``None``, todos los segmentos (que no tienen banda)."""
        return self._meses("proyectado", segmento, [
            "periodo", "segmento", "proyectado", "inferior", "superior", "mismo_mes_anio_anterior", "variacion_pct",
            "respaldo"])

    def modelos(self) -> pd.DataFrame:
        """Todos los modelos que compitieron, con su error en la selección y en los meses ciegos."""
        return self._tablas["pronostico_modelos"].copy()

    def variables(self) -> pd.DataFrame:
        """En qué se apoyó el modelo (SHAP) y qué variables quedaron afuera, con el motivo."""
        return self._tablas["pronostico_variables"].copy()

    def guardar(self, carpeta: str | Path) -> Path:
        """Deja el pronóstico completo en una carpeta; se recupera con ``mv.cargar_proyeccion``."""
        ruta = _ruta_escribible(carpeta, "guardar")
        ruta.mkdir(parents=True, exist_ok=True)
        (ruta / ARCHIVO_PRONOSTICO).write_text(
            json.dumps(self.resultado, ensure_ascii=False, indent=2, default=_json_seguro), encoding="utf-8")
        return ruta

    def a_excel(self, ruta: str | Path) -> Path:
        """El informe en Excel, con gráficos. En el nivel demo lleva la hoja que lo aclara."""
        L.require("export_excel")
        return SP.a_excel(self.resultado, _ruta_escribible(ruta, "guardar"))

    def para_powerbi(self, carpeta: str | Path, formato: str = "parquet") -> dict[str, Path]:
        """Tablas, medidas DAX y modelo semántico (Direct Lake) para Power BI o Fabric."""
        L.require("scoring")
        return SP.para_powerbi(self.resultado, _ruta_escribible(carpeta, "guardar"), formato=formato)


# ────────────────────────────────────── pronóstico de un modelo semántico ────
#: La API de Power BI corta las respuestas en esta cantidad de filas, sin dar error.
TOPE_FILAS_MODELO = 100_000
#: Si el último mes trae tantos días menos que lo habitual, está a medias.
DIAS_DE_MENOS = 4
#: Cuánto puede diferir la suma de los días del total para seguir siendo una suma: una medida con ROUND no da exacto.
TOLERANCIA_SUMA = 1e-3
_REFERENCIA = re.compile(r"\s*(?:'((?:[^']|'')+)'|([^'\[\]]+?))\s*\[(.+)\]\s*")


@dataclass(frozen=True)
class _Referencia:
    """Una columna del modelo, escrita como ``Tabla[Columna]``."""
    tabla: str
    columna: str

    @property
    def sempy(self) -> str:
        simple = re.fullmatch(r"\w+", self.tabla)
        return f"{self.tabla}[{self.columna}]" if simple else "'" + self.tabla.replace("'", "''") + f"'[{self.columna}]"

    @property
    def dax(self) -> dict[str, str]:
        return {"tabla": self.tabla, "columna": self.columna}


def _referencia(texto: str, papel: str) -> _Referencia:
    m = _REFERENCIA.fullmatch(str(texto))
    if m is None:
        raise ValueError(f"«{papel}» se escribe con su tabla, como Tabla[Columna] (por ejemplo «Calendario[Fecha]»); "
                         f"llegó «{texto}».")
    return _Referencia((m[1] or m[2]).replace("''", "'"), m[3])


def _medida(texto: str) -> str:
    """El nombre pelado de una medida: acepta «Ventas», «[Ventas]» y «Tabla[Ventas]», y respeta «Ventas [USD]»."""
    m = re.fullmatch(r"(?:'(?:[^']|'')+'|[^'\[\]\s]+)?\[(.+)\]", texto.strip())
    return m[1] if m else texto.strip()


@dataclass(frozen=True)
class _PedidoModelo:
    modelo: str
    medidas: tuple[str, ...]                                 # la primera es la que se proyecta
    fecha: _Referencia
    dimension: _Referencia | None = None
    filtros: tuple[tuple[_Referencia, tuple[Any, ...]], ...] = ()
    area: str | None = None

    @property
    def alias(self) -> dict[str, Any]:
        """Con qué nombre queda cada columna: sin la tabla y sin repetidos."""
        from .core import modelo_semantico as MS
        return MS.columnas_de_salida([{"nombre": m} for m in self.medidas],
                                     [self.dimension.dax] if self.dimension else [])

    @property
    def nombres_de_medidas(self) -> list[str]:
        return [self.alias["valor"], *self.alias["explicativas"]]


def _semantic_link() -> Any:
    try:
        from sempy import fabric
    except ImportError as exc:
        raise ImportError(
            "Falta semantic-link (el paquete «sempy»), que es lo que lee modelos semánticos y viene con los notebooks de "
            "Fabric. Corré esta celda en Fabric; si ya estás ahí, instalalo con «%pip install semantic-link». Fuera de "
            "Fabric, exportá los datos y usá mv.proyectar(tabla, fecha, valor).") from exc
    return fabric


def _consultar(q: _PedidoModelo, pedir: Any) -> pd.DataFrame:
    try:
        # pd.DataFrame: sempy devuelve una subclase propia que arrastra metadatos del modelo.
        return pd.DataFrame(pedir())
    except Exception as exc:
        raise RuntimeError(
            f"El modelo «{q.modelo}» no respondió por {', '.join(f'«{m}»' for m in q.medidas)}: "
            f"{type(exc).__name__}: {str(exc)[:300]}. Revisá el nombre del modelo, de la medida y de las columnas, el "
            "área de trabajo (area=…) y tu permiso sobre el modelo.") from exc


def _evaluar(fabric: Any, q: _PedidoModelo, por: Sequence[_Referencia]) -> pd.DataFrame:
    """Las medidas agrupadas por esas columnas del modelo; sin columnas, el total."""
    crudo = _consultar(q, lambda: fabric.evaluate_measure(
        dataset=q.modelo, measure=q.medidas[0] if len(q.medidas) == 1 else list(q.medidas),
        groupby_columns=[c.sempy for c in por] or None,
        filters={c.sempy: list(v) for c, v in q.filtros} or None, workspace=q.area))
    return _nombrar(crudo, q, por)


def _nombrar(crudo: pd.DataFrame, q: _PedidoModelo, por: Sequence[_Referencia]) -> pd.DataFrame:
    """Las columnas con su alias, en orden y con las medidas como número.

    sempy a veces devuelve ``Fecha`` y a veces ``Calendario[Fecha]``, según si el
    nombre se repite. Se busca por nombre y, si no aparece, por posición: siempre
    vienen primero las columnas y después las medidas.
    """
    def partes(nombre: Any) -> tuple[str, str]:
        m = re.fullmatch(r"(?:'?([^'\[]*)'?)?\[(.+)\]", str(nombre))
        return ((m[1] or "").casefold(), m[2].casefold()) if m else ("", str(nombre).casefold())

    grupos = {q.fecha: q.alias["fecha"], **({q.dimension: q.alias["dimensiones"][0]} if q.dimension else {})}
    esperadas = [*((c.tabla.casefold(), c.columna.casefold(), grupos[c]) for c in por),
                 *(("", m.casefold(), a) for m, a in zip(q.medidas, q.nombres_de_medidas, strict=True))]
    disponibles = dict(enumerate(map(partes, crudo.columns)))
    fuera = {}
    for i, (tabla, nombre, alias) in enumerate(esperadas):
        j = next((k for k, (t, n) in disponibles.items() if n == nombre and t in ("", tabla)), None)
        if j is None and len(crudo.columns) == len(esperadas) and i in disponibles:
            j = i
        if j is None:
            if crudo.empty:
                raise ValueError(f"El modelo «{q.modelo}» no devolvió datos con esos filtros.")
            raise ValueError(f"El modelo respondió sin «{alias}». Trajo: {', '.join(map(str, crudo.columns))}.")
        disponibles.pop(j)
        fuera[alias] = crudo.iloc[:, j]
    df = pd.DataFrame(fuera)
    for m in q.nombres_de_medidas:
        numero = pd.to_numeric(df[m], errors="coerce").astype(float)
        if df[m].notna().any() and numero.isna().all():
            raise ValueError(f"La medida «{m}» devuelve texto («{df[m].dropna().iloc[0]}»), no un número: elegí la que "
                             "no está formateada.")
        df[m] = numero
    return df


def _a_fechas(serie: pd.Series, ref: _Referencia) -> pd.Series:
    if pd.api.types.is_datetime64_any_dtype(serie):
        return serie.dt.tz_localize(None)
    formato = F.detectar(serie, "fecha")                     # la columna se declaró como fecha: que un 202401 valga
    texto = serie.astype("string").str.strip()
    if formato in ("ymd", "dmy", "mdy"):
        return pd.to_datetime(texto, errors="coerce", format="mixed", dayfirst=formato == "dmy")
    digitos = texto.str.replace(r"\.0$", "", regex=True).str.replace(r"\D", "", regex=True)
    if formato in ("ym", "yyyymm"):
        return pd.to_datetime(digitos.str.replace(r"^(\d{4})(\d)$", r"\g<1>0\2", regex=True), errors="coerce",
                              format="%Y%m")
    claves = pd.to_datetime(digitos.where(digitos.str.len() == 8), errors="coerce", format="%Y%m%d")
    if len(claves) and claves.notna().sum() >= 0.95 * texto.notna().sum() > 0:       # la clave 20240131 de un calendario
        return claves
    raise ValueError(f"«{ref.sempy}» no dice año y mes («{serie.dropna().iloc[0] if serie.notna().any() else 'vacía'}»). "
                     "Pasá la columna de fecha del calendario, o una de año y mes como 2024-01.")


def _se_suma(partes: pd.Series, total: float) -> bool:
    """¿La medida del total es la suma de las partes? Se comprueba con el modelo en vez de adivinar por el nombre."""
    return bool(abs(partes.sum() - total) <= max(TOLERANCIA_SUMA * partes.abs().sum(), 1e-9))


def _por_mes_en_el_modelo(fabric: Any, q: _PedidoModelo, desde: pd.Timestamp) -> pd.DataFrame:
    """Las medidas calculadas por el modelo en cada mes entero: lo único correcto si no se suman."""
    from .core import modelo_semantico as MS
    dax = MS.consulta_dax(
        q.fecha.dax, [{"nombre": m} for m in q.medidas], [q.dimension.dax] if q.dimension else [], desde=desde.date(),
        filtros=[{**c.dax, "valores": [v.item() if isinstance(v, np.generic) else v for v in valores]}
                 for c, valores in q.filtros])
    crudo = _consultar(q, lambda: fabric.evaluate_dax(dataset=q.modelo, dax_string=dax, workspace=q.area))
    alias = [q.alias["fecha"], *q.alias["dimensiones"], *q.nombres_de_medidas]
    limpio = crudo.set_axis(MS.limpiar_columnas(crudo.columns), axis=1)
    if set(alias) - set(limpio.columns):
        raise ValueError(f"El modelo respondió otras columnas: {', '.join(map(str, crudo.columns))}.")
    df = limpio[alias].astype(dict.fromkeys(q.nombres_de_medidas, float))
    return df.assign(**{alias[0]: _a_fechas(df[alias[0]], q.fecha)})


def _sin_mes_a_medias(df: pd.DataFrame, fecha: str, dias: pd.Series, avisos: list[dict[str, str]]) -> pd.DataFrame:
    """Ya agrupado por mes no se ve que al último le faltan días: se mira en las fechas que trajo el modelo."""
    ultimo_dia = dias.groupby(dias.dt.to_period("M")).max().dt.day
    if len(ultimo_dia) < 4 or ultimo_dia.iloc[-1] >= ultimo_dia.iloc[-13:-1].median() - DIAS_DE_MENOS:
        return df
    mes = ultimo_dia.index[-1]
    avisos.append({"nivel": "info", "texto": f"El mes {mes} tiene datos hasta el día {ultimo_dia.iloc[-1]}: se dejó afuera "
                                             "para no compararlo con meses enteros."})
    return df[df[fecha] < mes.to_timestamp()]


def _leer_modelo(fabric: Any, q: _PedidoModelo) -> tuple[pd.DataFrame, _PedidoModelo, bool, list[dict[str, str]]]:
    """La serie del modelo, el pedido que quedó, si la medida se suma y los avisos.

    Sumar un margen o un conteo de clientes por día da un número que no existe.
    Por eso primero se compara la suma de los días contra el total que da el
    propio modelo: si no coincide, el valor de cada mes se le pide a él.
    """
    fecha, valor, avisos = q.alias["fecha"], q.alias["valor"], []
    solo_total = replace(q, dimension=None)
    dia = _evaluar(fabric, solo_total, [q.fecha])
    if dia.empty or dia[valor].notna().sum() == 0:
        raise ValueError(f"El modelo «{q.modelo}» no devolvió valores de «{q.medidas[0]}» para esas fechas y filtros.")
    total = _evaluar(fabric, solo_total, []).iloc[0]
    suma = {m: _se_suma(dia[m], total[m]) for m in solo_total.nombres_de_medidas}
    es_fecha = pd.api.types.is_datetime64_any_dtype(dia[fecha])
    dia[fecha] = _a_fechas(dia[fecha], q.fecha)
    if dia.loc[dia[fecha].isna(), valor].abs().sum() > 0:
        avisos.append({"nivel": "revisar", "texto": f"«{q.medidas[0]}» tiene valores sin fecha en el modelo "
                                                    f"({q.fecha.sempy} vacía): no entraron en la proyección."})
    dia = dia[dia[fecha].notna()]
    df, cortada = dia, False
    if q.dimension:
        df = _evaluar(fabric, q, [q.fecha, q.dimension]) if suma[valor] else None
        cortada = df is not None and len(df) >= TOPE_FILAS_MODELO
        if df is not None:
            df = df.assign(**{fecha: _a_fechas(df[fecha], q.fecha)}).dropna(subset=[fecha])
        if df is None or not (cortada or _se_suma(df[valor], dia[valor].sum())):
            avisos.append({"nivel": "revisar", "texto": (
                f"«{q.medidas[0]}» no se suma entre valores de «{q.dimension.columna}», así que se proyectó sólo el total. "
                f"Para ver uno, pedilo con filtros={{\"{q.dimension.sempy}\": [\"…\"]}}.")})
            df, q = dia, solo_total
    por_dia = dia[fecha].dt.to_period("M").duplicated().any()
    if por_dia and (cortada or not all(suma.values())):
        if not es_fecha:
            raise ValueError(f"Hay medidas que no se suman por día y «{q.fecha.sempy}» no es de tipo fecha, así que no se le "
                             "puede pedir el mes entero al modelo. Pasá la columna de tipo fecha del calendario, o una de "
                             "año y mes.")
        df = _sin_mes_a_medias(_por_mes_en_el_modelo(fabric, q, dia[fecha].min()), fecha, dia[fecha], avisos)
    elif cortada:
        raise ValueError(f"El modelo devolvió {len(df):,} filas y la API corta ahí: faltan datos. Filtrá con filtros=… o "
                         "elegí una dimensión con menos valores.")
    if not suma[valor]:
        avisos.append({"nivel": "info", "texto": f"«{q.medidas[0]}» no se suma: cada mes es el valor que calcula el modelo "
                                                 "semántico, y los años son el promedio de sus meses."})
    return df.reset_index(drop=True), q, suma[valor], avisos


def proyectar_modelo_semantico(modelo: str, medida: str, fecha: str, *, dimension: str | None = None,
                               explicativas: Sequence[str] = (), filtros: Mapping[str, Any] | None = None,
                               area: str | None = None, horizonte: int | None = None, agregacion: str | None = None,
                               profundidad: str = "normal", progreso: bool = False) -> Proyeccion:
    """Proyecta una medida de cualquier modelo semántico de Power BI o Fabric (corre en un notebook de Fabric).

    ``fecha`` y ``dimension`` se escriben ``"Calendario[Fecha]"``; ``medida`` y
    ``explicativas`` son nombres de medidas del modelo; ``filtros`` es
    ``{"Geografia[Pais]": ["Uruguay"]}`` y ``area``, el área de trabajo si no es
    la del notebook.

    Una medida que no se suma —un margen, un conteo de clientes— se calcula mes
    por mes adentro del modelo, nunca juntando días. Se detecta sola, comparando
    contra el total del modelo; en ese caso los años son promedios
    (``agregacion="avg"``) y no hay segmentos.
    """
    medidas = tuple(dict.fromkeys([_medida(medida), *map(_medida, explicativas)]))
    pedido = _PedidoModelo(
        modelo=modelo, medidas=medidas, fecha=_referencia(fecha, "fecha"), area=area,
        dimension=_referencia(dimension, "dimension") if dimension else None,
        filtros=tuple((_referencia(c, "filtros"), tuple(v) if isinstance(v, (list, tuple, set)) else (v,))
                      for c, v in (filtros or {}).items()))
    L.check_rows(0)                             # con la prueba vencida, que corte antes de consultar el modelo
    df, pedido, se_suma, avisos = _leer_modelo(_semantic_link(), pedido)
    alias = pedido.alias
    p = proyectar(df, alias["fecha"], alias["valor"], horizonte=horizonte, profundidad=profundidad, progreso=progreso,
                  dimension=alias["dimensiones"][0] if pedido.dimension else None, explicativas=alias["explicativas"],
                  agregacion=agregacion or ("sum" if se_suma else "avg"))
    return Proyeccion({**p.resultado, "avisos": [*avisos, *p.resultado["avisos"]]})
