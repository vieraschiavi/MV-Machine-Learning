"""Modelos semánticos (Power BI, Fabric, Analysis Services) como origen de una serie mensual.

Todo con modelos sintéticos y sin red: la API REST de Power BI se reemplaza por
un `httpx.MockTransport`. Lo que estas pruebas NO dicen es que el DAX corra
contra un servidor real: miran que el texto sea el esperado y que esté bien
citado, no lo ejecutan.
"""
from __future__ import annotations

import io
import json
import re
import time
import zipfile
from dataclasses import replace
from datetime import date

import httpx
import pandas as pd
import pytest
from app.core import conector_aas as AASC
from app.core import connectors as C
from app.core import licensing as L
from app.core import modelo_semantico as MS
from app.core import storage

AREA = "11111111-2222-3333-4444-555555555555"
MODELO = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
TOKEN = "eyJ0eXAi.TOKEN-SECRETO_de.prueba123"
FECHA = {"tabla": "Calendario", "columna": "Fecha"}
VENTAS = {"tabla": "_Medidas", "nombre": "Ventas"}
LINEA = {"tabla": "Producto", "columna": "Línea"}


# ───────────────────────────────────────────────────────── modelos sintéticos ──
def _col(nombre, tipo="string", **extra):
    return {"name": nombre, "dataType": tipo, **extra}


def _med(nombre, expresion, **extra):
    return {"name": nombre, "expression": expresion, **extra}


def _rel(desde, hacia, **extra):
    (dt, dc), (ht, hc) = desde, hacia
    return {"fromTable": dt, "fromColumn": dc, "toTable": ht, "toColumn": hc, **extra}


MEDIDAS = [
    _med("Margen %", "DIVIDE([Margen], [Ventas])", formatString="0.0%"),
    _med("Ventas YTD", "TOTALYTD([Ventas], Calendario[Fecha])"),
    _med("Presupuesto", "SUM(Metas[Importe])"),
    _med("Ventas", ["", "SUMX(Ventas, Ventas[Cantidad] * Ventas[Precio])"],
         formatString="#,0", displayFolder="Base"),
    _med("Ventas AA", "CALCULATE([Ventas], SAMEPERIODLASTYEAR(Calendario[Fecha]))"),
    _med("Visitas", "SUM(Visitas[Cantidad])"),
    _med("Margen", "[Ventas] - SUM(Ventas[Costo])"),
    _med("Auxiliar", "SUM(Visitas[Cantidad])", isHidden=True),
]


def tmsl(marcada=True, medidas=None) -> dict:
    """Una estrella chica: ventas y visitas, con calendario, producto y cliente."""
    calendario = {"name": "Calendario", "columns": [
        _col("Alta", "dateTime"), _col("Fecha", "dateTime", isKey=True), _col("Mes")]}
    if marcada:
        calendario["dataCategory"] = "Time"
    return {"name": "Comercial", "compatibilityLevel": 1567, "model": {
        "culture": "es-AR",
        "tables": [
            {"name": "Ventas", "columns": [
                _col("Fecha", "dateTime"), _col("IdProducto", "int64"), _col("IdCliente", "int64"),
                _col("Cantidad", "double"), _col("Precio", "double"), _col("Costo", "double"),
                _col("Comentario"), {"type": "rowNumber", "name": "RowNumber-2662979B"}]},
            {"name": "Visitas", "columns": [_col("Fecha", "dateTime"), _col("Cantidad", "int64")]},
            {"name": "Metas", "columns": [_col("Fecha", "dateTime"), _col("Importe", "double")]},
            calendario,
            {"name": "Producto", "columns": [
                _col("Id", "int64"), _col("Código"), _col("Línea"), _col("Interna", isHidden=True)]},
            {"name": "Cliente", "columns": [_col("Id", "int64"), _col("Región"), _col("Email")]},
            {"name": "Suelta", "columns": [_col("Texto")]},
            {"name": "_Medidas", "columns": [], "measures": MEDIDAS if medidas is None else medidas},
        ],
        "relationships": [
            _rel(("Ventas", "Fecha"), ("Calendario", "Fecha")),
            _rel(("Visitas", "Fecha"), ("Calendario", "Fecha")),
            _rel(("Metas", "Fecha"), ("Calendario", "Fecha")),
            _rel(("Ventas", "IdProducto"), ("Producto", "Id")),
            _rel(("Ventas", "IdCliente"), ("Cliente", "Id"), isActive=False),
        ]}}


def _zip(entradas: dict[str, bytes | str], compresion=zipfile.ZIP_DEFLATED) -> bytes:
    memoria = io.BytesIO()
    with zipfile.ZipFile(memoria, "w", compresion) as z:
        for nombre, contenido in entradas.items():
            z.writestr(nombre, contenido)
    return memoria.getvalue()


def _archivo(tmp_path, nombre: str, contenido: bytes | str):
    ruta = tmp_path / nombre
    ruta.write_bytes(contenido.encode("utf-8") if isinstance(contenido, str) else contenido)
    return ruta


def _tabla(catalogo, nombre):
    return next(t for t in catalogo["tablas"] if t["nombre"] == nombre)


TMDL_VENTAS = """\
/// Una línea por renglón de factura
table 'Ventas d''Or'
\tlineageTag: e9374b9a

\t/// Lo facturado
\tmeasure 'Total: ventas' = SUM('Ventas d''Or'[Importe])
\t\tformatString: "$"#,0;-"$"#,0
\t\tdisplayFolder: " Base ""1"" "

\tmeasure Acumulado =
\t\t\tVAR hasta = MAX ( Calendario[Fecha] )

\t\t\tRETURN
\t\t\t\tTOTALYTD ( [Total: ventas], Calendario[Fecha] )
\t\tisHidden

\tmeasure Costo = ```
\t\t\tSUM (
\t\t\t\t'Ventas d''Or'[Costo]
\t\t\t)
\t\t\t```
\t\tformatString: 0

\tcolumn Fecha
\t\tdataType: dateTime
\t\tsourceColumn: Fecha

\tcolumn Importe
\t\tdataType: double
\t\tisHidden: true
\t\tsummarizeBy: sum

\tcolumn Costo
\t\tdataType: double

\tcolumn 'Id Canal'
\t\tdataType: int64
\t\tisHidden

\tcolumn 'Año' = YEAR('Ventas d''Or'[Fecha])
\t\tdataType: int64

\tpartition Ventas = m
\t\tmode: import
\t\tsource =
\t\t\t\tlet
\t\t\t\t    table = 1,
\t\t\t\t    column = 2
\t\t\t\tin
\t\t\t\t    column

\tannotation PBI_ResultType = Table
"""
TMDL_CALENDARIO = """\
table Calendario
\tdataCategory: Time

\tcolumn Fecha
\t\tdataType: dateTime
\t\tisKey

\thierarchy Jerarquía

\t\tlevel Fecha
\t\t\tcolumn: Fecha
"""
TMDL_CANAL = """\
table Canal

    column 'Id Canal'
        dataType: int64

    column Canal
        dataType: string
"""
TMDL_RELACIONES = """\
relationship 11aa
\tfromColumn: 'Ventas d''Or'.Fecha
\ttoColumn: Calendario.Fecha

relationship 22bb
\tisActive: false
\tfromColumn: 'Ventas d''Or'.'Id Canal'
\ttoColumn: Canal.'Id Canal'
"""
PBIP = {
    "Demo.pbip": "{}",
    "Demo.Report/definition/report.json": "{}",
    "Demo.SemanticModel/definition/database.tmdl": "database 4f0c\n\tcompatibilityLevel: 1567\n",
    "Demo.SemanticModel/definition/model.tmdl":
        "model Model\n\tculture: es-AR\n\nref table 'Ventas d''Or'\nref table Perdida\n",
    "Demo.SemanticModel/definition/relationships.tmdl": TMDL_RELACIONES,
    "Demo.SemanticModel/definition/tables/Ventas.tmdl": TMDL_VENTAS,
    "Demo.SemanticModel/definition/tables/Calendario.tmdl": TMDL_CALENDARIO,
    "Demo.SemanticModel/definition/tables/Canal.tmdl": TMDL_CANAL,
    "Demo.SemanticModel/definition/cultures/es-AR.tmdl": "cultureInfo es-AR\n",
}


# ─────────────────────────────────────────────────────────────── leer: TMSL ──
def test_un_model_bim_da_el_catalogo_completo(tmp_path):
    cat = MS.leer_modelo(_archivo(tmp_path, "model.bim", json.dumps(tmsl())))

    assert (cat["nombre"], cat["formato"]) == ("Comercial", "TMSL")
    assert set(cat) == {"nombre", "formato", "tablas", "relaciones", "sugerido", "avisos"}
    ventas = next(m for m in _tabla(cat, "_Medidas")["medidas"] if m["nombre"] == "Ventas")
    assert ventas == {"nombre": "Ventas", "formato": "#,0", "carpeta": "Base", "oculta": False, "suma": True,
                      "expresion": "SUMX(Ventas, Ventas[Cantidad] * Ventas[Precio])"}
    assert {"nombre": "Interna", "tipo": "string", "oculta": True} in _tabla(cat, "Producto")["columnas"]
    # la columna interna del motor no es del usuario
    assert not any("RowNumber" in c["nombre"] for c in _tabla(cat, "Ventas")["columnas"])
    assert cat["relaciones"][-1] == {"desde_tabla": "Ventas", "desde_columna": "IdCliente",
                                     "hacia_tabla": "Cliente", "hacia_columna": "Id", "activa": False}
    json.dumps(cat)


@pytest.mark.parametrize("envoltura", ["createOrReplace", "create"])
def test_un_script_de_ssms_trae_el_modelo_adentro(tmp_path, envoltura):
    guion = {envoltura: {"object": {"database": "MDW"}, "database": tmsl()}}
    cat = MS.leer_modelo(_archivo(tmp_path, "mdw.json", "\ufeff" + json.dumps(guion)))
    assert cat["sugerido"]["medida"]["nombre"] == "Ventas"


@pytest.mark.parametrize("bom", [b"", b"\xff\xfe"])
def test_un_pbit_guarda_el_modelo_en_utf16(tmp_path, bom):
    modelo = {**tmsl(), "name": "8f3b1c52-0000-0000-0000-000000000000"}
    crudo = _zip({"Version": "1.28", "DataModelSchema": bom + json.dumps(modelo).encode("utf-16-le")})
    cat = MS.leer_modelo(_archivo(tmp_path, "Tablero Comercial.pbit", crudo))
    # Desktop le pone un GUID de nombre: el del archivo dice más
    assert (cat["nombre"], cat["formato"]) == ("Tablero Comercial", "PBIT")
    assert _tabla(cat, "Producto")["columnas"][2]["nombre"] == "Línea"


def test_un_zip_con_un_model_bim_adentro(tmp_path):
    crudo = _zip({"Demo.Dataset/model.bim": json.dumps(tmsl()), "__MACOSX/Demo.Dataset/._model.bim": b"\0"})
    cat = MS.leer_modelo(_archivo(tmp_path, "demo.zip", crudo))
    assert cat["formato"] == "TMSL" and cat["sugerido"]["fecha"] == FECHA


# ─────────────────────────────────────────────────────────────── leer: TMDL ──
def test_un_pbip_en_tmdl(tmp_path):
    cat = MS.leer_modelo(_archivo(tmp_path, "proyecto.zip", _zip(PBIP)))

    assert (cat["nombre"], cat["formato"]) == ("Demo", "TMDL")
    # «ref table Perdida» no tiene archivo: Microsoft dice que se ignora
    assert {t["nombre"] for t in cat["tablas"]} == {"Ventas d'Or", "Calendario", "Canal"}
    ventas = _tabla(cat, "Ventas d'Or")
    assert [(c["nombre"], c["tipo"], c["oculta"]) for c in ventas["columnas"]] == [
        ("Fecha", "dateTime", False), ("Importe", "double", True), ("Costo", "double", False),
        ("Id Canal", "int64", True), ("Año", "int64", False)]
    total, acumulado, costo = ventas["medidas"]
    assert total == {"nombre": "Total: ventas", "expresion": "SUM('Ventas d''Or'[Importe])",
                     "formato": '"$"#,0;-"$"#,0', "carpeta": ' Base "1" ', "oculta": False, "suma": True}
    assert acumulado["oculta"] and "TOTALYTD" in acumulado["expresion"] and not acumulado["suma"]
    assert acumulado["expresion"].startswith("VAR hasta")
    assert costo["formato"] == "0" and "`" not in costo["expresion"]
    assert cat["relaciones"] == [
        {"desde_tabla": "Ventas d'Or", "desde_columna": "Fecha", "hacia_tabla": "Calendario",
         "hacia_columna": "Fecha", "activa": True},
        {"desde_tabla": "Ventas d'Or", "desde_columna": "Id Canal", "hacia_tabla": "Canal",
         "hacia_columna": "Id Canal", "activa": False}]
    assert cat["sugerido"]["fecha"] == FECHA
    assert cat["sugerido"]["medida"] == {"tabla": "Ventas d'Or", "nombre": "Total: ventas"}


def test_un_tmdl_suelto_y_uno_con_createorreplace(tmp_path):
    suelto = MS.leer_modelo(_archivo(tmp_path, "Ventas.tmdl", TMDL_VENTAS))
    assert suelto["sugerido"]["fecha"] == {"tabla": "Ventas d'Or", "columna": "Fecha"}
    # la vista TMDL de Desktop exporta todo un nivel más adentro
    guion = "createOrReplace\n\n" + "\n".join("\t" + x for x in TMDL_VENTAS.split("\n"))
    envuelto = MS.leer_modelo(_archivo(tmp_path, "Ventas.tmdl", guion.replace("\n", "\r\n")))
    assert envuelto["tablas"] == suelto["tablas"]


def test_un_zip_con_dos_modelos_avisa_cual_leyo(tmp_path):
    crudo = _zip({"A.SemanticModel/model.bim": json.dumps(tmsl()),
                  "B.SemanticModel/definition/tables/Canal.tmdl": TMDL_CANAL})
    cat = MS.leer_modelo(_archivo(tmp_path, "dos.zip", crudo))
    assert any("más de un modelo" in a for a in cat["avisos"])


# ─────────────────────────────────────────────────────── leer: lo que no se lee ──
@pytest.mark.parametrize("nombre,contenido,dice", [
    ("vacio.bim", b"", "vacío"),
    ("roto.bim", b'{"model": {"tables": [', "JSON"),
    ("otro.json", b'{"clientes": []}', "modelo"),
    ("lista.json", b"[1, 2]", "modelo"),
    ("sin_tablas.bim", b'{"model": {"tables": []}}', "tabla"),
    ("raro.bim", b'{"model": {"tables": [null, 3], "relationships": "x"}}', "tabla"),
    ("binario.bim", b"\x80\x81\x82\x83", "texto"),
    ("hondo.bim", b"[" * 200_000, "JSON"),
    ("roto.pbit", b"PK\x03\x04 cortado", "dañado"),
    ("vacio.zip", _zip({"leeme.txt": "hola"}), "modelo"),
    ("nada.tmdl", b"hola, esto no es TMDL\n", "tabla"),
    ("planilla.xlsx", b"PK", ".pbit"),
])
def test_un_archivo_roto_se_explica(tmp_path, nombre, contenido, dice):
    with pytest.raises(MS.ErrorModelo, match=re.escape(dice)):
        MS.leer_modelo(_archivo(tmp_path, nombre, contenido))


@pytest.mark.parametrize("nombre", ["tablero.pbix", "tablero.zip"])
def test_un_pbix_dice_que_exportar(tmp_path, nombre):
    crudo = _zip({"DataModel": b"\x00binario", "Report/Layout": b""})
    with pytest.raises(MS.ErrorModelo, match=r"(?s)Exportar.*\.pbit.*PBIP"):
        MS.leer_modelo(_archivo(tmp_path, nombre, crudo))


def test_un_tmdl_con_un_bloque_sin_cerrar_no_se_lee_a_medias(tmp_path):
    with pytest.raises(MS.ErrorModelo, match="sin cerrar"):
        MS.leer_modelo(_archivo(tmp_path, "x.tmdl", "table T\n\tmeasure M = ```\n\t\t\tSUM(T[x])\n"))


# ──────────────────────────────────────────────────────────── zip malicioso ──
def test_una_bomba_zip_se_corta_antes_de_llenar_la_memoria(tmp_path, monkeypatch):
    monkeypatch.setattr(MS, "TOPE_ENTRADA", 100_000)
    bomba = _zip({"DataModelSchema": b" " * 5_000_000})
    assert len(bomba) < 10_000
    with pytest.raises(MS.ErrorModelo, match="demasiado grande"):
        MS.leer_modelo(_archivo(tmp_path, "bomba.pbit", bomba))


def test_el_tamanio_se_mide_leyendo_y_no_en_lo_que_declara_el_zip(tmp_path, monkeypatch):
    """El encabezado lo escribe quien arma el archivo: puede mentir."""
    monkeypatch.setattr(MS, "TOPE_ENTRADA", 100_000)
    crudo = bytearray(_zip({"DataModelSchema": b" " * 5_000_000}))
    central = crudo.rfind(b"PK\x01\x02")
    crudo[central + 24:central + 28] = (10).to_bytes(4, "little")       # «ocupo 10 bytes»
    with pytest.raises(MS.ErrorModelo):
        MS.leer_modelo(_archivo(tmp_path, "mentiroso.pbit", bytes(crudo)))


def test_muchos_archivos_chicos_tambien_tienen_tope(tmp_path, monkeypatch):
    tablas = {f"definition/tables/T{i}.tmdl": TMDL_CANAL for i in range(40)}
    monkeypatch.setattr(MS, "TOPE_TOTAL", 1_000)
    with pytest.raises(MS.ErrorModelo, match="demasiado grande"):
        MS.leer_modelo(_archivo(tmp_path, "muchas.zip", _zip(tablas)))
    monkeypatch.setattr(MS, "MAX_ENTRADAS", 10)
    with pytest.raises(MS.ErrorModelo, match="demasiados archivos"):
        MS.leer_modelo(_archivo(tmp_path, "muchas.zip", _zip(tablas)))


@pytest.mark.parametrize("ruta", ["../../etc/model.bim", "/etc/model.bim", "C:/x/model.bim",
                                  "a\\..\\..\\model.bim"])
def test_una_ruta_que_se_sale_de_la_carpeta_se_rechaza(tmp_path, ruta):
    with pytest.raises(MS.ErrorModelo, match="rutas"):
        MS.leer_modelo(_archivo(tmp_path, "malo.zip", _zip({ruta: json.dumps(tmsl())})))
    assert [p.name for p in tmp_path.iterdir()] == ["malo.zip"]          # nada se extrajo


def test_una_compresion_que_power_bi_no_usa_no_se_abre(tmp_path):
    """bz2 y lzma no se pueden descomprimir de a poco: unos KB pueden dar cientos de MB de una."""
    crudo = _zip({"model.bim": json.dumps(tmsl())}, zipfile.ZIP_BZIP2)
    with pytest.raises(MS.ErrorModelo, match="compresión"):
        MS.leer_modelo(_archivo(tmp_path, "bz.zip", crudo))


def test_un_zip_con_contrasenia_se_explica(tmp_path):
    crudo = bytearray(_zip({"model.bim": json.dumps(tmsl())}))
    crudo[crudo.rfind(b"PK\x01\x02") + 8] |= 1
    with pytest.raises(MS.ErrorModelo, match="contraseña"):
        MS.leer_modelo(_archivo(tmp_path, "clave.zip", bytes(crudo)))


# ─────────────────────────────────────────────────────────────── sugerencia ──
def _sugerido(modelo: dict) -> dict:
    return MS.leer_bytes("model.bim", json.dumps(modelo).encode())["sugerido"]


def test_la_sugerencia_sale_de_la_estructura():
    s = _sugerido(tmsl())
    assert s["fecha"] == FECHA                              # la clave, no la primera fecha (Alta)
    assert s["medida"] == VENTAS                            # ni el cociente, ni el YTD, ni el presupuesto
    # ni la clave «Código», ni la oculta, ni el Cliente (relación inactiva), ni la tabla suelta
    assert s["dimensiones"] == [LINEA]


def test_una_explicativa_no_puede_salir_de_la_misma_venta():
    """Margen, Ventas AA o Ventas YTD contienen lo que se quiere proyectar: sería hacer trampa."""
    assert _sugerido(tmsl())["explicativas"] == [{"tabla": "_Medidas", "nombre": "Visitas"}]


def test_sin_marcar_el_calendario_se_encuentra_por_la_relacion():
    assert _sugerido(tmsl(marcada=False))["fecha"] == FECHA


def test_un_calendario_unido_por_una_clave_entera():
    modelo = tmsl(marcada=False)
    modelo["model"]["relationships"][0] = _rel(("Ventas", "IdFecha"), ("Calendario", "IdFecha"))
    modelo["model"]["tables"][0]["columns"][0] = _col("IdFecha", "int64")
    assert _sugerido(modelo)["fecha"] == FECHA


def test_sin_tabla_de_fechas_se_usa_la_fecha_de_los_hechos():
    modelo = {"model": {"tables": [{"name": "Datos", "columns": [
        _col("Fecha de alta", "dateTime"), _col("Fecha", "dateTime"), _col("Importe", "double"),
        _col("Canal"), _col("Id Factura")], "measures": [_med("Total", "SUM(Datos[Importe])")]}]}}
    s = _sugerido(modelo)
    assert s["fecha"] == {"tabla": "Datos", "columna": "Fecha"}
    assert s["dimensiones"] == [{"tabla": "Datos", "columna": "Canal"}]     # sin relaciones: las propias


def test_las_tablas_de_fecha_automaticas_no_se_muestran():
    modelo = tmsl(marcada=False)
    auto = "LocalDateTable_0b1c"
    modelo["model"]["tables"] += [{"name": auto, "isHidden": True, "dataCategory": "Time",
                                   "columns": [_col("Date", "dateTime")]}]
    modelo["model"]["relationships"][0] = _rel(("Ventas", "Fecha"), (auto, "Date"))
    cat = MS.leer_bytes("model.bim", json.dumps(modelo).encode())
    assert auto not in json.dumps(cat)
    assert cat["sugerido"]["fecha"] == {"tabla": "Ventas", "columna": "Fecha"}


def test_sin_medidas_o_sin_fecha_lo_dice_en_vez_de_inventar():
    modelo = {"model": {"tables": [{"name": "Datos", "columns": [_col("Importe", "double"), _col("Canal")]}]}}
    cat = MS.leer_bytes("model.bim", json.dumps(modelo).encode())
    assert cat["sugerido"]["fecha"] is None and cat["sugerido"]["medida"] is None
    assert cat["sugerido"]["explicativas"] == []
    avisos = " ".join(cat["avisos"])
    assert "SUM('Datos'[Importe])" in avisos and "fecha" in avisos


def test_si_solo_hay_un_ytd_se_sugiere_con_aviso():
    cat = MS.leer_bytes("model.bim", json.dumps(tmsl(medidas=[
        _med("Ventas YTD", "TOTALYTD(SUM(Ventas[Costo]), Calendario[Fecha])")])).encode())
    assert cat["sugerido"]["medida"]["nombre"] == "Ventas YTD"
    assert any("Ventas YTD" in a and "suma" in a for a in cat["avisos"])


@pytest.mark.parametrize("expresion,es_suma", [
    ("SUM(Ventas[Costo])", True),
    ("CALCULATE(SUM(Ventas[Costo]), Ventas[Comentario] = \"a/b YTD\")", True),
    ("SUMX(Ventas, DIVIDE(Ventas[Costo], Ventas[Precio]))", True),           # divide por renglón: suma igual
    ("SUM(Ventas[Costo]) / 1000 // en miles", True),
    ("COUNTROWS(Ventas)", True),
    ("SUM(Ventas[Costo]) / SUM(Ventas[Cantidad])", False),
    ("AVERAGE(Ventas[Precio])", False),
    ("DISTINCTCOUNT(Ventas[IdCliente])", False),
    ("CALCULATE(SUM(Ventas[Costo]), DATESYTD(Calendario[Fecha]))", False),
    ("CALCULATE([Base], FILTER(ALL(Calendario), Calendario[Fecha] <= MAX(Calendario[Fecha])))", False),
    ("EXTERNALMEASURE(\"Ventas\", DOUBLE, \"DirectQuery to AS\")", False),
])
def test_que_medida_es_una_suma(expresion, es_suma):
    base = _med("Base", "SUM(Ventas[Costo])", isHidden=True)
    cat = MS.leer_bytes("model.bim", json.dumps(tmsl(medidas=[base, _med("Candidata", expresion)])).encode())
    assert cat["sugerido"]["medida"]["nombre"] == "Candidata"                # la única visible
    assert any("no es una suma" in a for a in cat["avisos"]) is not es_suma


def test_medidas_que_se_citan_en_circulo_no_cuelgan():
    cat = MS.leer_bytes("model.bim", json.dumps(tmsl(medidas=[_med("A", "[B]"), _med("B", "[A]")])).encode())
    assert cat["sugerido"]["medida"]["nombre"] in ("A", "B")


@pytest.mark.parametrize("trozo", ["[", "A", "a.", "'", '"a', "/*", "SUM("])
def test_una_expresion_hostil_no_traba_el_programa(trozo):
    """Con expresiones regulares sueltas, 20 KB de corchetes sin cerrar tardaban 26 segundos."""
    modelo = json.dumps(tmsl(medidas=[_med("M", trozo * 60_000)])).encode()
    inicio = time.perf_counter()
    assert MS.leer_bytes("model.bim", modelo)["sugerido"]["medida"]["nombre"] == "M"
    assert time.perf_counter() - inicio < 5


def test_un_tmdl_con_miles_de_niveles_no_rompe():
    hondo = "\n".join(" " * i + f"objeto x{i}" for i in range(3_000))
    with pytest.raises(MS.ErrorModelo, match="tabla"):
        MS.leer_bytes("hondo.tmdl", hondo.encode())


# ────────────────────────────────────────────────────────────────────── DAX ──
def _sin_textos(dax: str) -> str:
    """El DAX sin nombres citados ni textos, para contar paréntesis sin que molesten."""
    return re.sub(r"\"(?:[^\"]|\"\")*\"|'(?:[^']|'')*'|\[(?:[^\]]|\]\])*\]", "x", dax)


def _parejo(dax: str) -> bool:
    s = _sin_textos(dax)
    return all(s.count(a) == s.count(b) for a, b in ("()", "{}")) and not re.search(r"[\"'\[\]]|,\s*\)", s)


def test_la_medida_se_evalua_en_el_mes_entero():
    dax = MS.consulta_dax(FECHA, [VENTAS], [LINEA])
    assert AASC.solo_lectura(dax) == dax
    assert _parejo(dax)
    # la medida se recalcula con todos los días del mes; no se suma lo de cada día
    assert ("CALCULATE([Ventas], 'Calendario'[Fecha] >= __Inicio && 'Calendario'[Fecha] < __Fin)") in dax
    assert not re.search(r"\b(SUMX|GROUPBY|SUMMARIZE)\s*\(", dax)
    assert 'DATE(YEAR(\'Calendario\'[Fecha]), MONTH(\'Calendario\'[Fecha]), 1)' in dax
    assert "EDATE(__Hasta, -72)" in dax
    assert dax.rstrip().endswith("ORDER BY [Mes]")
    for alias in ('"Mes"', '"Línea"', '"Ventas"'):
        assert alias in dax


def test_los_nombres_raros_se_citan_bien():
    dax = MS.consulta_dax({"tabla": "Calendario d'Año", "columna": "Fecha]x"},
                          [{"tabla": "M", "nombre": 'Ventas [USD] "neto"'}],
                          [{"tabla": "Producto", "columna": "Línea"}])
    assert "'Calendario d''Año'[Fecha]]x]" in dax
    assert '[Ventas [USD]] "neto"]' in dax
    assert '"Ventas (USD) ""neto"""' in dax                  # el alias sale sin corchetes
    assert _parejo(dax)


def test_los_alias_no_se_repiten_ni_con_otras_mayusculas():
    dims = [{"tabla": "Producto", "columna": "Nombre"}, {"tabla": "Cliente", "columna": "nombre"},
            {"tabla": "Calendario", "columna": "Mes"}]
    medidas = [VENTAS, {"tabla": "_Medidas", "nombre": "Precio"}]
    cols = MS.columnas_de_salida(medidas, dims)
    assert cols == {"fecha": "Mes", "valor": "Ventas", "explicativas": ["Precio"],
                    "dimensiones": ["Nombre", "nombre (Cliente)", "Mes (Calendario)"]}
    dax = MS.consulta_dax(FECHA, medidas, dims)
    final = dax[dax.index("EVALUATE"):]
    assert all(f'"{c}"' in final for c in ["Mes", "Ventas", "Precio", *cols["dimensiones"]])
    # sólo la medida a proyectar decide qué combinaciones existen
    assert "[Precio]" not in dax[:dax.index("EVALUATE")]


def test_los_filtros_van_con_treatas_y_se_escapan():
    dax = MS.consulta_dax(FECHA, [VENTAS], [LINEA], filtros=[
        {"tabla": "Producto", "columna": "Línea", "valores": ['Onco "A"', "Gen'ericos"]},
        {"tabla": "Cliente", "columna": "Nivel", "valores": [1, 2.5, True, None]}])
    assert """TREATAS({"Onco ""A""\", "Gen'ericos"}, 'Producto'[Línea])""" in dax
    assert "TREATAS({1, 2.5, TRUE(), BLANK()}, 'Cliente'[Nivel])" in dax
    # filtran al elegir las combinaciones Y al calcular cada mes
    assert dax[dax.index("EVALUATE"):].count("__Filtro1") == 1
    assert _parejo(dax)


def test_lo_que_es_del_calendario_se_filtra_junto_con_el_mes():
    """En un calendario marcado, filtrar la fecha en un CALCULATE saca los otros filtros del calendario.

    Sin repetirlos adentro, «Hábil» y «Feriado» mostrarían los dos el total del mes.
    """
    tipo = {"tabla": "calendario", "columna": "Tipo de día"}
    dax = MS.consulta_dax(FECHA, [VENTAS], [LINEA, tipo], filtros=[
        {"tabla": "Calendario", "columna": "Año", "valores": [2024]},
        {"tabla": "Producto", "columna": "Marca", "valores": ["X"]}])
    calculo = re.search(r"RETURN CALCULATE\(.*\)", dax[dax.index("EVALUATE"):])[0]
    assert calculo.endswith("< __Fin, TREATAS({[__d2]}, 'calendario'[Tipo de día]), __Filtro1)")
    # lo de otras tablas va afuera: adentro, un filtro sobre la dimensión pisaría el valor de la fila
    assert "__d1" not in calculo and "__Filtro2" not in calculo
    assert dax[dax.index("EVALUATE"):].count("__Filtro2") == 1
    assert _parejo(dax)


def test_desde_reemplaza_a_los_meses():
    dax = MS.consulta_dax(FECHA, [VENTAS], [], desde="2021-03-17")
    assert "VAR __Desde = DATE(2021, 3, 1)" in dax and "-72" not in dax
    assert MS.consulta_dax(FECHA, [VENTAS], [], desde=date(2021, 3, 1)) == dax


@pytest.mark.parametrize("cambio", [
    {"fecha": {"tabla": "", "columna": "Fecha"}},
    {"fecha": {"tabla": "Calendario", "columna": "  "}},
    {"fecha": {"tabla": "Calen\ndario", "columna": "Fecha"}},
    {"fecha": {}},
    {"medidas": []},
    {"medidas": [{"tabla": "M", "nombre": ""}]},
    {"dimensiones": [{"tabla": "Producto", "columna": None}]},
    {"dimensiones": [LINEA, LINEA]},
    {"dimensiones": [FECHA]},
    {"meses": 0},
    {"meses": 5000},
    {"desde": "ayer"},
    {"filtros": [{"tabla": "Producto", "columna": "Línea", "valores": []}]},
    {"filtros": [{"tabla": "Producto", "columna": "", "valores": ["A"]}]},
    {"filtros": [{"tabla": "Producto", "columna": "Línea", "valores": [float("nan")]}]},
    {"filtros": [{"tabla": "Producto", "columna": "Línea", "valores": [{"a": 1}]}]},
])
def test_lo_que_no_se_puede_consultar_se_rechaza(cambio):
    pedido = {"fecha": FECHA, "medidas": [VENTAS], "dimensiones": [], **cambio}
    with pytest.raises(MS.ErrorModelo):
        MS.consulta_dax(**pedido)


def test_un_punto_y_coma_se_explica_antes_de_chocar_con_el_control():
    """`solo_lectura` rechaza cualquier «;»: sin esto el error hablaría de otra cosa."""
    with pytest.raises(MS.ErrorModelo, match="punto y coma"):
        MS.consulta_dax(FECHA, [{"tabla": "M", "nombre": "Ventas; netas"}], [])


# ───────────────────────────────────────────────────────────────── API REST ──
class PowerBI:
    """La API de Power BI de mentira: guarda lo que le piden y contesta lo que se le diga."""

    def __init__(self, status=200, cuerpo=None, headers=None, falla=None):
        self.status, self.cuerpo, self.headers, self.falla = status, cuerpo, headers, falla
        self.pedidos: list[httpx.Request] = []

    def __call__(self, pedido: httpx.Request) -> httpx.Response:
        self.pedidos.append(pedido)
        if self.falla:
            raise self.falla
        if isinstance(self.cuerpo, bytes):
            return httpx.Response(self.status, content=self.cuerpo, headers=self.headers)
        return httpx.Response(self.status, json=self.cuerpo, headers=self.headers)

    def cliente(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))


def _filas(*filas, **extra):
    return {"results": [{"tables": [{"rows": list(filas)}], **extra}]}


DAX = "EVALUATE 'Ventas'"


def test_el_pedido_va_a_power_bi_y_a_ningun_otro_lado():
    pbi = PowerBI(cuerpo=_filas({"[Mes]": "2024-01-01T00:00:00", "Producto[Línea]": "Onco", "[Ventas]": 10.5},
                                {"[Mes]": "2024-02-01T00:00:00", "Producto[Línea]": None, "[Ventas]": None}))
    with pbi.cliente() as cli:
        df = MS.ejecutar_rest(MODELO, f"Bearer {TOKEN}\n", DAX, AREA, cli)

    pedido, = pbi.pedidos
    assert str(pedido.url) == (f"https://api.powerbi.com/v1.0/myorg/groups/{AREA}/datasets/{MODELO}/executeQueries")
    assert pedido.method == "POST" and pedido.headers["authorization"] == f"Bearer {TOKEN}"
    assert json.loads(pedido.content) == {"queries": [{"query": DAX}], "serializerSettings": {"includeNulls": True}}
    assert list(df.columns) == ["Mes", "Línea", "Ventas"]
    assert pd.api.types.is_datetime64_any_dtype(df["Mes"]) and df["Mes"][1] == pd.Timestamp("2024-02-01")
    assert df["Ventas"].isna().tolist() == [False, True] and df["Línea"][0] == "Onco"
    assert df.attrs["avisos"] == []


def test_sin_area_va_a_mi_area_de_trabajo():
    pbi = PowerBI(cuerpo=_filas({"[a]": 1}))
    MS.ejecutar_rest(MODELO, TOKEN, DAX, None, pbi.cliente())
    assert pbi.pedidos[0].url.path == f"/v1.0/myorg/datasets/{MODELO}/executeQueries"


def test_una_columna_toda_en_nulo_no_se_pierde():
    pbi = PowerBI(cuerpo=_filas({"[a]": 1, "[b]": None}, {"[a]": 2, "[b]": None, "[c]": "x"}))
    df = MS.ejecutar_rest(MODELO, TOKEN, DAX, None, pbi.cliente())
    assert list(df.columns) == ["a", "b", "c"] and df["b"].isna().all()


@pytest.mark.parametrize("cuerpo", [_filas(), {"results": [{"tables": []}]}, {"results": []}])
def test_un_resultado_vacio_es_una_tabla_vacia(cuerpo):
    df = MS.ejecutar_rest(MODELO, TOKEN, DAX, None, PowerBI(cuerpo=cuerpo).cliente())
    assert df.empty


@pytest.mark.parametrize("crudos,limpios", [
    (["Ventas[Monto]", "[Total]", "suelto"], ["Monto", "Total", "suelto"]),
    (["Producto[Nombre]", "Cliente[nombre]", "[Nombre]"], ["Nombre", "nombre (Cliente)", "Nombre (2)"]),
    (["Ventas[Monto [USD]]]"], ["Monto [USD]"]),
    (["Año d'Or[Línea]"], ["Línea"]),
    ([], []),
])
def test_los_nombres_de_columna_quedan_legibles_y_unicos(crudos, limpios):
    assert MS.limpiar_columnas(crudos) == limpios


@pytest.mark.parametrize("status,cuerpo,dice", [
    (401, {"error": {"code": "PowerBINotAuthorizedException"}}, "token"),
    (403, {"error": {"code": "TokenExpired", "message": "Access token has expired"}}, "venció"),
    (403, {"error": {"code": "Forbidden"}}, "Dataset Execute Queries REST API"),
    (404, {"error": {"code": "ItemNotFound"}}, "Dataset Execute Queries REST API"),
    (404, b"<html>no es json</html>", "permiso"),
    (429, {}, "minuto"),
    (500, b"", "500"),
    (302, b"", "302"),
])
def test_los_errores_de_power_bi_dicen_que_hacer(status, cuerpo, dice):
    pbi = PowerBI(status, cuerpo, {"Retry-After": "30", "Location": "https://otro.example/x"})
    with pytest.raises(MS.ErrorModelo, match=dice) as exc:
        MS.ejecutar_rest(MODELO, TOKEN, DAX, AREA, pbi.cliente())
    assert TOKEN not in str(exc.value)
    assert len(pbi.pedidos) == 1                              # no sigue la redirección con el token


def test_un_dax_que_falla_muestra_lo_que_dijo_el_motor():
    detalle = {"code": "DatasetExecuteQueriesError", "pbi.error": {
        "code": "DatasetExecuteQueriesError", "details": [
            {"code": "DetailsMessage", "detail": {"type": 1, "value": "Cannot find table 'Ventas'."}}]}}
    pbi = PowerBI(400, {"error": detalle})
    with pytest.raises(MS.ErrorModelo, match="Cannot find table 'Ventas'"):
        MS.ejecutar_rest(MODELO, TOKEN, DAX, AREA, pbi.cliente())
    # y también cuando viene con un 200 y sin filas
    with pytest.raises(MS.ErrorModelo, match="se rompió"):
        MS.ejecutar_rest(MODELO, TOKEN, DAX, AREA, PowerBI(
            cuerpo={"results": [{"error": {"code": "X", "message": "se rompió"}}]}).cliente())


def test_llegar_justo_al_tope_se_avisa(monkeypatch):
    monkeypatch.setattr(MS, "TOPE_FILAS", 3)
    df = MS.ejecutar_rest(MODELO, TOKEN, DAX, None, PowerBI(cuerpo=_filas(*[{"[a]": i} for i in range(3)])).cliente())
    assert len(df) == 3 and "últimos meses" in df.attrs["avisos"][0]
    monkeypatch.setattr(MS, "TOPE_FILAS", 100_000)
    monkeypatch.setattr(MS, "TOPE_VALORES", 7)
    df = MS.ejecutar_rest(MODELO, TOKEN, DAX, None, PowerBI(
        cuerpo=_filas(*[{"[a]": i, "[b]": i} for i in range(3)])).cliente())
    assert df.attrs["avisos"]                                # 6 valores: otra fila no entraba


def test_un_resultado_cortado_por_power_bi_llega_con_aviso():
    cuerpo = _filas({"[a]": 1}, error={"code": "X", "message": "More than 100000 rows in a query result"})
    df = MS.ejecutar_rest(MODELO, TOKEN, DAX, None, PowerBI(cuerpo=cuerpo).cliente())
    assert len(df) == 1 and "More than 100000 rows" in " ".join(df.attrs["avisos"])


@pytest.mark.parametrize("cambio", [
    {"modelo_id": "ventas"}, {"modelo_id": ""}, {"modelo_id": f"{MODELO}/../x"},
    {"area_id": "me"}, {"area_id": "../admin"},
    {"token": ""}, {"token": "con espacio adentro"}, {"token": "salto\nX-Otro: 1"}, {"token": "ñandú"},
    {"dax": "DROP TABLE x"}, {"dax": ""},
])
def test_lo_invalido_no_sale_a_la_red(cambio):
    pbi = PowerBI(cuerpo=_filas())
    pedido = {"modelo_id": MODELO, "token": TOKEN, "dax": DAX, "area_id": AREA, **cambio}
    with pytest.raises((MS.ErrorModelo, AASC.ErrorAAS)) as exc:
        MS.ejecutar_rest(**pedido, cliente=pbi.cliente())
    assert pbi.pedidos == []
    if cambio.get("token"):
        assert cambio["token"] not in str(exc.value)


@pytest.mark.parametrize("falla", [httpx.ConnectError(f"no anda {TOKEN}"), httpx.ReadTimeout("tarde")])
def test_un_corte_de_red_no_muestra_el_token(falla):
    with pytest.raises(MS.ErrorModelo) as exc:
        MS.ejecutar_rest(MODELO, TOKEN, DAX, None, PowerBI(falla=falla).cliente())
    assert TOKEN not in str(exc.value) and exc.value.__suppress_context__


# ──────────────────────────────────────────────────────────────── endpoints ──
BASE = "/api/modelo-semantico"


def _esperar(client, job_id, timeout=60):
    fin = time.time() + timeout
    while time.time() < fin:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] in ("terminado", "error", "cancelado"):
            return job
        time.sleep(0.05)
    raise AssertionError("El trabajo no terminó")


def test_leer_por_la_api(client):
    r = client.post(f"{BASE}/leer", files={"archivo": ("Ventas 2024.pbit", _zip({
        "DataModelSchema": json.dumps({"model": tmsl()["model"]}).encode("utf-16-le")}))})
    assert r.status_code == 200, r.text
    assert r.json()["nombre"] == "Ventas 2024" and r.json()["sugerido"]["medida"] == VENTAS


def test_leer_por_la_api_rechaza_lo_roto_y_lo_enorme(client, monkeypatch):
    r = client.post(f"{BASE}/leer", files={"archivo": ("x.bim", b"{")})
    assert r.status_code == 400 and "JSON" in r.json()["detail"]
    monkeypatch.setattr(MS, "TOPE_ARCHIVO", 1_000)
    r = client.post(f"{BASE}/leer", files={"archivo": ("x.bim", b" " * 2_000)})
    assert r.status_code == 413 and "MB" in r.json()["detail"]


def test_consulta_por_la_api(client):
    cuerpo = {"fecha": FECHA, "medidas": [VENTAS, {"tabla": "_Medidas", "nombre": "Visitas"}],
              "dimensiones": [LINEA], "meses": 60,
              "filtros": [{"tabla": "Cliente", "columna": "Activo", "valores": [True, 1, "1"]}]}
    r = client.post(f"{BASE}/consulta", json=cuerpo)
    assert r.status_code == 200, r.text
    assert r.json()["columnas"] == {"fecha": "Mes", "valor": "Ventas", "dimensiones": ["Línea"],
                                    "explicativas": ["Visitas"]}
    # JSON distingue true, 1 y "1": en DAX tampoco son lo mismo
    assert '{TRUE(), 1, "1"}' in r.json()["dax"]
    r = client.post(f"{BASE}/consulta", json={**cuerpo, "medidas": []})
    assert r.status_code == 400 and "medida" in r.json()["detail"]


@pytest.fixture
def pbi(monkeypatch):
    """Power BI de mentira también para el trabajo en segundo plano."""
    falso = PowerBI(cuerpo=_filas(
        {"[Mes]": "2024-01-01T00:00:00", "[Línea]": "Onco", "[Ventas]": 10},
        {"[Mes]": "2024-02-01T00:00:00", "[Línea]": "Onco", "[Ventas]": 12.5}))
    monkeypatch.setattr(MS, "_cliente_http", falso.cliente)
    return falso


def _pedido_rest(**extra):
    return {"via": "rest", "dax": DAX, "nombre": "Serie", "modelo_id": MODELO, "area_id": AREA, "token": TOKEN, **extra}


def test_traer_por_rest_deja_un_dataset_y_no_deja_el_token(client, pbi, tmp_root, caplog):
    caplog.set_level("DEBUG")
    r = client.post(f"{BASE}/traer", json=_pedido_rest())
    assert r.status_code == 200, r.text
    job = _esperar(client, r.json()["id"])
    assert job["status"] == "terminado", job
    res = job["result"]
    assert res["filas"] == 2 and res["avisos"] == []
    meta = storage.load_meta(res["dataset_id"])
    assert meta.name == "Serie" and [c["name"] for c in meta.columns] == ["Mes", "Línea", "Ventas"]
    assert storage.clasificar_columnas(meta.id)["fechas"] == ["Mes"]
    assert storage.dataset_activo()["id"] == meta.id
    # el token no quedó en ningún lado
    assert TOKEN not in json.dumps(job) and TOKEN not in r.text and TOKEN not in caplog.text
    assert not [p for p in tmp_root.rglob("*") if p.is_file() and TOKEN.encode() in p.read_bytes()]


def test_una_medida_que_no_se_suma_llega_al_pronostico_como_promedio(client, pbi):
    """«Rentabilidad» no dice por el nombre que es un cociente: lo dice el modelo, y sumarla daría un disparate."""
    from app.core.pronostico import datos

    pbi.cuerpo = _filas(*({"[Mes]": f"2024-{m:02d}-01T00:00:00", "[Rentabilidad]": 0.3 + m / 100} for m in range(1, 13)))
    ds = {}
    for no_suman in (["Rentabilidad"], []):
        job = _esperar(client, client.post(f"{BASE}/traer", json=_pedido_rest(no_suman=no_suman)).json()["id"])
        ds[bool(no_suman)] = datos.sugerir(job["result"]["dataset_id"])["sugerido"]
    assert (ds[True]["agregacion"], ds[False]["agregacion"]) == ("avg", "sum")


def test_traer_sin_filas_o_con_error_lo_dice_sin_dejar_dataset(client, pbi):
    antes = len(storage.list_datasets())
    pbi.cuerpo = _filas()
    vacio = _esperar(client, client.post(f"{BASE}/traer", json=_pedido_rest()).json()["id"])
    assert vacio["status"] == "error" and "no devolvió" in vacio["error"]["message"]
    pbi.status, pbi.cuerpo = 401, {"error": {"code": "x", "message": f"bad {TOKEN}"}}
    vencido = _esperar(client, client.post(f"{BASE}/traer", json=_pedido_rest()).json()["id"])
    assert vencido["status"] == "error" and "token" in vencido["error"]["message"]
    assert TOKEN not in json.dumps(vencido)
    assert len(storage.list_datasets()) == antes


@pytest.mark.parametrize("cambio,status", [
    ({"modelo_id": "ventas"}, 400), ({"modelo_id": None}, 400), ({"token": None}, 400), ({"token": "a b"}, 400),
    ({"dax": "SELECT 1"}, 400), ({"via": "conector"}, 400), ({"via": "conector", "connector_id": "no_existe"}, 404),
    ({"via": "ftp"}, 422), ({"dax": None}, 422),
])
def test_un_pedido_invalido_se_corta_antes_y_no_repite_el_token(client, pbi, cambio, status):
    """El 422 de fábrica de FastAPI devuelve el cuerpo recibido, token incluido."""
    r = client.post(f"{BASE}/traer", json=_pedido_rest(**cambio))
    assert r.status_code == status, r.text
    assert TOKEN not in r.text and pbi.pedidos == []


def test_un_422_sin_un_campo_tampoco_repite_el_token(client):
    r = client.post(f"{BASE}/traer", json={"via": "rest", "token": TOKEN})
    assert r.status_code == 422 and TOKEN not in r.text
    assert {tuple(e["loc"]) for e in r.json()["detail"]} >= {("body", "dax")}


def test_traer_respeta_la_licencia(client, pbi, monkeypatch):
    monkeypatch.setattr(L, "current_tier", lambda: L.TIERS["demo"])
    assert client.post(f"{BASE}/traer", json=_pedido_rest()).status_code == 402
    con_tope = replace(L.TIERS["demo"], sql_connectors=True, max_rows=1)
    monkeypatch.setattr(L, "current_tier", lambda: con_tope)
    antes = len(storage.list_datasets())
    job = _esperar(client, client.post(f"{BASE}/traer", json=_pedido_rest()).json()["id"])
    assert job["status"] == "error" and "filas" in job["error"]["message"]
    assert len(storage.list_datasets()) == antes


def test_traer_por_un_conector_guardado(client, monkeypatch):
    leidas = []

    def leer(perfil, dax, limite=None, schema=None, AS=None):
        leidas.append((perfil["host"], dax, schema))
        return pd.DataFrame({"[Mes]": pd.to_datetime(["2024-01-01"]), "Producto[Línea]": ["Onco"], "[Ventas]": [3]})

    monkeypatch.setattr(AASC, "leer", leer)
    aas = C.save_profile({"engine": "aas", "host": "powerbi://api/x", "database": "MDW", "password": "clave"})["id"]
    sql = C.save_profile({"engine": "sqlite", "database": ":memory:"})["id"]
    try:
        cuerpo = {"via": "conector", "dax": DAX, "nombre": " ", "connector_id": aas}
        r = client.post(f"{BASE}/traer", json=cuerpo)
        job = _esperar(client, r.json()["id"])
        assert job["status"] == "terminado", job
        meta = storage.load_meta(job["result"]["dataset_id"])
        assert [c["name"] for c in meta.columns] == ["Mes", "Línea", "Ventas"] and meta.name
        assert leidas == [("powerbi://api/x", DAX, None)]
        r = client.post(f"{BASE}/traer", json={**cuerpo, "connector_id": sql})
        assert r.status_code == 400 and "Analysis Services" in r.json()["detail"]
    finally:
        C.delete_profile(aas)
        C.delete_profile(sql)
