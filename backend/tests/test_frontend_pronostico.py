"""La pantalla del pronóstico: lo que tiene que seguir siendo cierto sin abrir un navegador.

El dibujo se revisa a ojo; acá se cuida lo que se rompe callado. Que cada valor
que el contrato permite tenga su palabra en los tres idiomas (una clave armada
en tiempo de ejecución no la ve la prueba general), que nada del servidor entre
como HTML y que el token no quede guardado en ningún lado.
"""
from __future__ import annotations

import ast
import datetime as dt
import json
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from app.core import ask, automl, dashboards, explain, metrics, zoo
from app.core import modelo_semantico as MS
from app.core.pronostico import arboles as A
from app.core.pronostico import contrato as C
from app.core.pronostico import informe
from app.core.pronostico import metodos as T
from app.core.pronostico.motor import pronosticar

FRONT = Path(__file__).resolve().parents[2] / "frontend" / "assets"
VISTA = FRONT / "js" / "views" / "pronostico"
MODULOS = sorted(VISTA.glob("*.js"))
IDIOMAS = ["es", "en", "pt"]


def _pron(lang: str) -> dict[str, str]:
    return json.loads((FRONT / "i18n" / f"{lang}.json").read_text(encoding="utf-8"))["pron"]


def _codigo() -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in [*MODULOS, FRONT / "js" / "views" / "proyeccion.js"])


def test_los_modulos_de_la_vista_estan_y_ninguno_se_va_de_tamano():
    nombres = {p.stem for p in MODULOS}

    assert {"completa", "rapida", "formulario", "semantico", "paneles", "graficos"} <= nombres
    for p in MODULOS:
        assert len(p.read_text(encoding="utf-8").splitlines()) < 400, p.name


@pytest.mark.parametrize("lang", IDIOMAS)
def test_cada_valor_del_contrato_tiene_su_texto(lang):
    textos = _pron(lang)
    esperadas = (
        [f"clase_{c.lower()}" for c in C.CLASES] + [f"respaldo_{r}" for r in C.RESPALDOS]
        + [f"estado_{e}" for e in C.ESTADOS] + [f"nivel_{n}" for n in ("info", "revisar", "alerta")]
        + [f"dir_{d}" for d in ("sube", "baja", "mixta")] + [f"prof_{p}" for p in ("rapida", "normal", "profunda")]
        + [f"agg_{a}" for a in ("sum", "avg", "count", "min", "max")])

    assert not [k for k in esperadas if k not in textos]


def test_toda_clave_escrita_en_la_vista_existe_aunque_vaya_en_un_condicional():
    usadas = set(re.findall(r"'pron\.([a-z_0-9]+)'", _codigo()))

    assert len(usadas) > 200
    assert not usadas - set(_pron("es"))


@pytest.mark.parametrize("lang", ["en", "pt"])
def test_las_traducciones_conservan_los_huecos_del_castellano(lang):
    huecos = lambda s: set(re.findall(r"\{(\w+)\}", s))  # noqa: E731
    es, otro = _pron("es"), _pron(lang)

    assert not [k for k in es if huecos(es[k]) != huecos(otro[k])]


def test_nada_del_servidor_entra_como_html():
    codigo = _codigo()

    assert "innerHTML" not in codigo and "insertAdjacentHTML" not in codigo
    assert not re.search(r"\{\s*html:|,\s*html:", codigo), "`el(…, {html})` escribe HTML sin escapar"


def test_el_token_va_en_un_campo_de_contrasena_y_no_se_guarda():
    js = (VISTA / "semantico.js").read_text(encoding="utf-8")

    assert "type: 'password'" in js
    assert "token.value = ''" in js, "el campo se vacía apenas se usa"
    assert "localStorage" not in js and "sessionStorage" not in js


def test_los_colores_del_pronostico_existen_en_los_dos_temas():
    css = (FRONT / "css" / "app.css").read_text(encoding="utf-8").split("/* ── Pronóstico mensual")[1]
    claro, oscuro = css.split('[data-theme="dark"] {')[:2]
    variables = lambda s: set(re.findall(r"(--pron-[\w-]+):", s))  # noqa: E731

    assert variables(claro) == variables(oscuro.split("}")[0])
    usadas = set(re.findall(r"var\((--pron-[\w-]+)\)", css + _codigo()))
    assert usadas <= variables(claro)


def test_cada_muestra_de_la_leyenda_tiene_su_estilo():
    """La leyenda y el gráfico comparten clase: sin estilo, la muestra sale negra."""
    css = (FRONT / "css" / "app.css").read_text(encoding="utf-8")
    clases = set(re.findall(r"class: '(pron-(?:l|r)-[\w-]+)'", _codigo()))
    clases |= {f"pron-r-{t}" for t in ("banda", "ciego", "barra-real", "mas", "menos", "hueca", "acf", "acf-ruido")}

    assert not [c for c in clases if f".{c}" not in css]


# ─────────────────────────── modelo semántico: la pantalla contra la API ────

def _texto(nombre: str) -> dict:
    return {"name": nombre, "dataType": "string", "sourceColumn": nombre}


MODELO = {"name": "Ventas", "model": {
    "tables": [
        {"name": "Calendario", "columns": [{"name": "Fecha", "dataType": "dateTime", "sourceColumn": "Fecha"}]},
        {"name": "Cliente", "columns": [{"name": "ClienteId", "dataType": "int64", "sourceColumn": "ClienteId"},
                                        *map(_texto, ("País", "Canal", "Segmento", "Marca"))]},
        {"name": "Ventas", "columns": [
            {"name": "Fecha", "dataType": "dateTime", "sourceColumn": "Fecha"},
            {"name": "ClienteId", "dataType": "int64", "sourceColumn": "ClienteId"},
            {"name": "Importe", "dataType": "double", "sourceColumn": "Importe"},
            {"name": "Costo", "dataType": "double", "sourceColumn": "Costo"},
            {"name": "Unidades", "dataType": "double", "sourceColumn": "Unidades"}],
         "measures": [
            {"name": "Venta neta", "expression": "SUM(Ventas[Importe])"},
            {"name": "Unidades vendidas", "expression": "SUM(Ventas[Unidades])"},
            {"name": "Margen %", "expression": "DIVIDE(SUM(Ventas[Importe]) - SUM(Ventas[Costo]), SUM(Ventas[Importe]))"},
            {"name": "Clientes", "expression": "DISTINCTCOUNT(Ventas[ClienteId])"}]}],
    "relationships": [
        {"name": "r1", "fromTable": "Ventas", "fromColumn": "Fecha", "toTable": "Calendario", "toColumn": "Fecha"},
        {"name": "r2", "fromTable": "Ventas", "fromColumn": "ClienteId", "toTable": "Cliente", "toColumn": "ClienteId"}]}}


def _en_node(cuerpo: str, archivo: str | Path = "catalogo.js", **datos):
    """Corre un módulo de la pantalla de verdad. Sólo los que son puros: no hace falta un navegador."""
    node = shutil.which("node")
    if not node:
        pytest.skip("sin node no se puede ejecutar el JavaScript de la pantalla")
    modulo = (VISTA / archivo).read_text(encoding="utf-8")
    programa = f"{modulo}\nconst D = {json.dumps(datos)};\nconst r = (() => {{ {cuerpo} }})();\nconsole.log(JSON.stringify(r));"
    p = subprocess.run([node, "--input-type=module", "-"], input=programa, capture_output=True, text=True, encoding="utf-8",
                       timeout=60)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


@pytest.fixture(scope="module")
def catalogo() -> dict:
    return MS.leer_bytes("model.bim", json.dumps(MODELO).encode())


ELEGIR = "const op = opcionesDe(D.modelo); const e = eleccionInicial(D.modelo, op);"


def test_con_una_medida_que_suma_entran_dos_dimensiones_de_las_sugeridas(catalogo):
    assert len(catalogo["sugerido"]["dimensiones"]) > 2, "el modelo de prueba tiene que sugerir de más"

    r = _en_node(f"{ELEGIR} return cuerpoConsulta(e);", modelo=catalogo)

    assert r["medidas"][0]["nombre"] == catalogo["sugerido"]["medida"]["nombre"] == "Venta neta"
    assert r["dimensiones"] == catalogo["sugerido"]["dimensiones"][:2]


@pytest.mark.parametrize("medida", ["Margen %", "Clientes"])
def test_con_una_medida_que_no_suma_no_entra_ninguna_dimension_y_si_se_marca_avisa(catalogo, medida):
    r = _en_node(f"""{ELEGIR}
        e.medida = juntar('Ventas', D.medida);
        e.dimensiones = dimensionesDeEntrada(D.modelo, op, e.medida);
        const solas = e.dimensiones.size, antes = totalEsPromedio(e, op);
        e.dimensiones.add(juntar('Cliente', 'Canal'));
        return {{ solas, antes, despues: totalEsPromedio(e, op) }};""", modelo=catalogo, medida=medida)

    assert r == {"solas": 0, "antes": False, "despues": True}


def test_no_suman_lleva_los_nombres_de_salida_y_no_los_de_la_medida(catalogo):
    """«Canal» es una dimensión y también una medida: la columna de salida sale con otro nombre."""
    elegir = """const op = opcionesDe(D.modelo); const k = (n) => juntar('Ventas', n);
        op.noSuman.add(k('Canal'));
        const e = { fecha: juntar('Calendario', 'Fecha'), medida: k('Margen %'), meses: 72,
          dimensiones: new Set([juntar('Cliente', 'Canal')]), explicativas: new Set([k('Venta neta'), k('Canal'), k('Clientes')]) };"""
    pedido = _en_node(f"{elegir} return cuerpoConsulta(e);", modelo=catalogo)
    columnas = MS.columnas_de_salida(pedido["medidas"], pedido["dimensiones"])

    r = _en_node(f"{elegir} return consultaLista({{ dax: 'EVALUATE', columnas: D.columnas }}, e, op);",
                 modelo=catalogo, columnas=columnas)

    assert columnas["explicativas"][1] != "Canal"
    assert r["no_suman"] == [columnas["valor"], *columnas["explicativas"][1:]]
    assert r["nombres"] == [columnas["fecha"], columnas["valor"], *columnas["dimensiones"], *columnas["explicativas"]]


def test_la_consulta_que_arma_la_pantalla_la_acepta_la_api(catalogo):
    from app.api.modelo_semantico import ConsultaBody, consulta

    pedido = _en_node(f"{ELEGIR} return cuerpoConsulta(e);", modelo=catalogo)
    r = consulta(ConsultaBody(**pedido))

    assert r["dax"].count("EVALUATE") == 1
    assert set(r["columnas"]) == {"fecha", "valor", "dimensiones", "explicativas"}


def test_los_avisos_del_origen_se_muestran_desde_el_dataset():
    js = (VISTA / "completa.js").read_text(encoding="utf-8")

    assert "?.origin" in js and ".avisos" in js, "«vino cortado» tiene que seguir a la vista al recargar"
    assert "no_suman: consulta.no_suman" in (VISTA / "semantico.js").read_text(encoding="utf-8")


# ───────────────────────────────────────────── lo que no se suma, en el año ────

@pytest.mark.parametrize(("agregacion", "real", "proyectado", "total"), [("sum", 330.0, 29.0, 359.0), ("avg", 0.30, 0.24, 0.295)])
def test_las_dos_partes_de_un_anio_dan_su_total_tambien_cuando_es_un_promedio(agregacion, real, proyectado, total):
    """Con un margen, apilar 0,30 real y 0,24 proyectado dibujaba un año de 0,54."""
    partes = _en_node("return partesDelAnio(D.anio, seSuma({ meta: { agregacion: D.agregacion } }));", "cuentas.js", agregacion=agregacion,
                      anio={"real": real, "proyectado": proyectado, "meses_reales": 11, "meses_proyectados": 1})

    assert sum(partes) == pytest.approx(total)


def test_el_resumen_por_mes_sigue_a_la_columna_elegida():
    r = _en_node("""const n = ['Margen %'];
        return [agregacionAl('Venta', 'Margen %', 'sum', n), agregacionAl('Margen %', 'Venta', 'avg', n),
          agregacionAl('Venta', 'Costo', 'avg', n), agregacionAl('Venta', 'Margen %', 'max', n)];""", "cuentas.js")

    assert r == ["avg", "sum", "avg", "max"], "sólo cambia lo que quedaría mal; lo elegido a mano se respeta"


# ── lo que escribe el motor, en el idioma de la pantalla ─────────────────────
MOTOR = Path(C.__file__).parent
TRADUCTOR = FRONT / "js" / "idioma_motor.js"
CASTELLANO = {"en": r"\b(el|los|las|que|con|del|meses|años?|una|para|por|más|erró|mes)\b",
              "pt": r"\b(el|los|las|del|años?|una|erró|más|hay|según|y)\b"}


def _traducidos(textos: list[str], lang: str) -> list[str]:
    return _en_node("return D.textos.map((x) => traducir(x, D.lang));", TRADUCTOR, textos=textos, lang=lang)


def _frases(archivo: Path, *funciones: str) -> list[str]:
    """Los pedazos de texto fijo que un archivo (o sólo esas funciones) puede escribir en un resultado o en el avance.
    Quedan afuera los errores de la API (`raise ValueError`), el SQL, la documentación y la descripción de cada método."""
    describe = {m.que_hace for m in T.CATALOGO}
    sql = re.compile(r"\b(CAST|SELECT|FROM|DISTINCT|NULL|AS|ORDER|HAVING|GROUP|seg|min\()|[_|\\]")
    arbol = ast.parse(archivo.read_text(encoding="utf-8"))
    raices = [n for n in ast.walk(arbol) if isinstance(n, ast.FunctionDef) and n.name in funciones] if funciones else [arbol]
    assert len(raices) == (len(funciones) or 1), f"{archivo.name}: cambió de nombre alguna de {funciones}"
    nodos = [n for r in raices for n in ast.walk(r)]
    aparte = {id(h) for n in nodos if isinstance(n, ast.Raise) and "NoAplicable" not in ast.dump(n) for h in ast.walk(n)}
    aparte |= {id(n.value) for n in nodos if isinstance(n, ast.Expr)}
    frases = [parte.strip() for n in nodos if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in aparte
              and n.value not in describe and not sql.search(n.value) for parte in re.split(r"\d+", n.value)]
    return [f for f in frases if " " in f and re.search(r"[a-záéíóúñ]{3}", f)]


def _frases_del_motor() -> list[str]:
    return [f for a in ("informe", "validacion", "datos", "explicar", "arboles", "metodos", "motor") for f in _frases(MOTOR / f"{a}.py")]


def _frases_del_recorrido() -> list[str]:
    """Lo que escriben calidad, preparación, entrenamiento y resultados."""
    core = MOTOR.parent
    return [*_frases(core / "profiling.py", "quality_report"), *_frases(core / "etl.py", "propose", "audit_leakage"),
            *_frases(core / "explain.py", "explain_model", "_shap", "_narrative"),
            *_frases(core / "automl.py", "optimize_family", "_task_label", "_feature_selection", "_verdict"),
            *_frases(core / "ingenieria.py", "claves", "_pk_compuesta", "_verificaciones")]


@pytest.mark.parametrize("frases", [_frases_del_motor, _frases_del_recorrido])
def test_toda_frase_que_escribe_el_servidor_tiene_su_fila(frases):
    """Un aviso nuevo sin traducir aparecería en castellano en medio de la pantalla en inglés."""
    filas = "\n".join(_en_node("return FILAS.map((f) => f[0]);", TRADUCTOR))
    assert len(frases()) > 50

    assert [f for f in frases() if f not in filas] == []


@pytest.mark.parametrize("columna", [1, 2])
def test_cada_fila_conserva_sus_huecos(columna):
    filas = _en_node("return FILAS;", TRADUCTOR)

    assert [f[0] for f in filas if sorted(re.findall(r"\{\d\}", f[0])) != sorted(re.findall(r"\{\d\}", f[columna]))] == []
    assert len({f[0] for f in filas}) == len(filas), "una frase repetida: la segunda no se usa nunca"


@pytest.mark.parametrize("lang", ["en", "pt"])
def test_los_nombres_de_metodos_variables_y_ajustes_tienen_traduccion(lang):
    cortos = [m.nombre for m in T.CATALOGO if m.nombre not in ("Theta", "SARIMA")] + [x for v in A.VARIABLES.values() for x in v]
    cortos += [informe._parametro(k) for k in A.ESPACIO] + [informe._parametro(k) for m in T.CATALOGO for k in m.grilla]
    iguales = {"en": set(), "pt": {"motor", "ritmo que conserva", "escala", "Últimos 3 meses", "Últimos 6 meses"}}[lang]

    assert {f for f, x in zip(cortos, _traducidos(cortos, lang), strict=True) if f == x} - iguales == set()


@pytest.mark.parametrize("lang", ["en", "pt"])
def test_un_resultado_de_verdad_no_deja_castellano(lang, resultados):
    """De punta a punta: el motor corre y ningún texto suyo queda en castellano. Los datos de la persona no se tocan."""
    for r in resultados:
        otro = _en_node("return enIdioma(D.r, D.lang);", TRADUCTOR, r=r, lang=lang)
        textos = [otro["modelo"]["porque"], otro["modelo"]["elegido"], otro["calidad"]["texto"],
                  *(a["texto"] for a in otro["avisos"]), *(m["motivo"] for m in otro["ranking"]), *(m["modelo"] for m in otro["ranking"]),
                  *(m["motivo"] for m in otro["variables_excluidas"])]

        assert [x for x in textos if re.search(CASTELLANO[lang], x)] == []
        assert otro["meta"] == r["meta"] and otro["historico"] == r["historico"] and otro["futuro"] == r["futuro"]
        assert [s["segmento"] for s in otro["segmentos"]] == [s["segmento"] for s in r["segmentos"]]


def test_los_numeros_salen_con_la_escritura_del_idioma_y_en_castellano_no_cambia_nada():
    frase = "Sirve para presupuestar. El programa erró 4,2 % en los últimos 12 meses, 54 % menos que repetir el año anterior."

    assert _traducidos([frase, "4,2 %"], "en") == [
        "Good enough to budget with. The program was off by 4.2% over the last 12 months, 54% less than repeating last year.", "4.2%"]
    assert _traducidos(["4,2 %"], "pt") == ["4,2%"]
    assert _traducidos([frase], "es") == [frase]


@pytest.mark.parametrize("lang", ["en", "pt"])
def test_las_notas_del_tablero_y_las_respuestas_locales_tienen_traduccion(lang):
    una = pd.DataFrame({"valor": [60550175.52]})
    varias = pd.DataFrame({"grupo": ["0-30", "61-90"], "valor": [9.0, 7.0]})
    textos = [*dashboards._notes("ObsDate", [], [], {"probabilities": ["score"]}),
              *(ask._narrate_local(agg, "Cobrado", None, una) for agg in ("sum", "avg", "max", "min", "otra")),
              ask._narrate_local("sum", "Cobrado", "Tramo", varias), ask._narrate_local("sum", "Cobrado", None, una.iloc[:0]),
              ask._narrate_local("sum", "Cobrado", None, pd.DataFrame({"registros": [648]})),
              ask._narrate_local("sum", "Cobrado", None, pd.DataFrame({"x": [1, 2]})), ask._con_aviso({}, True)["note"]]

    assert [x for x, y in zip(textos, _traducidos(textos, lang), strict=True) if x == y] == []


@pytest.mark.parametrize("lang", ["en", "pt"])
def test_el_resultado_de_un_modelo_se_lee_en_el_idioma_de_la_pantalla(lang):
    tabla = [{"type": "ensemble", "holdout": {"auc": .8751}}, {"type": "individual", "holdout": {"auc": .8816}}]
    lecturas = [automl._verdict("binary", "auc", {"holdout": {"auc": auc, "ece": ece}}, gap, tabla)
                for auc, ece, gap in ((.995, .01, .2), (.8751, .0364, .0199), (.75, .2, .01), (.6, .2, .01))]
    lecturas += [automl._verdict("regression", "wmape", {"holdout": {"r2": r2, "wmape": .1, "bias": .2}}, .01, []) for r2 in (-1.0, .8)]
    ranking = [{"column": "ReachedCustomer", "permutation_drop_pct": 17.77, "shap_direction": "sube con «yes» y baja con «no»"},
               {"column": "DaysPastDue", "permutation_drop_pct": 13.61, "shap_direction": "baja el resultado"},
               {"column": "PromisesKept", "permutation_drop_pct": 7.4, "shap_direction": None}, {"column": "Channel", "permutation_drop_pct": 0}]
    textos = [n["text"] for x in lecturas for n in x["notes"]] + explain._narrative(ranking, "binary", "auc")
    textos += [c[2] for c in metrics.CATALOG.values()]

    otros = _traducidos(textos, lang)

    assert [x for x, y in zip(textos, otros, strict=True) if x == y] == []
    assert [x for x in otros if re.search(CASTELLANO[lang], x)] == []


def test_las_familias_de_modelos_con_nombre_en_castellano_tienen_traduccion():
    nombres = [f["label"] for f in zoo.catalog()]
    propios = {"LightGBM", "XGBoost", "CatBoost", "Hist. Gradient Boosting", "Random Forest", "Extra Trees", "AdaBoost", "Elastic Net"}

    assert {n for n, x in zip(nombres, _traducidos(nombres, "en"), strict=True) if n == x} == propios


def test_una_variable_se_explica_entera_y_con_el_nombre_de_su_columna():
    frase = "«ReachedCustomer»: al romperla, auc empeora 17.8%; sube con «yes» y baja con «no»."

    assert _traducidos([frase], "en") == ["“ReachedCustomer”: when shuffled, auc gets 17.8% worse; goes up with “yes” and down with “no”."]


def test_la_respuesta_cambia_la_escritura_del_numero():
    texto = ask._narrate_local("sum", "TotalCollected", None, pd.DataFrame({"valor": [60550175.52]}))

    assert _traducidos([texto], "en") == ["The total of TotalCollected is 60,550,175.52."]
    assert _traducidos([texto], "pt") == ["O total de TotalCollected é 60.550.175,52."]


@pytest.mark.parametrize("texto", ["", "Publicidad", "Zona Norte", "Frase que el motor no escribe.", "Contratos a 12 meses", "Costo por unidad", "Frutas y otros"])
def test_lo_que_no_es_del_motor_vuelve_igual(texto):
    assert _traducidos([texto], "en") == [texto]


@pytest.fixture(scope="module")
def resultados() -> list[dict]:
    """Una serie larga con segmentos y variables, y una corta que no alcanza para medir."""
    meses = pd.date_range("2020-01-01", periods=72, freq="MS")
    azar = np.random.default_rng(7)
    filas = [{"Fecha": m, "Zona": z, "Ventas": k * (100 + i) * (1 + 0.2 * np.sin(m.month)) * azar.normal(1, 0.03),
              "Precio": 10 + i / 10 + azar.normal(0, 0.2), "Fijo": 5.0}
             for i, m in enumerate(meses) for z, k in (("Norte", 1.0), ("Sur", 0.6))]
    df, hoy = pd.DataFrame(filas), dt.date(2026, 1, 15)
    largo = pronosticar(df, "Fecha", "Ventas", dimension="Zona", explicativas=["Precio", "Fijo"], horizonte=60, profundidad="rapida", hoy=hoy)
    corto = pronosticar(df[df["Fecha"] >= "2024-11-01"], "Fecha", "Ventas", horizonte=12, profundidad="rapida", hoy=hoy)
    return [json.loads(json.dumps(r, default=float)) for r in (largo, corto)]
