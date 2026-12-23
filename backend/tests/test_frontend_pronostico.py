"""La pantalla del pronóstico: lo que tiene que seguir siendo cierto sin abrir un navegador.

El dibujo se revisa a ojo; acá se cuida lo que se rompe callado. Que cada valor
que el contrato permite tenga su palabra en los tres idiomas (una clave armada
en tiempo de ejecución no la ve la prueba general), que nada del servidor entre
como HTML y que el token no quede guardado en ningún lado.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from app.core import modelo_semantico as MS
from app.core.pronostico import contrato as C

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


def _en_node(cuerpo: str, archivo: str = "catalogo.js", **datos):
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
