"""Las salidas del pronóstico: tablas planas, Excel y modelo semántico para Power BI.

Todo parte del ejemplo sintético que cumple el contrato. Lo que se cuida acá es
que ninguna salida diga un número distinto del resultado: el Excel se vuelve a
abrir y se compara celda por celda, y las medidas DAX se evalúan con su
equivalente en pandas para mostrar que «Total» no se cuenta dos veces.
"""
from __future__ import annotations

import ast
import copy
import json
import re
import zipfile
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq
import pytest
from app.core import fabric_relacionamiento as FR
from app.core import licensing as L
from app.core.pronostico import contrato as C
from app.core.pronostico import salidas as S
from openpyxl import load_workbook

EJEMPLO = Path(__file__).parent / "datos" / "pronostico_ejemplo.json"
TABLAS = {"pronostico_mensual", "pronostico_anual", "pronostico_modelos", "pronostico_hiperparametros",
          "pronostico_variables", "pronostico_correlaciones", "pronostico_segmentos", "pronostico_validacion",
          "pronostico_ficha"}
HOJAS = ["Resumen", "Real vs proyectado", "Futuro", "Por año", "Modelo elegido", "Variables", "Segmentos",
         "Metodología"]


def _ejemplo() -> dict:
    return json.loads(EJEMPLO.read_text(encoding="utf-8"))


def _minimo() -> dict:
    """Lo menos que puede traer un resultado: sin explicación, sin segmentos, sin meses ciegos."""
    r = _ejemplo()
    r.update(explicacion=None, segmentos=[], descomposicion=None, avisos=[], variables_excluidas=[])
    r["validacion"].update(holdout=None, ingenuo_holdout=None, brecha_pct=None, skill_pct=None, direccion_pct=None,
                           por_horizonte=[], cortes=[])
    r["correlaciones"] = {"variables": [], "matriz": [], "con_objetivo": [], "autocorrelacion": [], "banda_ruido": 0.3}
    r["kpis"].update(precision_pct=None, mejora_vs_ingenuo_pct=None, cobertura_banda_pct=None, sesgo_pct=None)
    r["calidad"].update(piso_ruido_pct=None, quiebre=None)
    return r


def _negativo() -> dict:
    """Un resultado neto que cruza el cero: pérdidas al principio, ganancia al final."""
    r = _ejemplo()
    def baja(x):
        return None if x is None else round(x - 1400.0, 2)
    for h in r["historico"]:
        for k in ("real", "proyectado", "proyectado_12", "inferior", "superior"):
            h[k] = baja(h[k])
    for f in r["futuro"]:
        for k in ("valor", "inferior", "superior", "anio_anterior"):
            f[k] = baja(f[k])
    return r


def _nombres_dificiles() -> dict:
    r = _ejemplo()
    r["meta"].update(titulo='=HYPERLINK("http://malo";"clic")', columna_valor='ventas "netas"')
    dificiles = ["=1+1", "+Norte", "-Sur", "@Este", 'L\'Hospitalet "centro"']
    assert len(r["segmentos"]) >= len(dificiles)
    for s, nombre in zip(r["segmentos"], dificiles, strict=False):
        s["segmento"] = nombre
    r["avisos"].append({"nivel": "info", "texto": "=2+2"})
    r["explicacion"]["variables"][0]["variable"] = "-precio"
    r["explicacion"]["variables"][1]["variable"] = "http://no-es-un-link"
    return r


VARIANTES = {"completo": _ejemplo, "minimo": _minimo, "negativo": _negativo, "dificil": _nombres_dificiles}


@pytest.fixture(params=sorted(VARIANTES))
def resultado(request) -> dict:
    r = VARIANTES[request.param]()
    assert C.validar(r) == [], "la prueba tiene que partir de un resultado que cumple el contrato"
    return r


@pytest.fixture(scope="module")
def ejemplo() -> dict:
    return _ejemplo()


# ── tablas ──────────────────────────────────────────────────────────────────
def test_estan_todas_las_tablas_aunque_no_haya_datos(resultado):
    t = S.tablas(resultado)
    assert set(t) == TABLAS
    for nombre, df in t.items():
        assert len(df.columns), nombre
        # Sin mayúsculas ni tildes ni espacios: el nombre viaja a Spark, a Delta y a DAX.
        assert all(re.fullmatch(r"[a-z][a-z0-9_]*", c) for c in df.columns), nombre


def test_los_tipos_no_dependen_de_lo_que_traiga_el_resultado():
    """Con la explicación vacía, la columna sigue siendo un número: si no, la próxima carga rompe el modelo."""
    lleno, vacio = S.tablas(_ejemplo()), S.tablas(_minimo())
    for nombre in TABLAS:
        assert lleno[nombre].dtypes.astype(str).to_dict() == vacio[nombre].dtypes.astype(str).to_dict(), nombre


def test_el_mensual_tiene_una_fila_por_mes_y_segmento(ejemplo):
    m = S.tablas(ejemplo)["pronostico_mensual"]
    assert pd.api.types.is_datetime64_any_dtype(m["periodo"])
    assert not m.duplicated(["periodo", "segmento"]).any()
    assert set(m["segmento"]) == {"Total", *(s["segmento"] for s in ejemplo["segmentos"])}
    assert set(m["tipo"]) == {"real", "proyectado"}
    total = m[m["segmento"] == "Total"]
    assert len(total) == len(ejemplo["historico"]) + len(ejemplo["futuro"])
    assert total["es_total"].all() and not m.loc[m["segmento"] != "Total", "es_total"].any()
    primero, ultimo = ejemplo["futuro"][0], ejemplo["historico"][-1]
    f = total[total["periodo"] == primero["periodo"]].iloc[0]
    assert (f["tipo"], f["proyectado"], f["inferior"], f["superior"]) == (
        "proyectado", primero["valor"], primero["inferior"], primero["superior"])
    assert pd.isna(f["real"]) and f["mes_relativo"] == 1 and f["respaldo"] == "medido"
    h = total[total["periodo"] == ultimo["periodo"]].iloc[0]
    assert (h["real"], h["proyectado"], h["proyectado_un_anio_antes"], h["desvio"], h["mes_relativo"]) == (
        ultimo["real"], ultimo["proyectado"], ultimo["proyectado_12"], ultimo["desvio"], 0)
    assert h["mismo_mes_anio_anterior"] == ejemplo["historico"][-13]["real"]


def test_real_mas_proyectado_futuro_suma_igual_que_el_anual(ejemplo):
    m = S.tablas(ejemplo)["pronostico_mensual"]
    por_anio = m[m["es_total"]].groupby(m["periodo"].dt.year)["valor"].sum()
    assert por_anio.to_dict() == pytest.approx({a["anio"]: a["total"] for a in ejemplo["anual"]}, abs=0.02)


def test_el_anual_avisa_si_un_anio_tiene_meses_que_no_estan_en_el_mensual(ejemplo, tmp_path):
    """Con siete años de historia se muestran 60 meses, pero el primer año se informa entero."""
    assert S.tablas(ejemplo)["pronostico_anual"]["en_mensual"].all()
    r = _ejemplo()
    r["anual"][0].update(real=12000.0, total=12000.0, meses_reales=12, completo=True)
    r["serie"].update(desde="2019-03-01", meses_disponibles=93)
    assert C.validar(r) == []
    assert S.tablas(r)["pronostico_anual"]["en_mensual"].tolist() == [False, *[True] * 7]
    wb = load_workbook(S.a_excel(r, tmp_path / "p.xlsx"))
    assert "meses anteriores" in wb["Por año"]["A2"].value
    assert "93 meses; se muestran los últimos 60" in wb["Resumen"]["A2"].value


def test_un_segmento_que_se_llama_total_no_se_confunde_con_el_total():
    r = _ejemplo()
    r["segmentos"][0]["segmento"] = "total"          # Power BI no distingue mayúsculas
    m = S.tablas(r)["pronostico_mensual"]
    assert not m.duplicated(["periodo", "segmento"]).any()
    nombres = [n.casefold() for n in m["segmento"].unique()]
    assert len(nombres) == len(set(nombres))
    assert m.loc[m["es_total"], "segmento"].unique().tolist() == ["Total"]


def test_un_mes_sin_dato_queda_vacio_y_no_cero():
    r = _ejemplo()
    r["historico"][40].update(real=None, desvio=None, desvio_pct=None)
    m = S.tablas(r)["pronostico_mensual"]
    fila = m[m["es_total"] & (m["periodo"] == r["historico"][40]["periodo"])].iloc[0]
    assert pd.isna(fila["real"]) and pd.isna(fila["valor"]) and fila["tipo"] == "real"


def test_modelos_hiperparametros_y_ficha_dicen_lo_del_resultado(ejemplo):
    t = S.tablas(ejemplo)
    mod = t["pronostico_modelos"].set_index("modelo")
    for c in ejemplo["modelo"]["componentes"]:
        assert mod.loc[c["modelo"], "peso_pct"] == c["peso_pct"]
    assert mod.loc[ejemplo["modelo"]["elegido"], "estado"] == "elegido"
    sin_evaluar = [m["modelo"] for m in ejemplo["ranking"] if m["estado"] == "no_evaluado"]
    assert sin_evaluar and mod.loc[sin_evaluar, "holdout_wmape"].isna().all()
    hp = t["pronostico_hiperparametros"]
    con_decimales = {(c["modelo"], k): v for c in ejemplo["modelo"]["componentes"]
                     for k, v in c["hiperparametros"].items() if isinstance(v, float) and not v.is_integer()}
    assert con_decimales, "el ejemplo tiene que traer algún hiperparámetro con decimales"
    for (modelo, parametro), v in con_decimales.items():
        fila = hp[(hp["origen"] == "componente") & (hp["modelo"] == modelo) & (hp["parametro"] == parametro)].iloc[0]
        assert fila["valor_numerico"] == v and fila["valor"] == str(v).replace(".", ",")
    assert (hp["origen"] == "ensayo").sum() == sum(len(e["hiperparametros"]) for e in ejemplo["busqueda"]["ensayos"])
    ficha = t["pronostico_ficha"].set_index("clave")
    assert ficha.loc["modelo_elegido", "valor"] == ejemplo["modelo"]["elegido"]
    assert ficha.loc["porque", "valor"] == ejemplo["modelo"]["porque"]
    assert ficha.loc["precision_pct", "numero"] == ejemplo["kpis"]["precision_pct"]
    assert ficha.loc["aviso_1", "valor"] == ejemplo["avisos"][0]["texto"]
    assert ficha.index.is_unique


def test_correlaciones_largo_y_validacion(ejemplo):
    t = S.tablas(ejemplo)
    c = t["pronostico_correlaciones"]
    n = len(ejemplo["correlaciones"]["variables"])
    assert (c["tipo"] == "matriz").sum() == n * n
    assert (c["tipo"] == "objetivo").sum() == len(ejemplo["correlaciones"]["con_objetivo"])
    v = t["pronostico_validacion"]
    ciego = v[(v["bloque"] == "resumen") & (v["tramo"] == "holdout")].iloc[0]
    h = ejemplo["validacion"]["holdout"]
    assert (ciego["wmape"], ciego["n"]) == (h["wmape"], h["n"])
    assert ciego["wmape_ingenuo"] == ejemplo["validacion"]["ingenuo_holdout"]["wmape"]
    assert (v["bloque"] == "meses_adelante").sum() == len(ejemplo["validacion"]["por_horizonte"])


def test_un_conteo_no_lleva_decimales():
    r = _ejemplo()
    def con(*reales):
        return {**r, "historico": [{**h, "real": v} for h, v in zip(r["historico"], reales, strict=False)]}
    assert [S._decimales(con(*v)) for v in ((12.0, 18.0), (12.5, 18.0), (0.3, 0.31), (1500.5, 2.0))] == [0, 3, 3, 0]


def test_no_modifica_el_resultado(tmp_path):
    r = _ejemplo()
    antes = copy.deepcopy(r)
    S.tablas(r)
    S.a_excel(r, tmp_path / "x.xlsx")
    S.para_powerbi(r, tmp_path / "pbi")
    assert r == antes


# ── Excel ───────────────────────────────────────────────────────────────────
def _celdas(ws):
    return [c for fila in ws.iter_rows() for c in fila if c.value is not None]


def _tabla_de(ws, primer_titulo: str) -> pd.DataFrame:
    """La tabla que empieza en el encabezado `primer_titulo` (columna A), hasta la primera fila vacía."""
    inicio = next(c.row for c in ws["A"] if c.value == primer_titulo)
    titulos = [c.value for c in ws[inicio] if c.value is not None]
    filas = []
    for fila in ws.iter_rows(min_row=inicio + 1, max_col=len(titulos), values_only=True):
        if fila[0] is None:
            break
        filas.append(fila)
    return pd.DataFrame(filas, columns=titulos)


def test_el_excel_trae_las_hojas_y_ninguna_celda_rota(resultado, tmp_path):
    ruta = S.a_excel(resultado, tmp_path / "sub" / "pronostico.xlsx")
    assert ruta.exists()
    wb = load_workbook(ruta)
    assert [h for h in wb.sheetnames if wb[h].sheet_state == "visible"] == HOJAS
    for ws in wb:
        for c in _celdas(ws):
            assert c.data_type != "f", f"{ws.title}!{c.coordinate} es una fórmula: {c.value!r}"
            assert c.data_type != "e", f"{ws.title}!{c.coordinate} es un error"
            if isinstance(c.value, str):
                assert c.value.strip().lower() not in ("nan", "none", "nat", "<na>", "inf"), f"{ws.title}!{c.coordinate}"
                assert "None" not in c.value and "nan" not in c.value.split(), f"{ws.title}!{c.coordinate}: {c.value}"
            assert c.hyperlink is None
        assert ws.freeze_panes, f"{ws.title} sin encabezado congelado" if ws.sheet_state == "visible" else ""


def test_los_numeros_del_excel_son_los_del_resultado(ejemplo, tmp_path):
    wb = load_workbook(S.a_excel(ejemplo, tmp_path / "p.xlsx"))
    rvp = _tabla_de(wb["Real vs proyectado"], "Mes")
    assert len(rvp) == len(ejemplo["historico"])
    for i, h in enumerate(ejemplo["historico"]):
        assert rvp.loc[i, "Mes"].strftime("%Y-%m-01") == h["periodo"]
        for titulo, campo in (("Real", "real"), ("Proyectado", "proyectado"), ("Diferencia", "desvio"),
                              ("Diferencia %", "desvio_pct"), ("Mínimo", "inferior"), ("Máximo", "superior")):
            v = rvp.loc[i, titulo]
            assert (None if pd.isna(v) else v) == h[campo], (titulo, h["periodo"])
    fut = _tabla_de(wb["Futuro"], "Mes")
    assert fut["Proyectado"].tolist() == [f["valor"] for f in ejemplo["futuro"]]
    assert fut["Mínimo"].tolist() == [f["inferior"] for f in ejemplo["futuro"]]
    anual = _tabla_de(wb["Por año"], "Año")
    assert anual["Total"].tolist() == [a["total"] for a in ejemplo["anual"]]
    assert anual["Mínimo"].tolist()[-2:] == [a["inferior"] for a in ejemplo["anual"][-2:]]
    rank = _tabla_de(wb["Modelo elegido"], "Modelo probado")
    assert rank["Modelo probado"].tolist() == [m["modelo"] for m in ejemplo["ranking"]]
    seg = _tabla_de(wb["Segmentos"], "Segmento")
    assert seg["Próximos 12 meses"].tolist() == [s["proximos_12"] for s in ejemplo["segmentos"]]


def test_el_resumen_muestra_veredicto_kpis_y_grafico(ejemplo, tmp_path):
    ws = load_workbook(S.a_excel(ejemplo, tmp_path / "p.xlsx"))["Resumen"]
    valores = [c.value for c in _celdas(ws)]
    assert ejemplo["calidad"]["texto"] in valores
    assert any(ejemplo["modelo"]["porque"] in str(v) for v in valores)
    for k in ("ultimos_12", "proximos_12", "cierre_anio", "proximo_anio", "precision_pct", "sesgo_pct"):
        assert ejemplo["kpis"][k] in valores, k
    assert len(ws._charts) == 1


def test_el_grafico_cubre_la_historia_el_futuro_y_la_banda(ejemplo, tmp_path):
    ruta = S.a_excel(ejemplo, tmp_path / "p.xlsx")
    with zipfile.ZipFile(ruta) as z:
        xml = z.read("xl/charts/chart1.xml").decode("utf-8")
    meses = len(ejemplo["historico"]) + len(ejemplo["futuro"])
    assert "<c:lineChart>" in xml and "<c:areaChart>" in xml
    assert xml.count(f"${meses + 1}</c:f>") >= 10, "cada serie tiene que llegar hasta el último mes proyectado"
    ws = load_workbook(ruta)[S.HOJA_GRAFICO]
    filas = list(ws.iter_rows(min_row=2, max_row=meses + 1, max_col=6, values_only=True))
    ultimo_real = filas[len(ejemplo["historico"]) - 1]
    assert ultimo_real[3] == ultimo_real[1], "la línea del futuro tiene que salir del último real"
    f0, primero = filas[len(ejemplo["historico"])], ejemplo["futuro"][0]
    assert f0[3] == primero["valor"]
    assert f0[4] + f0[5] == pytest.approx(primero["superior"], abs=0.01)


def test_los_textos_peligrosos_quedan_como_texto(tmp_path):
    wb = load_workbook(S.a_excel(_nombres_dificiles(), tmp_path / "p.xlsx"))
    nombres = _tabla_de(wb["Segmentos"], "Segmento")["Segmento"].tolist()
    assert nombres[:4] == ["=1+1", "+Norte", "-Sur", "@Este"]
    assert "=2+2" in [c.value for c in _celdas(wb["Resumen"])]


def test_sin_meses_ciegos_no_se_promete_un_holdout(tmp_path):
    wb = load_workbook(S.a_excel(_minimo(), tmp_path / "p.xlsx"))
    texto = " ".join(str(c.value) for ws in wb for c in _celdas(ws))
    assert "No hubo meses ciegos" in texto
    assert "sin dimensión" in " ".join(str(c.value) for c in _celdas(wb["Segmentos"]))
    assert "no trae explicación" in " ".join(str(c.value) for c in _celdas(wb["Variables"]))


def test_si_lo_explicado_no_es_lo_elegido_se_dice(tmp_path):
    """El SHAP sale de los árboles; cuando ganó otro modelo, no puede leerse como el porqué de la elección."""
    r = _ejemplo()
    r["explicacion"]["peso_en_el_modelo_pct"] = 0.0
    textos = [str(c.value) for c in _celdas(load_workbook(S.a_excel(r, tmp_path / "p.xlsx"))["Variables"])]
    assert any("no forma parte del modelo elegido" in t for t in textos)


def test_el_excel_marca_el_nivel_demo(ejemplo, tmp_path, monkeypatch):
    con_licencia = load_workbook(S.a_excel(ejemplo, tmp_path / "a.xlsx")).sheetnames
    monkeypatch.setattr(L, "load", lambda: None)
    demo = load_workbook(S.a_excel(ejemplo, tmp_path / "b.xlsx")).sheetnames
    assert "Version" in demo and "Version" not in con_licencia


def test_un_promedio_no_se_presenta_como_suma(tmp_path):
    r = _ejemplo()
    r["meta"]["agregacion"] = "avg"
    wb = load_workbook(S.a_excel(r, tmp_path / "p.xlsx"))
    assert "Total" not in _tabla_de(wb["Por año"], "Año").columns
    medidas = (S.para_powerbi(r, tmp_path / "pbi")["medidas_pronostico.dax"]).read_text(encoding="utf-8")
    assert "AVERAGE ( pronostico_mensual[real] )" in medidas and "SUM ( pronostico_mensual[real] )" not in medidas


def test_una_serie_chica_muestra_decimales(tmp_path):
    r = _ejemplo()
    for h in r["historico"]:
        h["real"] = None if h["real"] is None else round(h["real"] / 1e4, 4)
    ws = load_workbook(S.a_excel(r, tmp_path / "p.xlsx"))["Real vs proyectado"]
    celda = next(c for fila in ws.iter_rows(min_col=2, max_col=2) for c in fila if isinstance(c.value, float))
    assert celda.number_format == "#,##0.000"


# ── Power BI ────────────────────────────────────────────────────────────────
def test_powerbi_deja_tablas_medidas_carga_y_modelo(resultado, tmp_path):
    s = S.para_powerbi(resultado, tmp_path / "pbi")
    assert TABLAS <= set(s) and {"medidas_pronostico.dax", "cargar_en_lakehouse.py"} <= set(s)
    assert "Pronostico.SemanticModel/definition/model.tmdl" in s
    assert all(p.exists() for p in s.values())
    # Nada de lo que se carga puede pisar una tabla ajena del Lakehouse (un `dim_fecha` corporativo).
    assert all(n.startswith("pronostico_") for n, p in s.items() if p.suffix == ".parquet")


def test_el_modelo_semantico_cierra(resultado, tmp_path):
    s = S.para_powerbi(resultado, tmp_path / "pbi")
    raiz = tmp_path / "pbi" / "Pronostico.SemanticModel"
    archivos = {str(p.relative_to(raiz).as_posix()): p.read_text(encoding="utf-8")
                for p in raiz.rglob("*") if p.is_file()}
    assert FR.verificar_tmdl(archivos) == []
    rel = archivos["definition/relationships.tmdl"]
    assert rel.count("relationship ") == 3
    assert "fromColumn: pronostico_mensual.fecha_key\n\ttoColumn: pronostico_dim_fecha.fecha_key" in rel
    fecha = archivos["definition/tables/pronostico_dim_fecha.tmdl"]
    assert "\tdataCategory: Time" in fecha and re.search(r"column fecha\n\t\tdataType: dateTime\n\t\tisKey", fecha)
    # Una suma implícita contaría «Total» dos veces: las columnas no se suman solas, se usan las medidas.
    assert not any("summarizeBy: sum" in t for t in archivos.values())
    for t in s:
        if t.startswith("pronostico_"):
            assert f"definition/tables/{t}.tmdl" in archivos


def test_ninguna_medida_se_llama_como_una_columna_de_su_tabla(ejemplo, tmp_path):
    """Power BI rechaza el modelo entero si una medida y una columna de la misma tabla comparten nombre."""
    S.para_powerbi(ejemplo, tmp_path)
    for p in (tmp_path / "Pronostico.SemanticModel" / "definition" / "tables").glob("*.tmdl"):
        texto = p.read_text(encoding="utf-8")
        cols = {c.casefold() for c in re.findall(r"^\tcolumn (\S+)", texto, re.M)}
        med = {m.strip("'").casefold() for m in re.findall(r"^\tmeasure ('[^']+'|\S+) =", texto, re.M)}
        assert not cols & med, p.name


def test_las_dimensiones_tienen_clave_unica_y_cubren_los_hechos(resultado, tmp_path):
    s = S.para_powerbi(resultado, tmp_path / "pbi")
    m = pd.read_parquet(s["pronostico_mensual"])
    fecha, seg = pd.read_parquet(s["pronostico_dim_fecha"]), pd.read_parquet(s["pronostico_dim_segmento"])
    assert fecha["fecha_key"].is_unique and seg["segmento_key"].is_unique
    assert set(m["fecha_key"]) <= set(fecha["fecha_key"]) and set(m["segmento_key"]) == set(seg["segmento_key"])
    # Años enteros y sin huecos: es lo que pide DAX para marcarla como tabla de fechas.
    f = fecha["fecha"]
    assert (f.min().month, f.min().day, f.max().month, f.max().day) == (1, 1, 12, 31)
    assert (f.diff().dropna() == pd.Timedelta(days=1)).all()
    assert m["fecha_key"].dtype == fecha["fecha_key"].dtype


def test_el_parquet_se_puede_leer_desde_spark(resultado, tmp_path):
    """Spark no lee fechas en nanosegundos ni columnas de tipo «null» (una columna de texto toda vacía)."""
    for nombre, ruta in S.para_powerbi(resultado, tmp_path / "pbi").items():
        if ruta.suffix != ".parquet":
            continue
        for campo in pq.read_schema(ruta):
            assert "[ns]" not in str(campo.type) and str(campo.type) != "null", (nombre, campo)


def _dax_en_pandas(m: pd.DataFrame, columna: str) -> float:
    """Lo mismo que hace la medida: si «Total» está en el contexto, sólo esa fila; si no, los segmentos."""
    return m.loc[m["es_total"], columna].sum() if m["es_total"].any() else m[columna].sum()


def test_las_medidas_no_cuentan_total_dos_veces(ejemplo, tmp_path):
    s = S.para_powerbi(ejemplo, tmp_path)
    dax = s["medidas_pronostico.dax"].read_text(encoding="utf-8")
    m = pd.read_parquet(s["pronostico_mensual"])
    u12 = m[m["mes_relativo"].between(-11, 0)]
    assert _dax_en_pandas(u12, "real") == pytest.approx(ejemplo["kpis"]["ultimos_12"], abs=0.02)
    p12 = m[m["mes_relativo"].between(1, 12)]
    assert _dax_en_pandas(p12, "proyectado") == pytest.approx(ejemplo["kpis"]["proximos_12"], abs=0.02)
    dos = p12[p12["segmento"].isin(["Uruguay", "Argentina"])]
    assert _dax_en_pandas(dos, "proyectado") == pytest.approx(
        sum(x["proximos_12"] for x in ejemplo["segmentos"][:2]), abs=0.05)
    # El piso de un año a medio camino: lo real más el mínimo de lo que falta, igual que en el resultado.
    a2026 = m[m["es_total"] & (m["periodo"].dt.year == 2026)]
    piso = a2026["real"].where(a2026["tipo"] == "real", a2026["inferior"]).sum()
    assert piso == pytest.approx(next(a["inferior"] for a in ejemplo["anual"] if a["anio"] == 2026), abs=0.02)
    for nombre in ("Real", "Proyectado", "Real + Proyectado", "Mínimo", "Máximo", "Desvío %", "WMAPE",
                   "Últimos 12 meses", "Próximos 12 meses"):
        assert re.search(rf"^{re.escape(nombre)} =$", dax, re.M), nombre
    # Toda suma sobre el mensual pasa por la guarda de «Total».
    for nombre, expr in S.medidas(ejemplo).items():
        if "SUM" in expr:
            assert "pronostico_mensual[es_total] = TRUE ()" in expr, nombre


def test_la_celda_de_carga_corre_y_convierte_los_tipos(ejemplo, tmp_path):
    codigo = S.para_powerbi(ejemplo, tmp_path, formato="csv")["cargar_en_lakehouse.py"].read_text(encoding="utf-8")
    ast.parse(codigo)
    guardadas, conversiones = [], {}

    class Falso:
        """Un Spark de mentira: anota qué se convirtió y qué se guardó."""
        read = property(lambda self: self)
        write = property(lambda self: self)

        def __getattr__(self, _):
            return lambda *a, **k: self

        def csv(self, ruta):
            self.ruta = ruta
            return self

        def selectExpr(self, *e):               # noqa: N802 - así se llama en Spark
            conversiones[self.ruta] = e
            return self

        def saveAsTable(self, nombre):          # noqa: N802
            guardadas.append(nombre)

        def count(self):
            return 1

    exec(compile(codigo, "carga", "exec"), {"spark": Falso(), "print": lambda *a: None})
    assert set(guardadas) == TABLAS | {"pronostico_dim_fecha", "pronostico_dim_segmento"}
    mensual = next(v for k, v in conversiones.items() if k.endswith("pronostico_mensual.csv"))
    assert "CAST(`periodo` AS DATE) AS `periodo`" in mensual and "CAST(`real` AS DOUBLE) AS `real`" in mensual


def test_powerbi_en_csv_y_formato_desconocido(ejemplo, tmp_path):
    s = S.para_powerbi(ejemplo, tmp_path / "csv", formato="csv")
    df = pd.read_csv(s["pronostico_mensual"])
    assert len(df) == len(S.tablas(ejemplo)["pronostico_mensual"])
    with pytest.raises(ValueError, match="formato"):
        S.para_powerbi(ejemplo, tmp_path / "x", formato="xlsx")


def test_el_zip_conserva_las_carpetas_del_modelo(ejemplo, tmp_path):
    z = S.empaquetar_powerbi(ejemplo, tmp_path / "salida" / "pbi.zip")
    with zipfile.ZipFile(z) as f:
        nombres = set(f.namelist())
        assert f.testzip() is None
    assert {"pronostico_mensual.parquet", "medidas_pronostico.dax",
            "Pronostico.SemanticModel/definition/relationships.tmdl"} <= nombres
