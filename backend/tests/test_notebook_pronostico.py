"""El pronóstico desde un notebook: sobre una tabla y sobre cualquier modelo semántico de Fabric.

El motor se reemplaza por el ejemplo del contrato: acá se prueba qué le llega y
qué se hace con lo que devuelve. ``sempy`` tampoco está instalado; en su lugar
va un modelo semántico de mentira que evalúa las medidas de verdad —sobre las
filas de cada grupo, como DAX—, que es lo que permite ver qué pasa con un margen.
"""
from __future__ import annotations

import dataclasses
import json
import sys
import types
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from app import notebook as N
from app.core import licensing as L
from app.core.pronostico import contrato as C
from openpyxl import load_workbook

EJEMPLO = Path(__file__).parent / "datos" / "pronostico_ejemplo.json"


@pytest.fixture
def motor(monkeypatch):
    """El motor de mentira: anota con qué lo llamaron y devuelve el ejemplo."""
    from app.core.pronostico import motor as M
    llamadas = []

    def pronosticar(df, columna_tiempo, columna_valor, **k):
        llamadas.append({"df": df, "tiempo": columna_tiempo, "valor": columna_valor, **k})
        if k.get("progreso"):
            k["progreso"](50, "midiendo")
        return json.loads(EJEMPLO.read_text(encoding="utf-8"))

    monkeypatch.setattr(M, "pronosticar", pronosticar)
    return llamadas


@pytest.fixture
def ventas() -> pd.DataFrame:
    rng = np.random.default_rng(3)
    dias = pd.date_range("2023-01-01", "2025-12-31", freq="D")
    return pd.DataFrame({"fecha": np.tile(dias, 2), "pais": np.repeat(["Uruguay", "Brasil"], len(dias)),
                         "ventas": rng.integers(50, 150, 2 * len(dias)).astype(float),
                         "precio": rng.uniform(9, 11, 2 * len(dias))})


# ── sobre una tabla ─────────────────────────────────────────────────────────
def test_proyectar_le_pasa_todo_al_motor(motor, ventas):
    p = N.proyectar(ventas, "fecha", "ventas", horizonte=24, dimension="pais", explicativas=["precio"],
                    agregacion="avg", profundidad="rapida")
    k = motor[0]
    assert (k["tiempo"], k["valor"], k["horizonte"], k["dimension"], list(k["explicativas"]), k["agregacion"],
            k["profundidad"]) == ("fecha", "ventas", 24, "pais", ["precio"], "avg", "rapida")
    assert C.validar(p.resultado) == []


def test_acepta_spark_y_sin_horizonte_decide_el_motor(motor, ventas):
    class Spark:
        def toPandas(self):      # noqa: N802 - así se llama en Spark
            return ventas
    N.proyectar(Spark(), "fecha", "ventas")
    assert motor[0]["horizonte"] is None and len(motor[0]["df"]) == len(ventas)


@pytest.mark.parametrize(("cambio", "error"), [
    ({"fecha": "fechas"}, "fechas"), ({"valor": "venta"}, "«ventas»"), ({"dimension": "zona"}, "zona"),
    ({"explicativas": ["dolar"]}, "dolar"), ({"horizonte": 6}, "12 y 60"), ({"horizonte": 61}, "12 y 60")])
def test_lo_que_esta_mal_se_dice_antes_de_empezar(motor, ventas, cambio, error):
    with pytest.raises(ValueError, match=error):
        N.proyectar(ventas, **{"fecha": "fecha", "valor": "ventas", **cambio})
    assert motor == []


def test_el_progreso_se_imprime_solo_si_se_pide(motor, ventas, capsys):
    N.proyectar(ventas, "fecha", "ventas")
    assert capsys.readouterr().out == ""
    N.proyectar(ventas, "fecha", "ventas", progreso=True)
    assert "50%" in capsys.readouterr().out


def test_resumen_tablas_y_segmentos(motor, ventas):
    p = N.proyectar(ventas, "fecha", "ventas")
    r = p.resumen()
    assert r["modelo"] == p.resultado["modelo"]["elegido"]
    k = p.resultado["kpis"]
    assert (r["precision_pct"], r["proximos_12"]) == (k["precision_pct"], k["proximos_12"])
    assert r["hasta"] == p.resultado["futuro"][-1]["periodo"]
    calidad = p.resultado["calidad"]
    assert r["semaforo"] == calidad["nivel"] and r["veredicto"].endswith(calidad["texto"])
    assert len(p.tabla()) == 60 and {"periodo", "real", "proyectado", "desvio_pct"} <= set(p.tabla().columns)
    assert p.futuro()["proyectado"].tolist() == [f["valor"] for f in p.resultado["futuro"]]
    assert len(p.futuro("Brasil")) == 25 and "respaldo" in p.futuro()
    assert set(p.futuro(None)["segmento"]) == {"Total", *(s["segmento"] for s in p.resultado["segmentos"])}
    with pytest.raises(ValueError, match="Uruguay"):
        p.futuro("Perú")
    assert {m["modelo"] for m in p.resultado["ranking"]} <= set(p.modelos()["modelo"])
    assert p.variables()["importancia_pct"].iloc[0] == p.resultado["explicacion"]["variables"][0]["importancia_pct"]


def test_guardar_y_volver_a_cargar(motor, ventas, tmp_path):
    p = N.proyectar(ventas, "fecha", "ventas")
    carpeta = p.guardar(tmp_path / "pronostico")
    assert N.cargar_proyeccion(carpeta).resultado == p.resultado
    with pytest.raises(FileNotFoundError, match="pronostico.json"):
        N.cargar_proyeccion(tmp_path)


def test_excel_y_powerbi_escriben_lo_mismo_que_el_programa(motor, ventas, tmp_path):
    p = N.proyectar(ventas, "fecha", "ventas")
    assert "Resumen" in load_workbook(p.a_excel(tmp_path / "p.xlsx")).sheetnames
    s = p.para_powerbi(tmp_path / "pbi", formato="csv")
    assert s["pronostico_mensual"].suffix == ".csv" and "medidas_pronostico.dax" in s


@pytest.mark.parametrize("accion", [lambda p, r: p.guardar(r), lambda p, r: p.a_excel(r + "/p.xlsx"),
                                    lambda p, r: p.para_powerbi(r)])
def test_una_ruta_de_onelake_explica_que_hacer(motor, ventas, accion):
    p = N.proyectar(ventas, "fecha", "ventas")
    with pytest.raises(ValueError, match="notebookutils"):
        accion(p, "abfss://espacio@onelake.dfs.fabric.microsoft.com/lh/Files/mv")


def test_el_nivel_demo_topea_filas_y_no_deja_llevar_a_powerbi(motor, ventas, monkeypatch, tmp_path):
    p = N.proyectar(ventas, "fecha", "ventas")
    monkeypatch.setattr(L, "load", lambda: None)
    with pytest.raises(PermissionError, match="nivel Demo"):
        p.para_powerbi(tmp_path)
    assert "Version" in load_workbook(p.a_excel(tmp_path / "p.xlsx")).sheetnames       # se puede, con la marca
    monkeypatch.setitem(L.TIERS, "demo", dataclasses.replace(L.TIERS["demo"], max_rows=100))
    with pytest.raises(PermissionError, match="filas"):
        N.proyectar(ventas, "fecha", "ventas")
    assert len(motor) == 1


# ── sobre un modelo semántico ───────────────────────────────────────────────
class ModeloFalso:
    """Un modelo de Power BI en miniatura: cada medida se evalúa sobre las filas de su grupo, como DAX."""

    MEDIDAS = {
        "Ventas": lambda d: d["ventas"].sum(),
        "Margen %": lambda d: (d["ventas"] - d["costo"]).sum() / d["ventas"].sum(),
        "Clientes": lambda d: d["cliente"].nunique(),
        "Precio": lambda d: d["ventas"].sum() / d["unidades"].sum(),
        "Inversion": lambda d: d["ventas"].sum() * 0.1,
        "Ventas redondeadas": lambda d: round(d["ventas"].sum()),
        "Ventas de todos los paises": lambda d: d["del_dia"].drop_duplicates().sum(),
        "Solo texto": lambda d: "12 %",
    }

    def __init__(self, filas: pd.DataFrame, *, tope: int | None = None) -> None:
        self.filas, self.tope = filas, tope
        self.pedidos: list[dict] = []
        self.dax: list[str] = []

    def _medir(self, claves: list[str], medidas: list[str], filas: pd.DataFrame) -> pd.DataFrame:
        if not claves:
            return pd.DataFrame([{m: self.MEDIDAS[m](filas) for m in medidas}])
        grupos = [(k, g) for k, g in filas.groupby(claves, dropna=False)]
        return pd.DataFrame([{**dict(zip(claves, k, strict=True)), **{m: self.MEDIDAS[m](g) for m in medidas}}
                             for k, g in grupos])

    def evaluate_measure(self, dataset, measure, groupby_columns=None, filters=None, workspace=None):
        self.pedidos.append({"dataset": dataset, "measure": measure, "por": groupby_columns, "filters": filters,
                             "workspace": workspace})
        medidas = [measure] if isinstance(measure, str) else list(measure)
        filas = self.filas
        for ref, valores in (filters or {}).items():
            filas = filas[filas[ref.split("[")[1].rstrip("]")].isin(valores)]
        claves = [r.split("[")[1].rstrip("]") for r in groupby_columns or []]
        df = self._medir(claves, medidas, filas)
        return df if self.tope is None else df.head(self.tope)

    def evaluate_dax(self, dataset, dax_string, workspace=None):
        """No entiende DAX: mira qué medidas y dimensiones se citan y hace la cuenta por mes entero."""
        self.dax.append(dax_string)
        pedidas = self.pedidos[0]["measure"]
        medidas = [pedidas] if isinstance(pedidas, str) else pedidas
        filas = self.filas.assign(Mes=self.filas["Fecha"].dt.to_period("M").dt.to_timestamp())
        claves = ["Mes", *(["Pais"] if "'Geo Ventas'[Pais]" in dax_string else [])]
        df = self._medir(claves, medidas, filas[filas["Fecha"].notna()])
        return df.rename(columns=lambda c: f"[{c}]")


@pytest.fixture
def filas() -> pd.DataFrame:
    rng = np.random.default_rng(9)
    dias = pd.date_range("2023-01-01", "2025-12-31", freq="D")
    n = 2 * len(dias)
    ventas = rng.integers(50, 150, n).astype(float)
    return pd.DataFrame({"Fecha": np.tile(dias, 2), "Pais": np.repeat(["Uruguay", "Brasil"], len(dias)),
                         "ventas": ventas, "costo": ventas * rng.uniform(0.2, 0.9, n), "unidades": rng.integers(1, 9, n),
                         "cliente": rng.integers(1, 40, n)})


@pytest.fixture
def fabric(monkeypatch, filas):
    def poner(modelo: ModeloFalso) -> ModeloFalso:
        paquete = types.ModuleType("sempy")
        paquete.fabric = modelo
        monkeypatch.setitem(sys.modules, "sempy", paquete)
        monkeypatch.setitem(sys.modules, "sempy.fabric", modelo)
        return modelo
    return poner


FECHA, PAIS = "Calendario[Fecha]", "'Geo Ventas'[Pais]"


def test_una_suma_viaja_por_dia_y_con_los_nombres_limpios(motor, fabric, filas):
    m = fabric(ModeloFalso(filas))
    N.proyectar_modelo_semantico("Ventas LATAM", "Ventas", FECHA, area="Comercial", horizonte=18)
    primero = m.pedidos[0]
    assert (primero["dataset"], primero["measure"], primero["por"], primero["workspace"]) == (
        "Ventas LATAM", "Ventas", [FECHA], "Comercial")
    k = motor[0]
    assert list(k["df"].columns) == [k["tiempo"], "Ventas"] and k["valor"] == "Ventas"
    # Por día, y no ya sumado por mes: así el motor ve si el último mes está incompleto.
    assert len(k["df"]) == filas["Fecha"].nunique() and k["agregacion"] == "sum" and k["horizonte"] == 18
    assert k["df"]["Ventas"].sum() == pytest.approx(filas["ventas"].sum())
    assert m.dax == []


def test_un_margen_se_agrupa_por_mes_en_el_modelo(motor, fabric, filas):
    m = fabric(ModeloFalso(filas))
    p = N.proyectar_modelo_semantico("Ventas LATAM", "Margen %", FECHA)
    k = motor[0]
    assert len(m.dax) == 1 and "[Margen %]" in m.dax[0] and "'Calendario'[Fecha]" in m.dax[0]
    assert k["agregacion"] == "avg" and len(k["df"]) == 36
    enero = filas[filas["Fecha"].dt.strftime("%Y-%m") == "2023-01"]
    correcto = (enero["ventas"] - enero["costo"]).sum() / enero["ventas"].sum()
    ingenuo = enero.groupby("Fecha").apply(lambda d: 1 - d["costo"].sum() / d["ventas"].sum()).mean()
    assert k["df"]["Margen %"].iloc[0] == pytest.approx(correcto) and correcto != pytest.approx(ingenuo, abs=1e-6)
    assert any("no se suma" in a["texto"] for a in p.resultado["avisos"])
    assert C.validar(p.resultado) == []


def test_un_conteo_distinto_tampoco_se_suma(motor, fabric, filas):
    fabric(ModeloFalso(filas))
    N.proyectar_modelo_semantico("Ventas LATAM", "Clientes", FECHA)
    assert motor[0]["df"]["Clientes"].max() <= filas["cliente"].nunique()


def test_un_margen_por_pais_se_proyecta_solo_en_total_y_se_avisa(motor, fabric, filas):
    fabric(ModeloFalso(filas))
    p = N.proyectar_modelo_semantico("Ventas LATAM", "Margen %", FECHA, dimension=PAIS)
    assert motor[0]["dimension"] is None and len(motor[0]["df"]) == 36
    aviso = next(a["texto"] for a in p.resultado["avisos"] if "Pais" in a["texto"])
    assert "filtros" in aviso


def test_con_dimension_explicativas_y_filtros(motor, fabric, filas):
    m = fabric(ModeloFalso(filas))
    N.proyectar_modelo_semantico("Ventas LATAM", "[Ventas]", FECHA, dimension=PAIS, explicativas=["Inversion"],
                                 filtros={PAIS: "Uruguay"})
    k = motor[0]
    assert (k["dimension"], list(k["explicativas"])) == ("Pais", ["Inversion"])
    assert set(k["df"]["Pais"]) == {"Uruguay"}
    assert all(x["filters"] == {PAIS: ["Uruguay"]} and x["measure"] == ["Ventas", "Inversion"] for x in m.pedidos)


def test_una_explicativa_que_no_se_suma_obliga_a_pedir_por_mes(motor, fabric, filas):
    m = fabric(ModeloFalso(filas))
    N.proyectar_modelo_semantico("Ventas LATAM", "Ventas", FECHA, explicativas=["Precio"])
    k = motor[0]
    assert len(m.dax) == 1 and k["agregacion"] == "sum" and len(k["df"]) == 36
    enero = filas[filas["Fecha"].dt.strftime("%Y-%m") == "2023-01"]
    assert k["df"]["Precio"].iloc[0] == pytest.approx(enero["ventas"].sum() / enero["unidades"].sum())


def test_si_la_respuesta_llega_cortada_se_pide_por_mes(motor, fabric, filas, monkeypatch):
    """La API corta en 100.000 filas sin error: con muchos segmentos faltarían los últimos meses."""
    m = fabric(ModeloFalso(filas))
    monkeypatch.setattr(N, "TOPE_FILAS_MODELO", 2000)
    N.proyectar_modelo_semantico("Ventas LATAM", "Ventas", FECHA, dimension=PAIS)
    assert len(m.dax) == 1 and len(motor[0]["df"]) == 72 and motor[0]["dimension"] == "Pais"
    assert motor[0]["df"]["Ventas"].sum() == pytest.approx(filas["ventas"].sum())


def test_una_columna_de_mes_sirve_directo(motor, fabric, filas):
    f = filas.assign(AnioMes=filas["Fecha"].dt.strftime("%Y%m").astype(int))
    m = fabric(ModeloFalso(f))
    N.proyectar_modelo_semantico("Ventas LATAM", "Margen %", "Calendario[AnioMes]")
    assert m.dax == [] and len(motor[0]["df"]) == 36
    assert pd.api.types.is_datetime64_any_dtype(motor[0]["df"][motor[0]["tiempo"]])
    assert motor[0]["agregacion"] == "avg"


@pytest.mark.parametrize(("valores", "esperado"), [
    ([202401, 202402, 202403], "2024-02-01"), ([202401.0, 202402.0, np.nan, 202403.0], "2024-02-01"),
    (["2024-1", "2024-2", "2024-3"], "2024-02-01"), ([20240131, 20240229, 20240331], "2024-02-29"),
    (["31/01/2024", "29/02/2024", "31/03/2024"], "2024-02-29"), (["2024-01-31", "2024-02-29", "2024-03-31"], "2024-02-29")])
def test_las_formas_de_escribir_una_fecha(valores, esperado):
    f = N._a_fechas(pd.Series(valores), N._referencia(FECHA, "fecha"))
    assert f.iloc[1] == pd.Timestamp(esperado)


def test_una_clave_de_dia_sirve_para_sumar_pero_no_para_un_margen(motor, fabric, filas):
    f = filas.assign(FechaKey=filas["Fecha"].dt.strftime("%Y%m%d").astype(int))
    fabric(ModeloFalso(f))
    N.proyectar_modelo_semantico("Ventas LATAM", "Ventas", "Calendario[FechaKey]")
    assert motor[0]["agregacion"] == "sum" and motor[0]["df"].iloc[0, 0] == pd.Timestamp("2023-01-01")
    with pytest.raises(ValueError, match="tipo fecha"):
        N.proyectar_modelo_semantico("Ventas LATAM", "Margen %", "Calendario[FechaKey]")


def test_una_suma_redondeada_sigue_siendo_una_suma(motor, fabric, filas):
    fabric(ModeloFalso(filas.assign(ventas=filas["ventas"] + 0.4)))
    N.proyectar_modelo_semantico("Ventas LATAM", "Ventas redondeadas", FECHA)
    assert motor[0]["agregacion"] == "sum"


def test_una_medida_que_ignora_la_dimension_no_se_reparte(motor, fabric, filas):
    """Con ALL('Geo Ventas') cada país repite el total: sumarlos lo contaría una vez por país."""
    f = filas.assign(del_dia=filas.groupby("Fecha")["ventas"].transform("sum") + filas["Fecha"].rank(method="dense") * 1e-6)
    fabric(ModeloFalso(f))
    p = N.proyectar_modelo_semantico("Ventas LATAM", "Ventas de todos los paises", FECHA, dimension=PAIS)
    assert motor[0]["agregacion"] == "sum" and motor[0]["dimension"] is None
    assert any("sólo el total" in a["texto"] for a in p.resultado["avisos"])


def test_el_ultimo_mes_a_medias_de_una_medida_que_no_se_suma_se_saca(motor, fabric, filas):
    fabric(ModeloFalso(filas[filas["Fecha"] <= "2025-12-10"]))
    p = N.proyectar_modelo_semantico("Ventas LATAM", "Clientes", FECHA)
    assert motor[0]["df"].iloc[:, 0].max() == pd.Timestamp("2025-11-01")
    assert any("2025-12" in a["texto"] for a in p.resultado["avisos"])


def test_las_filas_sin_fecha_no_arruinan_la_cuenta(motor, fabric, filas):
    sueltas = filas.head(5).assign(Fecha=pd.NaT)
    fabric(ModeloFalso(pd.concat([filas, sueltas], ignore_index=True)))
    p = N.proyectar_modelo_semantico("Ventas LATAM", "Ventas", FECHA)
    assert motor[0]["agregacion"] == "sum" and motor[0]["df"].iloc[:, 0].notna().all()
    assert any("sin fecha" in a["texto"] for a in p.resultado["avisos"])


@pytest.mark.parametrize("nombres", [
    ["Fecha", "Pais", "Ventas"], ["Calendario[Fecha]", "Geo Ventas[Pais]", "Ventas"],
    ["'Calendario'[Fecha]", "'Geo Ventas'[Pais]", "[Ventas]"], ["fecha", "PAIS", "ventas"], ["a", "b", "c"]])
def test_los_nombres_de_columna_de_sempy_se_normalizan(nombres):
    q = N._PedidoModelo("m", ("Ventas",), N._referencia(FECHA, "fecha"), N._referencia(PAIS, "dimension"))
    crudo = pd.DataFrame([[pd.Timestamp("2024-01-01"), "Uruguay", Decimal("10.5")]], columns=nombres)
    df = N._nombrar(crudo, q, [q.fecha, q.dimension])
    assert df.columns.tolist() == [q.alias["fecha"], "Pais", "Ventas"]
    assert df["Ventas"].iloc[0] == 10.5 and df["Ventas"].dtype == float


def test_dos_columnas_con_el_mismo_nombre_se_distinguen():
    q = N._PedidoModelo("m", ("Ventas",), N._referencia(FECHA, "fecha"), N._referencia("Canal[Ventas]", "dimension"))
    crudo = pd.DataFrame([[pd.Timestamp("2024-01-01"), "Web", 7.0]], columns=["Fecha", "Ventas", "Ventas"])
    df = N._nombrar(crudo, q, [q.fecha, q.dimension])
    assert df.columns.is_unique and df["Ventas"].tolist() == [7.0]


def test_las_referencias_se_escriben_bien_o_se_explican():
    assert N._referencia("Calendario[Fecha]", "fecha").sempy == "Calendario[Fecha]"
    assert N._referencia("Mi Calendario[Fecha]", "fecha").sempy == "'Mi Calendario'[Fecha]"
    assert N._referencia("'D''Fecha'[Mes]", "fecha").tabla == "D'Fecha"
    with pytest.raises(ValueError, match=r"Tabla\[Columna\]"):
        N._referencia("Fecha", "fecha")


@pytest.mark.parametrize(("medida", "nombre"), [
    ("Ventas", "Ventas"), ("[Ventas]", "Ventas"), ("Medidas[Ventas]", "Ventas"), ("'Mis Medidas'[Margen %]", "Margen %"),
    ("Ventas [USD]", "Ventas [USD]")])
def test_el_nombre_de_la_medida(medida, nombre):
    assert N._medida(medida) == nombre


def test_los_errores_del_modelo_se_explican(motor, fabric, filas, monkeypatch):
    m = fabric(ModeloFalso(filas))
    with pytest.raises(ValueError, match="texto"):
        N.proyectar_modelo_semantico("Ventas LATAM", "Solo texto", FECHA)
    with pytest.raises(ValueError, match="año y mes"):
        N.proyectar_modelo_semantico("Ventas LATAM", "Ventas", "Calendario[Pais]")
    monkeypatch.setattr(m, "evaluate_measure", lambda **k: (_ for _ in ()).throw(KeyError("DatasetNotFound")))
    with pytest.raises(RuntimeError, match="Ventas LATAM.*DatasetNotFound"):
        N.proyectar_modelo_semantico("Ventas LATAM", "Ventas", FECHA)


def test_un_modelo_sin_datos_lo_dice(motor, fabric, filas):
    fabric(ModeloFalso(filas))
    with pytest.raises(ValueError, match="no devolvió"):
        N.proyectar_modelo_semantico("Ventas LATAM", "Ventas", FECHA, filtros={PAIS: ["Chile"]})


def test_sin_sempy_dice_donde_correrlo(monkeypatch, motor):
    monkeypatch.setitem(sys.modules, "sempy", None)          # así Python lo da por no instalado
    with pytest.raises(ImportError, match="Fabric"):
        N.proyectar_modelo_semantico("Ventas LATAM", "Ventas", FECHA)


def test_la_prueba_vencida_corta_antes_de_consultar_el_modelo(monkeypatch, motor, fabric, filas):
    m = fabric(ModeloFalso(filas))
    monkeypatch.setattr(L, "prueba_vencida", lambda: True)
    with pytest.raises(PermissionError, match="terminó"):
        N.proyectar_modelo_semantico("Ventas LATAM", "Ventas", FECHA)
    assert m.pedidos == []
