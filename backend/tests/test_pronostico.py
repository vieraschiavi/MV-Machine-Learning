"""Pronóstico mensual: que el número que se muestra se sostenga.

Lo que fijan estas pruebas, de más a menos importante:

  1. **Nada del futuro entra al pasado.** Se cambia todo lo posterior a un corte
     y lo decidido en ese corte no se mueve.
  2. **El resultado cumple el contrato**, con cualquier forma de datos.
  3. **El mismo dato da siempre el mismo modelo**, sin depender del reloj.
  4. **Los números cierran**: segmentos con total, meses con años, SHAP con su mes.
  5. **Lo que no se puede saber se dice**, en vez de dibujar una línea segura.
"""
from __future__ import annotations

import datetime as dt
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from app.core.pronostico import arboles as A
from app.core.pronostico import contrato as C
from app.core.pronostico import datos as D
from app.core.pronostico import explicar as E
from app.core.pronostico import informe as I
from app.core.pronostico import metodos as T
from app.core.pronostico import motor as O
from app.core.pronostico import validacion as V

HOY = dt.date(2026, 12, 23)
EJEMPLO = Path(__file__).parent / "datos" / "pronostico_ejemplo.json"


def _ventas(n: int = 60, fin: str = "2026-11-01", semilla: int = 1, ruido: float = 0.03) -> pd.DataFrame:
    """Ventas sintéticas de tres países, con tendencia, estación y una inversión que empuja dos meses después."""
    r = np.random.default_rng(semilla)
    meses, i = pd.date_range(end=fin, periods=n, freq="MS"), np.arange(n)
    inversion = 50 * np.exp(np.cumsum(r.normal(0, 0.08, n)) * 0.6)
    empuje = (np.r_[inversion[:1], inversion[:1], inversion[:-2]] / 50) ** 0.6
    y = 1000 * np.exp(0.006 * i) * (1 + 0.2 * np.sin(2 * np.pi * i / 12)) * empuje * (1 + r.normal(0, ruido, n))
    partes = [pd.DataFrame({"fecha": meses, "pais": p, "ventas": y * w * (1 + r.normal(0, 0.03, n)),
                            "inversion": inversion * w}) for p, w in (("Uruguay", 0.6), ("Chile", 0.3), ("Perú", 0.1))]
    return pd.concat(partes, ignore_index=True)


@pytest.fixture(scope="module")
def completo() -> dict:
    return O.pronosticar(_ventas(), "fecha", "ventas", dimension="pais", explicativas=["inversion"], horizonte=30,
                         profundidad="rapida", hoy=HOY)


def _sola(y, fin: str = "2026-11-01", **kw) -> dict:
    df = pd.DataFrame({"fecha": pd.date_range(end=fin, periods=len(y), freq="MS"), "v": np.asarray(y, dtype=float)})
    return O.pronosticar(df, "fecha", "v", profundidad="rapida", hoy=HOY, **kw)


# ═════════════════════════════════════════════════════ el futuro no entra ════
def test_cambiar_el_futuro_no_mueve_lo_decidido_en_el_pasado():
    antes, despues = _ventas(), _ventas()
    corte = pd.Timestamp("2025-12-01")
    tarde = despues["fecha"] >= corte
    # Qué variables se admiten se revisa con la tabla entera (y sólo puede sacar información): acá entra la misma en los dos.
    r = np.random.default_rng(9)
    despues.loc[tarde, "ventas"] *= np.where(np.arange(int(tarde.sum())) % 2, 7.0, 0.1)
    despues.loc[tarde, "inversion"] *= r.uniform(0.1, 9.0, int(tarde.sum()))
    lineas = []
    for df in (antes, despues):
        p = D.desde_dataframe(df, "fecha", "ventas", dimension="pais", explicativas=["inversion"], hoy=HOY)
        assert list(p.explicativas) == ["inversion"]
        c = int((p.meses < corte).sum())
        b = V.Bosque({"": p.total, **p.segmentos}, p.explicativas, p.meses, 42)
        d = V.decidir(p.total, p.mide(), p.meses, c, 24, bosque=b, configs_arboles=A.configuraciones(5))
        lineas.append((d.pesos, d.configs, V.proyectar_con(d, p.total, p.meses, c, 24, b, list(d.configs))))
    assert lineas[0][0] == lineas[1][0] and lineas[0][1] == lineas[1][1]
    for metodo, linea in lineas[0][2].items():
        np.testing.assert_array_equal(linea, lineas[1][2][metodo], err_msg=metodo)


def test_la_limpieza_de_un_corte_no_mira_despues():
    """Un mes mal cargado se nota comparándolo con los que siguen: un corte anterior no puede saberlo."""
    y = np.tile(100.0 + np.arange(12), 4)
    y[40] = 20.0
    df = pd.DataFrame({"fecha": pd.date_range("2022-01-01", periods=48, freq="MS"), "v": y})
    p = D.desde_dataframe(df, "fecha", "v", hoy=HOY)
    assert p.corregidos == (40,)
    assert p.total.hasta(41)[40] == pytest.approx(103.0)        # relleno sólo con lo anterior
    assert p.total.hasta(48)[40] == pytest.approx(104.0)        # con el mes siguiente a la vista


def test_los_ejemplos_de_un_corte_ya_habian_pasado():
    p = D.desde_dataframe(_ventas(), "fecha", "ventas", hoy=HOY)
    f = V.Bosque({"": p.total}, {}, p.meses, 42).ejemplos(40)
    assert len(f) and (f.corte + f.h).max() <= 40 and np.isfinite(f.objetivo).all()


def test_los_hiperparametros_se_miden_con_los_cortes_que_no_los_eligieron():
    """El error de una familia usa, en cada corte, la configuración que eligen los otros: probar más no regala nada."""
    f = V.Familia("x", [{"a": 0}, {"a": 1}], [[np.array([0.0]), np.array([5.0])], [np.array([5.0]), np.array([0.0])]])

    def medir(preds):
        return [V.Tramo(0, np.array([1.0]), p, np.ones(1), 1.0) for p in preds]

    # Cada configuración es perfecta en un corte y mala en el otro: elegida con el otro corte, siempre sale la mala.
    assert V._cerrar(f, medir).error == pytest.approx(400.0)


# ══════════════════════════════════════════════════════════ el contrato ══════
def test_el_ejemplo_de_la_pantalla_cumple_el_contrato():
    assert C.validar(json.loads(EJEMPLO.read_text(encoding="utf-8"))) == []


def test_el_resultado_completo_cumple_el_contrato_y_viaja_en_json(completo):
    assert C.validar(completo) == []
    json.dumps(completo, allow_nan=False)


@pytest.mark.parametrize(("nombre", "y"), [
    ("un año justo", 100 + 10 * np.arange(12)),
    ("dos años", np.tile(np.arange(1, 13) * 10.0, 2)),
    ("con ceros", np.tile([0, 0, 50, 0, 80, 0, 0, 20, 0, 0, 0, 90.0], 4)),
    ("negativos", 50 * np.sin(np.arange(48) / 3) - 5),
    ("constante", np.full(48, 7.0)),
    ("todo cero", np.zeros(48)),
    ("arranca tarde", np.r_[np.zeros(30), 100 + np.arange(18)]),
    ("termina en cero", np.r_[100 + np.arange(36), np.zeros(14)]),
    ("enorme", np.exp(np.linspace(20, 28, 60))),
])
def test_cualquier_forma_de_serie_da_un_resultado_valido(nombre, y):
    r = _sola(y)
    assert C.validar(r) == [], nombre
    assert all(f["valor"] >= 0 for f in r["futuro"]) or min(y) < 0


def test_el_mismo_dato_da_siempre_el_mismo_resultado(completo):
    otra = O.pronosticar(_ventas(), "fecha", "ventas", dimension="pais", explicativas=["inversion"], horizonte=30,
                         profundidad="rapida", hoy=HOY)
    assert {k: v for k, v in completo.items() if k != "meta"} == {k: v for k, v in otra.items() if k != "meta"}


# ═══════════════════════════════════════════════════════════ el horizonte ════
@pytest.mark.parametrize(("ultimo", "meses"), [("2026-12-01", 12), ("2026-11-01", 13), ("2026-01-01", 23)])
def test_por_defecto_llega_a_diciembre_del_proximo_anio(ultimo, meses):
    ultimo = pd.Timestamp(ultimo)
    assert O.horizonte_por_defecto(ultimo) == meses
    fin = ultimo + pd.DateOffset(months=meses)
    assert (fin.year, fin.month) == (ultimo.year + 1, 12)


def test_las_opciones_van_de_un_anio_a_cinco():
    op = O.opciones_de_horizonte(pd.Timestamp("2026-11-01"))
    assert [o["meses"] for o in op] == [12, 13, 24, 36, 48, 60]
    assert op[1]["etiqueta"] == "Hasta diciembre de 2027" and op[-1]["hasta"] == "2031-11-01"


@pytest.mark.parametrize("h", [6, 61])
def test_un_horizonte_fuera_de_rango_se_explica(h):
    with pytest.raises(ValueError, match="entre 12 y 60"):
        _sola(100 + np.arange(36), horizonte=h)


def test_a_cinco_anios_dice_hasta_donde_midio_y_la_banda_no_se_achica():
    r = _sola(_ventas().groupby("fecha")["ventas"].sum(), horizonte=60)
    assert len(r["futuro"]) == 60 and r["horizonte"]["medido_hasta"] < 60
    assert r["futuro"][-1]["respaldo"] == "extrapolado"
    assert any("extrapolación" in a["texto"] for a in r["avisos"])
    b = V.Banda([(h, 0.02 * h) for h in range(1, 13) for _ in range(3)])
    anchos = b.ancho(np.arange(1, 61))
    assert (np.diff(anchos) >= 0).all() and anchos[-1] > anchos[11]


# ══════════════════════════════════════════════════════════ los datos ════════
def _panel(df: pd.DataFrame, **kw) -> D.Panel:
    return D.desde_dataframe(df, "fecha", "v", hoy=kw.pop("hoy", HOY), **kw)


def test_el_mes_en_curso_no_se_proyecta_como_caida():
    dias = pd.date_range("2025-01-01", "2026-12-09")
    p = _panel(pd.DataFrame({"fecha": dias, "v": 1.0}))
    assert p.meses[-1] == pd.Timestamp("2026-11-01")
    assert any("en curso" in t and "día 9" in t for _, t in p.avisos)


def test_un_mes_en_curso_tambien_se_saca_si_los_datos_son_mensuales():
    p = _panel(pd.DataFrame({"fecha": pd.date_range("2025-01-01", "2026-12-01", freq="MS"), "v": 1.0}))
    assert p.meses[-1] == pd.Timestamp("2026-11-01")


def test_un_mes_cerrado_del_pasado_se_queda():
    p = _panel(pd.DataFrame({"fecha": pd.date_range("2023-01-01", "2025-06-30"), "v": 1.0}))
    assert p.meses[-1] == pd.Timestamp("2025-06-01")


def test_las_fechas_futuras_no_son_historia():
    p = _panel(pd.DataFrame({"fecha": pd.date_range("2025-01-01", "2027-12-01", freq="MS"), "v": 1.0}))
    assert p.meses[-1] == pd.Timestamp("2026-11-01")
    assert any("fecha futura" in t for _, t in p.avisos)


def test_un_mes_sin_filas_es_un_agujero_y_no_un_cero():
    df = pd.DataFrame({"fecha": pd.date_range("2024-01-01", periods=30, freq="MS"), "v": 100.0}).drop(index=10)
    p = _panel(df)
    assert np.isnan(p.real[10]) and p.y[10] == pytest.approx(100.0) and not p.mide()[10]


def test_una_baja_que_se_repite_todos_los_anios_es_estacionalidad_y_no_un_error():
    y = np.tile([100.0] * 11 + [30.0], 4)
    p = _panel(pd.DataFrame({"fecha": pd.date_range("2022-01-01", periods=48, freq="MS"), "v": y}))
    assert p.corregidos == ()


def test_una_variable_que_es_el_objetivo_disfrazado_queda_afuera_con_su_motivo():
    df = pd.DataFrame({"fecha": pd.date_range("2023-01-01", periods=40, freq="MS"), "v": np.arange(40.0) ** 1.5})
    df["neto"], df["fijo"] = df["v"] * 0.8, 3.0
    p = _panel(df, explicativas=["neto", "fijo"])
    assert p.explicativas == {}
    assert dict(p.excluidas)["neto"].startswith("Dice casi lo mismo") and "siempre lo mismo" in dict(p.excluidas)["fijo"]


def test_un_precio_se_promedia_y_un_volumen_se_suma():
    df = pd.DataFrame({"fecha": pd.date_range("2025-01-01", periods=700), "v": 1.0})
    df["precio"], df["clics"] = np.linspace(5, 9, 700), np.arange(700) % 7
    p = _panel(df, explicativas=["precio", "clics"])
    assert p.como_se_agrupo == {"precio": "promedio", "clics": "suma"}


def test_con_menos_de_un_anio_se_dice_cuanto_falta():
    with pytest.raises(ValueError, match="11 meses cerrados y hacen falta 12"):
        _sola(np.arange(11) + 1)


@pytest.mark.parametrize("formato", ["%d/%m/%Y", "%Y-%m", "%Y-%m-%d"])
def test_las_fechas_escritas_como_texto_sirven(formato):
    df = pd.DataFrame({"fecha": pd.date_range("2024-01-01", periods=30, freq="MS").strftime(formato), "v": 1.0})
    assert _panel(df).n == 30


def test_muchos_segmentos_se_juntan_en_otros_y_cierran():
    r = np.random.default_rng(0)
    df = pd.DataFrame([(m, f"s{i:02d}", 10.0 + i + r.random()) for m in pd.date_range("2024-01-01", periods=24, freq="MS")
                       for i in range(20)], columns=["fecha", "seg", "v"])
    p = _panel(df, dimension="seg")
    assert len(p.segmentos) == D.MAX_SEGMENTOS + 1 and D.OTROS in p.segmentos
    np.testing.assert_allclose(sum(s.crudo for s in p.segmentos.values()), p.real)


# ════════════════════════════════════════════════════════ los números cierran ═
def test_los_segmentos_suman_el_total(completo):
    segs = completo["segmentos"]
    n = completo["serie"]["meses_mostrados"]
    for i, f in enumerate(completo["futuro"]):
        assert sum(s["proyectado"][n + i] for s in segs) == pytest.approx(f["valor"], abs=0.05)
    assert sum(s["participacion_pct"] for s in segs) == pytest.approx(100, abs=0.3)


def test_los_anios_son_la_suma_de_sus_meses(completo):
    a26 = next(a for a in completo["anual"] if a["anio"] == 2026)
    reales = sum(h["real"] for h in completo["historico"] if h["periodo"].startswith("2026"))
    dic = next(f["valor"] for f in completo["futuro"] if f["periodo"] == "2026-12-01")
    assert (a26["meses_reales"], a26["meses_proyectados"], a26["completo"]) == (11, 1, True)
    assert a26["total"] == pytest.approx(reales + dic, abs=0.05)
    assert completo["kpis"]["cierre_anio"] == a26["total"] and completo["kpis"]["proximo_anio_etiqueta"] == "2027"


def test_un_precio_no_se_suma_por_anio():
    r = _sola(100 + np.arange(36.0), agregacion="avg")
    assert r["kpis"]["ultimos_12"] == pytest.approx(np.mean(100 + np.arange(24, 36.0)), abs=0.01)
    assert any("promedios" in a["texto"] for a in r["avisos"])


def test_un_margen_no_sale_escalonado():
    """Con dos decimales, un margen de 0,30 sólo podía valer 0,29, 0,30 o 0,31."""
    y = 0.30 + 0.02 * np.sin(np.arange(48) / 2) + np.random.default_rng(4).normal(0, 0.002, 48)
    r = _sola(y, agregacion="avg")
    assert len({h["real"] for h in r["historico"]}) > 40
    assert r["historico"][-1]["real"] == pytest.approx(y[-1], abs=1e-5)
    assert [D.decimales(np.array([v])) for v in (0.3, 5.0, 1234.5, 1e9, 0.0)] == [5, 4, 2, 2, 2]


def test_la_frase_y_la_tarjeta_redondean_igual():
    """El navegador muestra 3,55 como 3,6: si la frase dijera 3,5, el tablero se contradeciría."""
    assert [I._p(v) for v in (3.55, 0.05, 12.0, 8.25)] == ["3,6 %", "0,1 %", "12,0 %", "8,3 %"]


def test_shap_explica_exactamente_lo_que_dijo_el_modelo(completo):
    x = completo["explicacion"]
    for m in x["por_mes"]:
        assert m["base"] + sum(c["valor"] for c in m["contribuciones"]) == pytest.approx(m["resultado"], abs=0.2)
    assert sum(v["importancia_pct"] for v in x["variables"]) <= 100.5
    peso = next((c["peso_pct"] for c in completo["modelo"]["componentes"] if c["modelo"] == A.ARBOLES), 0.0)
    assert x["peso_en_el_modelo_pct"] == peso


def test_el_historico_muestra_lo_dicho_antes_de_que_pasara(completo):
    con = [h for h in completo["historico"] if h["proyectado"] is not None]
    assert len(con) >= 24 and {h["meses_antes"] for h in con} == {1, 2, 3}
    assert sum(h["tramo"] == "holdout" for h in con) == 12
    for h in con:
        assert h["desvio"] == pytest.approx(h["proyectado"] - h["real"], abs=0.02)


def test_los_pesos_del_modelo_suman_cien(completo):
    assert sum(c["peso_pct"] for c in completo["modelo"]["componentes"]) == pytest.approx(100, abs=0.3)
    estados = [f["estado"] for f in completo["ranking"]]
    assert estados.count("elegido") == 1


def test_la_tabla_y_el_motivo_cuentan_la_misma_historia(completo):
    """El método que el texto llama «el que menos erró» es el de menor error de la tabla, y nadie descartado erró menos
    que uno elegido (salvo la vara, que no entra al promedio)."""
    filas = [f for f in completo["ranking"] if f["seleccion_wmape"] is not None and f["familia"] != "ensamble"]
    mejor = min(filas, key=lambda f: f["seleccion_wmape"])
    assert f"«{mejor['modelo'].split(' (')[0]}»" in completo["modelo"]["porque"]
    if completo["modelo"]["politica"] == V.PROMEDIO:
        dentro = [f["seleccion_wmape"] for f in filas if f["estado"] == "componente"]
        fuera = [f["seleccion_wmape"] for f in filas if f["estado"] == "descartado" and f["modelo"] != T.INGENUO]
        assert not fuera or max(dentro) <= min(fuera)


# ═══════════════════════════════════════════════════════ lo que no se sabe ═══
def test_una_serie_con_forma_le_gana_a_repetir_el_anio_anterior():
    i = np.arange(72)
    r = _sola(1000 * np.exp(0.01 * i) * (1 + 0.25 * np.sin(2 * np.pi * i / 12)) * (1 + np.random.default_rng(3).normal(0, 0.02, 72)))
    assert r["calidad"]["clase"] == "ALTA" and r["validacion"]["skill_pct"] > 50
    assert r["validacion"]["holdout"]["wmape"] < 5


def test_puro_ruido_no_se_vende_como_confiable():
    y = np.random.default_rng(5).lognormal(0, 0.9, 60) * 100
    r = _sola(y)
    assert r["calidad"]["clase"] in ("BAJA", "NO_PROYECTABLE") and r["calidad"]["nivel"] != "ok"


def test_sin_historia_para_medir_no_hay_precision_que_mostrar():
    r = _sola(100 + 10 * np.arange(20.0))
    assert r["validacion"]["holdout"] is None and r["kpis"]["precision_pct"] is None
    assert r["calidad"]["clase"] != "ALTA"


def test_un_salto_de_nivel_se_avisa():
    r = _sola(np.r_[np.full(36, 100.0), np.full(14, 260.0)] + np.random.default_rng(1).normal(0, 3, 50))
    assert r["calidad"]["quiebre"] and "salto de nivel" in r["calidad"]["quiebre"]


def test_la_correlacion_encuentra_el_rezago_y_no_inventa():
    r = np.random.default_rng(2)
    n = 84
    x = np.exp(np.cumsum(r.normal(0, 0.1, n)))
    y = 100 * np.r_[x[:1], x[:1], x[:1], x[:-3]] ** 0.8 * np.exp(r.normal(0, 0.02, n))
    ruido = np.exp(r.normal(0, 0.2, n))
    df = pd.DataFrame({"fecha": pd.date_range(end="2026-11-01", periods=n, freq="MS"), "v": y, "empuje": x, "ruido": ruido})
    p = _panel(df, explicativas=["empuje", "ruido"])
    con = {c["variable"]: c for c in E.correlaciones(p, "v")[0]["con_objetivo"]}
    assert con["empuje"]["rezago"] == 3 and con["empuje"]["significativa"] and con["empuje"]["correlacion"] > 0.8
    assert not con["ruido"]["significativa"]


# ═════════════════════════════════════════════════════════════ métodos ═══════
@pytest.mark.parametrize("m", T.CATALOGO, ids=lambda m: m.nombre)
def test_cada_metodo_sigue_una_serie_sin_ruido(m):
    n, h = 72, 12
    meses, i = pd.date_range("2019-01-01", periods=n, freq="MS"), np.arange(n + h)
    y = 500 * (1 + 0.3 * np.sin(2 * np.pi * i / 12))
    mejor = min(np.abs(T.proyectar(m.nombre, y[:n], h, meses, c) - y[n:]).sum() / y[n:].sum() for c in m.configuraciones())
    assert mejor < 0.03, m.nombre


def test_la_estacion_no_se_confunde_con_la_tendencia():
    """En una serie que sólo crece, diciembre no es estacional por estar al final."""
    indice, _ = T._estacional(100 * 1.02 ** np.arange(60))
    np.testing.assert_allclose(indice, 1.0, atol=0.01)


def test_la_busqueda_se_cuenta_en_configuraciones_y_no_en_segundos():
    assert A.configuraciones(14) == A.configuraciones(14)
    assert A.configuraciones(14)[:6] == A.configuraciones(6)
    assert len({tuple(c.values()) for c in A.configuraciones(40)}) == 40


# ═══════════════════════════════════════════════════════════════ la API ══════
@pytest.fixture(scope="module")
def dataset(tmp_root) -> str:
    from app.core import storage
    ruta = tmp_root / "ventas_pronostico.csv"
    df = _ventas(48, fin="2025-12-01")
    df["fecha"] = df["fecha"].dt.strftime("%Y-%m-%d")
    df.to_csv(ruta, index=False, sep=";")
    return storage.ingest_file(ruta, "ventas_pronostico").id


def _esperar(client, job: dict) -> dict:
    for _ in range(600):
        j = client.get(f"/api/jobs/{job['id']}").json()
        if j["status"] in ("terminado", "error"):
            return j
        time.sleep(0.1)
    raise AssertionError("el trabajo no terminó")


def test_la_api_sugiere_con_que_empezar(client, dataset):
    c = client.get(f"/api/pronostico/columnas/{dataset}").json()
    assert c["sugerido"]["tiempo"] == "fecha" and c["sugerido"]["valor"] == "ventas"
    assert c["sugerido"]["explicativas"] == ["inversion"] and c["categoricas"] == [{"nombre": "pais", "valores": 3}]
    assert c["horizonte"]["por_defecto"] == 12 and c["horizonte"]["minimo"] == 12 and c["horizonte"]["maximo"] == 60


def test_sin_columnas_numericas_se_proyectan_las_filas(client, tmp_root):
    from app.core import storage
    ruta = tmp_root / "reclamos.csv"
    meses = pd.date_range("2022-01-01", periods=40, freq="MS")
    filas = [(f"{m:%Y-%m}-{d:02d}", "web" if d % 2 else "local") for i, m in enumerate(meses) for d in range(1, 8 + i % 12)]
    pd.DataFrame(filas, columns=["fecha", "canal"]).to_csv(ruta, index=False)
    ds = storage.ingest_file(ruta, "reclamos").id
    assert client.get(f"/api/pronostico/columnas/{ds}").json()["sugerido"]["agregacion"] == "count"
    cuerpo = {"dataset_id": ds, "columna_valor": None, "agregacion": "count", "profundidad": "rapida"}
    j = _esperar(client, client.post("/api/pronostico", json=cuerpo).json())
    assert j["status"] == "terminado", j["error"]
    r = client.get(f"/api/pronostico/{j['result']['id']}").json()
    assert C.validar(r) == [] and r["historico"][0]["real"] == 7


def test_la_api_proyecta_guarda_y_borra(client, dataset):
    j = _esperar(client, client.post("/api/pronostico", json={"dataset_id": dataset, "profundidad": "rapida"}).json())
    assert j["status"] == "terminado", j["error"]
    pid = j["result"]["id"]
    r = client.get(f"/api/pronostico/{pid}").json()
    assert C.validar(r) == [] and r["meta"]["dataset_id"] == dataset
    assert pid in [x["id"] for x in client.get("/api/pronostico").json()]
    assert client.delete(f"/api/pronostico/{pid}").status_code == 200
    assert client.get(f"/api/pronostico/{pid}").status_code == 404


@pytest.mark.parametrize(("cuerpo", "codigo"), [
    ({"horizonte": 6}, 422), ({"horizonte": 61}, 422), ({"columna_valor": "no_existe"}, 400),
    ({"dataset_id": "ds_nada"}, 404), ({"profundidad": "infinita"}, 422)])
def test_un_pedido_mal_formado_se_corta_antes_de_encolar(client, dataset, cuerpo, codigo):
    assert client.post("/api/pronostico", json={"dataset_id": dataset} | cuerpo).status_code == codigo


@pytest.mark.parametrize("pid", ["pron_no", "..%2F..%2Fsecreto", "mdl_123"])
def test_un_id_raro_no_sale_de_la_carpeta(client, pid):
    assert client.get(f"/api/pronostico/{pid}").status_code == 404
