"""Cualquier modelo semántico (Power BI, Fabric, Analysis Services) como origen de una serie mensual.

``conector_aas`` lee los datos de un modelo, pero sólo adentro de la suite (usa
ADOMD.NET) y hay que saber DAX. Este módulo cubre lo que falta para que el
programa solo pueda proyectar una medida de un modelo que nunca vio:

1. **leer** la definición (``leer_modelo``): ``model.bim``, ``.pbit``, un PBIP o
   una carpeta TMDL en ``.zip``, o un ``.tmdl`` suelto. Es estructura, no datos;
2. **sugerir** fecha, medida y dimensiones mirando esa estructura;
3. **escribir** el DAX que trae la serie por mes (``consulta_dax``);
4. **traer** los datos por la API REST de Power BI (``ejecutar_rest``), que no
   necesita Windows ni instalar nada.

Un archivo ajeno se lee en memoria y con topes: nunca se extrae a disco. El
token de Power BI no se guarda, no se registra y no sale en ningún mensaje.
"""
from __future__ import annotations

import io
import json
import math
import re
import unicodedata
import zipfile
import zlib
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pandas as pd

from . import conector_aas as AASC

MB = 1024 * 1024
TOPE_ARCHIVO = 50 * MB              # un .pbit no lleva datos: rara vez pasa de unos pocos MB
TOPE_ENTRADA = 64 * MB              # cada archivo del zip, ya descomprimido
TOPE_TOTAL = 128 * MB               # todo lo que se lee de un zip, ya descomprimido
MAX_ENTRADAS = 5_000
MAX_DIMENSIONES, MAX_EXPLICATIVAS = 8, 6
MESES_MAX = 600

COMO_EXPORTAR = ("En Power BI Desktop usá Archivo → Exportar → Plantilla de Power BI (.pbit), o guardalo como "
                 "proyecto (PBIP) y subí la carpeta en un .zip.")
FORMATOS = "Se aceptan .pbit, model.bim (o .json), .tmdl y un .zip con un PBIP o una carpeta TMDL."


class ErrorModelo(RuntimeError):
    """Algo que el usuario tiene que corregir, dicho para el usuario."""


# ───────────────────────────────────────────────────────── el modelo leído ──
@dataclass(frozen=True)
class _Columna:
    nombre: str
    tipo: str
    oculta: bool = False
    clave: bool = False


@dataclass(frozen=True)
class _Medida:
    tabla: str
    nombre: str
    expresion: str
    formato: str = ""
    carpeta: str = ""
    oculta: bool = False


@dataclass(frozen=True)
class _Tabla:
    nombre: str
    oculta: bool
    es_calendario: bool             # marcada como tabla de fechas
    columnas: tuple[_Columna, ...]
    medidas: tuple[_Medida, ...]


@dataclass(frozen=True)
class _Relacion:
    desde: tuple[str, str]
    hacia: tuple[str, str]
    activa: bool
    a_uno: bool                     # el lado «hacia» no repite valores: es una dimensión


@dataclass(frozen=True)
class _Modelo:
    nombre: str
    tablas: tuple[_Tabla, ...]
    relaciones: tuple[_Relacion, ...]
    fecha_automatica: bool = False


# ─────────────────────────────────────────────────────────────── archivos ────
def leer_modelo(ruta: Path) -> dict[str, Any]:
    """El catálogo (tablas, columnas, medidas, relaciones y sugerencia) de un archivo de modelo."""
    ruta = Path(ruta)
    if not ruta.is_file():
        raise ErrorModelo(f"No existe el archivo «{ruta.name}».")
    if ruta.stat().st_size > TOPE_ARCHIVO:
        raise ErrorModelo(f"El archivo pasa los {TOPE_ARCHIVO // MB} MB: la definición de un modelo no ocupa tanto.")
    return leer_bytes(ruta.name, ruta.read_bytes())


def leer_bytes(nombre: str, crudo: bytes) -> dict[str, Any]:
    """Lo mismo que ``leer_modelo`` con el contenido ya en memoria (así llega una subida)."""
    if not crudo:
        raise ErrorModelo("El archivo llegó vacío.")
    sufijo, propio, avisos = Path(nombre).suffix.lower(), "", []
    if sufijo in (".bim", ".json", ".xmla"):
        definicion, formato = _json(crudo, nombre), "TMSL"
    elif sufijo == ".tmdl":
        definicion, formato = _tmdl_a_tmsl([(nombre, _texto(crudo, nombre))]), "TMDL"
    elif sufijo in (".pbit", ".zip", ".pbix"):
        definicion, formato, propio, avisos = _de_zip(crudo)
    else:
        raise ErrorModelo(f"«{nombre}» no es un modelo semántico. {FORMATOS}")
    modelo = _modelo(definicion, Path(nombre).stem)
    return _catalogo(replace(modelo, nombre=propio or modelo.nombre), formato, avisos)


def _texto(crudo: bytes, nombre: str) -> str:
    """El texto, venga en UTF-8 o en UTF-16 (el ``DataModelSchema`` de un .pbit suele venir sin marca)."""
    if crudo[:2] in (b"\xff\xfe", b"\xfe\xff"):
        codec = "utf-16"
    elif crudo[1:2] == b"\0":
        codec = "utf-16-le"
    else:
        codec = "utf-8-sig"
    try:
        return crudo.decode(codec).lstrip("\ufeff")
    except UnicodeDecodeError as exc:
        raise ErrorModelo(f"«{nombre}» no es un archivo de texto legible. {FORMATOS}") from exc


def _json(crudo: bytes, nombre: str) -> Any:
    try:
        return json.loads(_texto(crudo, nombre))
    except (ValueError, RecursionError) as exc:
        raise ErrorModelo(f"«{nombre}» está cortado o dañado: no es un JSON válido.") from exc


class _Zip:
    """Un .zip ajeno, leído en memoria y con topes. Nada se extrae a disco."""

    def __init__(self, crudo: bytes) -> None:
        try:
            self._z = zipfile.ZipFile(io.BytesIO(crudo))
        except (zipfile.BadZipFile, ValueError, OSError) as exc:
            raise ErrorModelo(f"El archivo está dañado o incompleto. {FORMATOS}") from exc
        infos = [i for i in self._z.infolist() if not i.is_dir()]
        if len(infos) > MAX_ENTRADAS:
            raise ErrorModelo(f"El .zip trae demasiados archivos ({len(infos)}): subí sólo la carpeta del modelo.")
        self._infos = {self._ruta(i.filename): i for i in infos}
        self._leido = 0

    @staticmethod
    def _ruta(nombre: str) -> str:
        ruta = nombre.replace("\\", "/")
        if ruta.startswith("/") or ":" in ruta or ".." in ruta.split("/"):
            raise ErrorModelo("El .zip trae rutas que se salen de su carpeta: no se abre.")
        return ruta

    def rutas(self) -> list[str]:
        """Los archivos, sin los que agrega macOS al comprimir."""
        return sorted(r for r in self._infos if not r.startswith("__MACOSX/") and not Path(r).name.startswith("._"))

    def leer(self, ruta: str) -> bytes:
        info = self._infos[ruta]
        if info.flag_bits & 0x1:
            raise ErrorModelo("El .zip tiene contraseña: volvé a comprimirlo sin ella.")
        # bz2 y lzma no se descomprimen de a poco: unos KB pueden dar cientos de MB en una sola lectura.
        if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise ErrorModelo("El .zip usa una compresión que Power BI no usa: volvé a armarlo con la opción común.")
        # Se mide lo que sale de verdad: el tamaño declarado lo escribe quien armó el archivo.
        tope = min(TOPE_ENTRADA, TOPE_TOTAL - self._leido)
        try:
            with self._z.open(info) as f:
                datos = f.read(tope + 1)
        except (zipfile.BadZipFile, zlib.error, EOFError, OSError, NotImplementedError, RuntimeError) as exc:
            raise ErrorModelo(f"«{ruta}» está dañado adentro del archivo.") from exc
        if len(datos) > tope:
            raise ErrorModelo("El contenido del archivo es demasiado grande para ser la definición de un modelo.")
        self._leido += len(datos)
        return datos


_SIN_TABLAS = {"cultures", "perspectives", "roles", "tmdlscripts"}     # partes de un PBIP que acá no dicen nada


def _de_zip(crudo: bytes) -> tuple[Any, str, str, list[str]]:
    """(definición TMSL, formato, nombre propio, avisos) de un .pbit, un PBIP o una carpeta TMDL."""
    z = _Zip(crudo)
    rutas = z.rutas()
    if "DataModelSchema" in rutas:
        return _json(z.leer("DataModelSchema"), "DataModelSchema"), "PBIT", "", []
    if "DataModel" in rutas:
        raise ErrorModelo("Un .pbix guarda el modelo comprimido en un formato cerrado que no se puede leer. "
                          + COMO_EXPORTAR)
    modelos: dict[str, list[str]] = {}
    for r in rutas:
        partes = r.split("/")
        if r.lower().endswith(".tmdl") and not _SIN_TABLAS & {p.lower() for p in partes[:-1]}:
            modelos.setdefault(_carpeta_tmdl(partes), []).append(r)
        elif r.lower().endswith(".bim"):
            modelos.setdefault("/".join(partes[:-1]), []).append(r)
    if not modelos:
        raise ErrorModelo(f"El archivo no trae la definición de ningún modelo. {FORMATOS} {COMO_EXPORTAR}")
    carpeta = min(modelos)
    avisos = [] if len(modelos) == 1 else [
        f"El .zip trae más de un modelo: se leyó «{carpeta or 'el primero'}». Para usar otro, subilo solo."]
    # En un PBIP el nombre que se ve en Power BI es el de la carpeta; adentro suele haber un código.
    es_pbip = re.fullmatch(r"(.+)\.(?:SemanticModel|Dataset)", carpeta.split("/")[-1], re.I)
    propio = es_pbip[1] if es_pbip else ""
    tmdl = [r for r in modelos[carpeta] if r.lower().endswith(".tmdl")]
    if tmdl:
        return _tmdl_a_tmsl((r, _texto(z.leer(r), r)) for r in tmdl), "TMDL", propio, avisos
    bim = modelos[carpeta][0]
    return _json(z.leer(bim), bim), "TMSL", propio, avisos


def _carpeta_tmdl(partes: list[str]) -> str:
    """La carpeta del modelo a la que pertenece un .tmdl, para no mezclar dos modelos del mismo zip."""
    carpetas = partes[:-1]
    if carpetas and carpetas[-1].lower() == "tables":
        carpetas = carpetas[:-1]
    if carpetas and carpetas[-1].lower() == "definition":
        carpetas = carpetas[:-1]
    return "/".join(carpetas)


# ─────────────────────────────────────────────────────────────────── TMDL ────
@dataclass
class _Nodo:
    tipo: str
    nombre: str = ""
    expresion: str = ""
    es_ref: bool = False
    props: dict[str, str] = field(default_factory=dict)
    hijos: list[_Nodo] = field(default_factory=list)

    def buscar(self, tipo: str) -> Iterator[_Nodo]:
        """Los objetos de ese tipo, a cualquier profundidad (con una pila: el archivo puede ser muy hondo)."""
        faltan = self.hijos[::-1]
        while faltan:
            nodo = faltan.pop()
            if nodo.tipo == tipo:
                yield nodo
            else:
                faltan.extend(reversed(nodo.hijos))


_CITADO = r"'(?:[^']|'')*'"
_PROPIEDAD = re.compile(r"([A-Za-z]\w*)\s*:\s*(.*)")
_OBJETO = re.compile(rf"(ref\s+)?([A-Za-z]\w*)(?:\s+({_CITADO}|[^\s='][^\s=]*))?\s*(=\s*(.*))?")
_VALOR_CITADO = re.compile(r'"(?:[^"]|"")*"')


def _descitar(nombre: str) -> str:
    return nombre[1:].removesuffix("'").replace("''", "'") if nombre.startswith("'") else nombre


def _sangria(linea: str) -> int:
    ancha = linea.expandtabs(4)
    return len(ancha) - len(ancha.lstrip())


def _arbol_tmdl(archivo: str, texto: str) -> _Nodo:
    """Un TMDL como árbol de objetos. La jerarquía la da la sangría, como en Python.

    Las expresiones (DAX y M) se saltean enteras: adentro puede haber un renglón
    ``table = 1`` que no declara ninguna tabla. Van dos niveles más adentro que
    el objeto (uno, si son de una propiedad) o entre tres comillas invertidas.
    """
    lineas = re.split(r"\r\n|\r|\n", texto)
    unidad = min((s for s in map(_sangria, filter(str.strip, lineas)) if s), default=4)
    raiz = _Nodo("raiz")
    pila: list[tuple[int, _Nodo]] = [(-1, raiz)]
    i = 0
    while i < len(lineas):
        renglon, nivel = lineas[i].strip(), _sangria(lineas[i])
        i += 1
        if not renglon or renglon.startswith("//"):         # «///» es la descripción del objeto que sigue
            continue
        while pila[-1][0] >= nivel:
            pila.pop()
        padre = pila[-1][1]
        if m := _PROPIEDAD.fullmatch(renglon):
            padre.props[m[1].lower()] = _valor_tmdl(m[2])
        elif m := _OBJETO.fullmatch(renglon):
            nodo = _Nodo(m[2].lower(), _descitar(m[3] or ""), (m[5] or "").strip(), bool(m[1]))
            if m[4] and nodo.expresion in ("", "```"):
                nodo.expresion, i = _bloque(archivo, lineas, i, nodo.expresion, nivel + unidad * (2 if m[3] else 1))
            if not m[3] and not m[4]:
                padre.props[nodo.tipo] = "true"              # «isHidden» a secas vale «isHidden: true»
            padre.hijos.append(nodo)
            pila.append((nivel, nodo))
    return raiz


def _bloque(archivo: str, lineas: list[str], i: int, abre: str, minimo: int) -> tuple[str, int]:
    """La expresión que empieza en el renglón ``i`` y el renglón donde sigue el resto."""
    cuerpo: list[str] = []
    if abre:
        while i < len(lineas):
            linea = lineas[i].rstrip()
            i += 1
            if linea.endswith("```"):
                return _sin_margen([*cuerpo, linea[:-3]]), i
            cuerpo.append(linea)
        raise ErrorModelo(f"«{archivo}» tiene una expresión sin cerrar (faltan las ``` del final): está cortado.")
    while i < len(lineas) and (not lineas[i].strip() or _sangria(lineas[i]) >= minimo):
        cuerpo.append(lineas[i])
        i += 1
    return _sin_margen(cuerpo), i


def _sin_margen(lineas: list[str]) -> str:
    anchas = [x.expandtabs(4).rstrip() for x in lineas]
    margen = min((_sangria(x) for x in anchas if x), default=0)
    return "\n".join(x[margen:] for x in anchas).strip("\n")


def _valor_tmdl(v: str) -> str:
    v = v.strip()
    # ``"$"#,0`` empieza con comillas y no está citado: tienen que abrir y cerrar el valor entero.
    return v[1:-1].replace('""', '"') if _VALOR_CITADO.fullmatch(v) else v


def _referencia_tmdl(v: str) -> tuple[str, str]:
    """``'Ventas d''Or'.Fecha`` → tabla y columna."""
    m = re.fullmatch(rf"({_CITADO}|[^.']+)\.({_CITADO}|.+)", v)
    return (_descitar(m[1]), _descitar(m[2])) if m else ("", "")


def _tmdl_a_tmsl(archivos: Iterable[tuple[str, str]]) -> dict[str, Any]:
    """Los archivos TMDL como el diccionario de un ``model.bim``: de ahí en más hay un solo camino."""
    tablas: dict[str, dict[str, Any]] = {}
    relaciones: list[dict[str, Any]] = []
    nombre = ""
    for archivo, texto in archivos:
        raiz = _arbol_tmdl(archivo, texto)
        nombre = nombre or next((n.nombre for n in raiz.buscar("database")), "")
        for t in raiz.buscar("table"):
            if t.es_ref and not t.hijos:                    # sólo fija el orden de las tablas
                continue
            # Una tabla puede estar repartida entre archivos (p. ej. todas las medidas en uno).
            destino = tablas.setdefault(t.nombre.casefold(), {"name": t.nombre, "columns": [], "measures": []})
            destino.update(isHidden=t.props.get("ishidden", destino.get("isHidden")),
                           dataCategory=t.props.get("datacategory", destino.get("dataCategory")))
            destino["columns"] += [
                {"name": c.nombre, "dataType": c.props.get("datatype", ""), "type": c.props.get("type"),
                 "isHidden": c.props.get("ishidden"), "isKey": c.props.get("iskey")} for c in t.buscar("column")]
            destino["measures"] += [
                {"name": m.nombre, "expression": m.expresion, "formatString": m.props.get("formatstring"),
                 "displayFolder": m.props.get("displayfolder"), "isHidden": m.props.get("ishidden")}
                for m in t.buscar("measure")]
        for r in raiz.buscar("relationship"):
            (dt, dc), (ht, hc) = (_referencia_tmdl(r.props.get(k, "")) for k in ("fromcolumn", "tocolumn"))
            relaciones.append({"fromTable": dt, "fromColumn": dc, "toTable": ht, "toColumn": hc,
                               "isActive": r.props.get("isactive", True),
                               "toCardinality": r.props.get("tocardinality", "one")})
    return {"name": nombre, "model": {"tables": list(tablas.values()), "relationships": relaciones}}


# ─────────────────────────────────────────────────────────────────── TMSL ────
_GUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)
_AUTOMATICAS = ("LocalDateTable_", "DateTableTemplate_")    # las arma Power BI solo, una por columna de fecha


def _modelo(definicion: Any, respaldo: str) -> _Modelo:
    base = _base_tmsl(definicion)
    m = base["model"]
    crudas = [t for t in _lista(m, "tables") if _txt(t.get("name"))]
    tablas = tuple(_tabla(t) for t in crudas if not _txt(t["name"]).startswith(_AUTOMATICAS))
    if not tablas:
        raise ErrorModelo(f"El archivo no tiene ninguna tabla: no es la definición de un modelo. {FORMATOS}")
    nombre = _txt(base.get("name"))
    if not nombre or _GUID.fullmatch(nombre) or nombre.lower() in ("model", "semanticmodel"):
        nombre = respaldo
    return _Modelo(nombre, tablas, tuple(_relaciones(m)), len(tablas) < len(crudas))


def _base_tmsl(d: Any) -> dict[str, Any]:
    """La base (``{name, model}``), también adentro de un script «CREATE OR REPLACE» de SSMS."""
    for verbo in ("createOrReplace", "create", "alter"):
        if isinstance(d, dict) and isinstance(d.get(verbo), dict):
            d = d[verbo].get("database")
    if isinstance(d, dict) and isinstance(d.get("tables"), list):
        d = {"name": d.get("name"), "model": d}
    if not isinstance(d, dict) or not isinstance(d.get("model"), dict):
        raise ErrorModelo(f"El JSON no es la definición de un modelo semántico (falta «model»). {FORMATOS}")
    return d


def _lista(d: Mapping[str, Any], clave: str) -> list[dict[str, Any]]:
    v = d.get(clave)
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def _txt(v: Any) -> str:
    """Un texto de TMSL: los que tienen saltos de línea vienen partidos en una lista."""
    if isinstance(v, list):
        return "\n".join(str(x) for x in v)
    return "" if v is None else str(v)


def _si(v: Any) -> bool:
    return str(v).lower() == "true"


def _tabla(t: dict[str, Any]) -> _Tabla:
    nombre = _txt(t["name"])
    columnas = tuple(
        _Columna(_txt(c["name"]), _txt(c.get("dataType")), _si(c.get("isHidden")), _si(c.get("isKey")))
        for c in _lista(t, "columns") if _txt(c.get("name")) and _txt(c.get("type")).lower() != "rownumber")
    medidas = tuple(
        _Medida(nombre, _txt(m["name"]), _txt(m.get("expression")).strip(), _txt(m.get("formatString")),
                _txt(m.get("displayFolder")), _si(m.get("isHidden")))
        for m in _lista(t, "measures") if _txt(m.get("name")))
    return _Tabla(nombre, _si(t.get("isHidden")), _txt(t.get("dataCategory")).lower() == "time", columnas, medidas)


def _relaciones(m: dict[str, Any]) -> Iterator[_Relacion]:
    for r in _lista(m, "relationships"):
        dt, dc, ht, hc = (_txt(r.get(k)) for k in ("fromTable", "fromColumn", "toTable", "toColumn"))
        if all((dt, dc, ht, hc)) and not ht.startswith(_AUTOMATICAS) and not dt.startswith(_AUTOMATICAS):
            yield _Relacion((dt, dc), (ht, hc), not _es_falso(r.get("isActive")),
                            _txt(r.get("toCardinality") or "one").lower() == "one")


def _es_falso(v: Any) -> bool:
    return str(v).lower() == "false"


# ─────────────────────────────────────────────────────────────── catálogo ────
def _catalogo(m: _Modelo, formato: str, avisos: list[str]) -> dict[str, Any]:
    a = _Analisis(m)
    sugerido, propios = _sugerir(m, a)
    return {
        "nombre": m.nombre, "formato": formato,
        "tablas": [{
            "nombre": t.nombre, "oculta": t.oculta,
            "columnas": [{"nombre": c.nombre, "tipo": c.tipo, "oculta": c.oculta} for c in t.columnas],
            "medidas": [{"nombre": x.nombre, "expresion": x.expresion, "formato": x.formato,
                         "carpeta": x.carpeta, "oculta": x.oculta, "suma": a.lectura(x).clase <= SUMA}
                        for x in t.medidas]} for t in m.tablas],
        "relaciones": [{"desde_tabla": r.desde[0], "desde_columna": r.desde[1], "hacia_tabla": r.hacia[0],
                        "hacia_columna": r.hacia[1], "activa": r.activa} for r in m.relaciones],
        "sugerido": sugerido, "avisos": [*avisos, *propios]}


# ───────────────────────────────────────────────────────────── sugerencia ────
DIRECTA, SUMA, NO_SUMA, CORRIDA = range(4)      # de la mejor serie para proyectar a la peor

# Una sola pasada, y lo que quedó sin cerrar llega hasta el final: buscar cada cosa por separado tarda
# minutos con un archivo roto a propósito.
_PIEZA = re.compile(r"""(?P<nota>//[^\n]*|--[^\n]*|/\*.*?(?:\*/|\Z))|(?P<texto>"[^"]*(?:""[^"]*)*(?:"|\Z))"""
                    r"""|(?P<citado>'[^']*(?:''[^']*)*(?:'|\Z))|(?P<corchete>\[[^\]]*(?:\]\][^\]]*)*(?:\]|\Z))"""
                    r"""|(?P<palabra>[^\W\d][\w.]*)|(?P<espacio>\s+)|(?P<signo>\w+|.)""", re.S)
_CORRIDAS = re.compile(r"(?:TOTAL|DATES)(?:YTD|QTD|MTD|WTD)|DATESINPERIOD|DATESBETWEEN|SAMEPERIODLASTYEAR|DATEADD|"
                       r"PARALLELPERIOD|PREVIOUS\w+|NEXT\w+|(?:OPENING|CLOSING)BALANCE\w+|(?:FIRST|LAST)DATE|"
                       r"(?:FIRST|LAST)NONBLANK\w*|WINDOW|OFFSET|INDEX")
_COCIENTES = re.compile(r"DIVIDE|AVERAGE[AX]?|MEDIANX?|M(?:IN|AX)[AX]?|(?:APPROXIMATE)?DISTINCTCOUNT\w*|RANKX?|"
                        r"PERCENTILEX?\..+|STDEVX?\..+|VARX?\..+|GEOMEANX?\w*|PRODUCTX?|FORMAT|SELECTEDVALUE|"
                        r"VALUES|DISTINCT|RAND\w*")
_SUMAN = re.compile(r"SUMX?|COUNT|COUNT[AX]|COUNTAX|COUNTROWS")

_N_CORRIDA = re.compile(r"\b(?:ytd|qtd|mtd|acum\w*|ly|py|aa|yoy|mom|anterior|previo|movil|mat|var|variacion|"
                        r"crecimiento|delta)\b")
_N_COCIENTE = re.compile(r"%|\b(?:pct|porc\w*|ratio|tasa|promedio|prom|avg|average|medio|participacion|share|"
                         r"cobertura|precio|price)\b")
_N_META = re.compile(r"\b(?:presupuest\w*|budget|objetiv\w*|target|metas?|cuotas?|forecast|proyec\w*|plan|estimad\w*)\b")
_N_PLATA = re.compile(r"\b(?:ventas?|factur\w*|ingresos?|importes?|montos?|revenue|sales|amount)\b")
_N_CANTIDAD = re.compile(r"\b(?:unidades|units|cantidad(?:es)?|volumen|qty|quantity|pedidos?|orders?)\b")
_N_RESTA = re.compile(r"\b(?:cost\w*|gastos?|descuentos?|discount\w*|devoluc\w*|return\w*|bonific\w*|impuestos?|iva)\b")
_N_CALENDARIO = re.compile(r"\b(?:calendar\w*|fechas?|dates?|tiempo|time)\b")
_N_REGISTRO = re.compile(r"\b(?:alta|baja|creacion|created|modific\w*|updated?|vencim\w*|due|nacim\w*|birth|carga)\b")
_N_CLAVE = re.compile(r"\b(?:id|cod|codigo|code|key|clave|sk|pk|fk|guid|uuid|nro|num|numero|number|sku|ean)\b")
_N_NO_SE_SUMA = re.compile(r"\b(?:ano|anio|year|mes(?:es)?|month|dia|day|semana|week|trimestre|quarter|orden|sort)\b")
_N_DETALLE = re.compile(r"\b(?:e ?mail|correo|telefono|phone|direccion|address|url|web|imagen|foto|image|cuit|cuil|dni|"
                        r"cnpj|rut|documento|comentarios?|observacion\w*|descripcion|description|notas?|detalle)\b")
_N_NEGOCIO = re.compile(r"\b(?:region|pais|country|provincia|estado|state|zona|filial|sucursal|canal|channel|linea|line|"
                        r"marca|brand|categoria|category|familia|family|segmento|segment|tipo|type|rubro|division|"
                        r"negocio|laboratorio|area|grupo|group|clase)\b")


def _norm(nombre: str) -> str:
    """«IdProducto» → «id producto», «Línea_Neg» → «linea neg»: para reconocer palabras en un nombre."""
    partido = re.sub(r"(?<=[a-záéíóúñ])(?=[A-ZÁÉÍÓÚÑ])", " ", nombre)
    plano = unicodedata.normalize("NFKD", partido).encode("ascii", "ignore").decode().lower()
    return " ".join(re.findall(r"[a-z0-9]+|%", plano))


@dataclass(frozen=True)
class _Codigo:
    """Lo que hace falta saber del DAX de una medida: qué cita, qué funciones usa y sobre qué."""

    referencias: tuple[tuple[str, str], ...]        # (tabla o "", columna o medida)
    funciones: tuple[str, ...]
    palabras: frozenset[str]                        # candidatas a nombre de tabla
    divide: bool                                    # por algo que no es un número fijo
    es_una_suma: bool                               # la expresión entera es un solo SUM(…) o SUMX(…)


def _analizar(expresion: str) -> _Codigo:
    # Sin comentarios; los espacios quedan para distinguir `Ventas[Importe]` de `RETURN [Importe]`.
    tokens = [(m.lastgroup, m[0]) for m in _PIEZA.finditer(expresion) if m.lastgroup != "nota"]
    firmes = [t for t in tokens if t[0] != "espacio"]
    parejas = [(tipo, t, sigue) for (tipo, t), (_, sigue) in zip(firmes, [*firmes[1:], ("", "")], strict=False)]
    referencias = []
    for (tipo, texto), (tipo_antes, antes) in zip(tokens, [("", ""), *tokens], strict=False):
        if tipo == "corchete":
            tabla = _descitar(antes) if tipo_antes in ("palabra", "citado") else ""
            referencias.append((tabla.casefold(), texto[1:].removesuffix("]").replace("]]", "]").casefold()))
    funciones = [t.upper() for tipo, t, sigue in parejas if tipo == "palabra" and sigue == "("]
    hondo, cierres = 0, 0                           # cuántas veces se vuelve al nivel de afuera
    for _, texto in firmes:
        hondo += (texto == "(") - (texto == ")")
        cierres += texto == ")" and hondo == 0
    return _Codigo(
        tuple(referencias), tuple(funciones),
        frozenset(_descitar(t).casefold() for tipo, t in firmes if tipo in ("palabra", "citado")),
        any(t == "/" and not sigue[:1].isdigit() for _, t, sigue in parejas),
        bool(firmes) and firmes[0][1].upper() in ("SUM", "SUMX") and cierres == 1 and firmes[-1][1] == ")")


@dataclass(frozen=True)
class _Lectura:
    """De qué depende una medida, siguiendo las medidas que cita."""

    clase: int
    medidas: frozenset[str]
    columnas: frozenset[tuple[str, str]]
    tablas: frozenset[str]


class _Analisis:
    """El modelo indexado para responder qué suma cada medida y qué tabla filtra a cuál."""

    def __init__(self, m: _Modelo) -> None:
        self.modelo = m
        self.tablas = {t.nombre.casefold(): t for t in m.tablas}
        self.medidas = {x.nombre.casefold(): x for t in m.tablas for x in t.medidas}
        self.columnas = {(k, c.nombre.casefold()) for k, t in self.tablas.items() for c in t.columnas}
        self._propias = {k: self._propia(x) for k, x in self.medidas.items()}
        self.citada = Counter(d for x in self._propias.values() for d in x.medidas)

    def _propia(self, m: _Medida) -> _Lectura:
        """Lo que la medida dice por sí sola, sin seguir a las que cita."""
        codigo = _analizar(m.expresion)
        medidas, columnas = set(), set()
        for tabla, objeto in codigo.referencias:
            if (tabla, objeto) in self.columnas:
                columnas.add((tabla, objeto))
            elif objeto in self.medidas:
                medidas.add(objeto)
        return _Lectura(self._clase(m, codigo, bool(medidas)), frozenset(medidas), frozenset(columnas),
                        codigo.palabras & self.tablas.keys())

    @staticmethod
    def _clase(m: _Medida, codigo: _Codigo, cita: bool) -> int:
        nombre = _norm(m.nombre)
        if _N_CORRIDA.search(nombre) or any(_CORRIDAS.fullmatch(f) for f in codigo.funciones):
            return CORRIDA
        if "%" in m.formato or _N_COCIENTE.search(nombre):
            return NO_SUMA
        if codigo.es_una_suma:                      # un cociente ADENTRO de SUMX es por renglón: suma igual
            return DIRECTA
        # Dividir por un número fijo («en miles») no cambia que sea una suma.
        if codigo.divide or any(_COCIENTES.fullmatch(f) for f in codigo.funciones):
            return NO_SUMA
        return SUMA if cita or any(_SUMAN.fullmatch(f) for f in codigo.funciones) else NO_SUMA

    def lectura(self, m: _Medida) -> _Lectura:
        """Con todas las medidas de las que depende. Recorre con una pila: un círculo no la cuelga."""
        vistas, faltan = set(), [m.nombre.casefold()]
        while faltan:
            k = faltan.pop()
            if k not in vistas:
                vistas.add(k)
                faltan.extend(self._propias[k].medidas)
        partes = [self._propias[k] for k in vistas]
        return _Lectura(max(p.clase for p in partes), frozenset(vistas - {m.nombre.casefold()}),
                        frozenset().union(*(p.columnas for p in partes)),
                        frozenset().union(*(p.tablas for p in partes)))

    def alcanza(self, tabla: str, solo_uno: bool = False) -> set[str]:
        """Las tablas que filtran a ``tabla`` por relaciones activas (sus dimensiones, y las de ellas)."""
        vistas, faltan = set(), [tabla.casefold()]
        while faltan:
            actual = faltan.pop()
            for r in self.modelo.relaciones:
                destino = r.hacia[0].casefold()
                if (r.activa and (r.a_uno or not solo_uno) and r.desde[0].casefold() == actual
                        and destino in self.tablas and destino not in vistas):
                    vistas.add(destino)
                    faltan.append(destino)
        return vistas - {tabla.casefold()}

    def es_calendario(self, t: _Tabla) -> bool:
        return t.es_calendario or bool(_N_CALENDARIO.search(_norm(t.nombre)) and _columna_fecha(t) and not t.medidas)

    def hechos(self, m: _Medida | None) -> _Tabla:
        """La tabla que se está midiendo. Las medidas suelen vivir en otra, así que se mira qué suman."""
        candidatas = [self.tablas[k] for k in self.lectura(m).tablas] if m else []
        candidatas = [t for t in candidatas if not self.es_calendario(t)] or list(self.modelo.tablas)
        orden = {t.nombre: i for i, t in enumerate(self.modelo.tablas)}
        return min(candidatas, key=lambda t: (-len(self.alcanza(t.nombre)), not t.columnas, orden[t.nombre]))


def _es_fecha(c: _Columna) -> bool:
    return c.tipo.lower() in ("datetime", "date") or (not c.tipo and _norm(c.nombre) in ("fecha", "date"))


def _columna_fecha(t: _Tabla) -> _Columna | None:
    """La fecha de la tabla: la clave, si no la que se llama «Fecha», y al final las de alta o vencimiento."""
    return min((c for c in t.columnas if _es_fecha(c)), default=None, key=lambda c: (
        not c.clave, _norm(c.nombre) not in ("fecha", "date"), bool(_N_REGISTRO.search(_norm(c.nombre)))))


def _sugerir(m: _Modelo, a: _Analisis) -> tuple[dict[str, Any], list[str]]:
    avisos = []
    if m.fecha_automatica:
        avisos.append("El modelo usa las tablas de fecha automáticas de Power BI: no se muestran.")
    medida = _sugerir_medida(a)
    hechos = a.hechos(medida)
    if medida is None:
        avisos.append(_aviso_sin_medidas(hechos))
    elif a.lectura(medida).clase > SUMA:
        avisos.append(f"«{medida.nombre}» no es una suma simple (o no se puede saber desde el archivo): si el modelo "
                      "tiene una medida que sume, como las ventas del mes, conviene proyectar esa.")
    fecha = _sugerir_fecha(a, hechos)
    if fecha is None:
        avisos.append("No se encontró una columna de fecha: elegila a mano. Tiene que ser de tipo fecha, no un "
                      "texto ni un número como 202401.")
    elif fecha[0].casefold() not in a.alcanza(hechos.nombre) | {hechos.nombre.casefold()}:
        avisos.append(f"«{fecha[0]}» no está relacionada con «{hechos.nombre}»: así todos los meses darían lo mismo.")
    explicativas = _sugerir_explicativas(a, medida, fecha) if medida and fecha else []
    return {
        "fecha": {"tabla": fecha[0], "columna": fecha[1]} if fecha else None,
        "medida": {"tabla": medida.tabla, "nombre": medida.nombre} if medida else None,
        "dimensiones": [{"tabla": t, "columna": c} for t, c in _sugerir_dimensiones(a, hechos)],
        "explicativas": [{"tabla": x.tabla, "nombre": x.nombre} for x in explicativas]}, avisos


def _oculta(a: _Analisis, m: _Medida) -> bool:
    return m.oculta or a.tablas[m.tabla.casefold()].oculta


def _importancia(nombre: str) -> int:
    """Plata, después cantidades, después lo demás; costos y devoluciones al final."""
    n = _norm(nombre)
    if _N_RESTA.search(n):
        return 3
    return 0 if _N_PLATA.search(n) else 1 if _N_CANTIDAD.search(n) else 2


def _sugerir_medida(a: _Analisis) -> _Medida | None:
    """Primero las que suman; entre esas, por nombre, y a igual nombre la más simple y la más citada."""
    def orden(m: _Medida) -> tuple:
        clase = a.lectura(m).clase
        return (_oculta(a, m), bool(_N_META.search(_norm(m.nombre))), max(clase, SUMA), _importancia(m.nombre),
                clase, -a.citada[m.nombre.casefold()])
    return min(a.medidas.values(), key=orden, default=None)


def _aviso_sin_medidas(hechos: _Tabla) -> str:
    numericas = [c for c in hechos.columnas if c.tipo.lower() in ("double", "decimal", "int64")
                 and not _N_CLAVE.search(_norm(c.nombre)) and not _N_NO_SE_SUMA.search(_norm(c.nombre))]
    ejemplo = ""
    if numericas:
        columna = min(numericas, key=lambda c: _importancia(c.nombre))
        ejemplo = f", por ejemplo Total = SUM({_citar(hechos.nombre, columna.nombre)})"
    return f"El modelo no tiene medidas: creá una en Power BI{ejemplo} y volvé a exportarlo."


def _sugerir_fecha(a: _Analisis, hechos: _Tabla) -> tuple[str, str] | None:
    cerca = a.alcanza(hechos.nombre)
    marcadas = [t for t in a.modelo.tablas if t.es_calendario]
    por_fecha = [a.tablas[r.hacia[0].casefold()] for r in a.modelo.relaciones
                 if r.activa and r.desde[0].casefold() == hechos.nombre.casefold()
                 and r.hacia[0].casefold() in a.tablas and _une_fechas(a, r)]
    por_nombre = [t for t in a.modelo.tablas if t.nombre.casefold() in cerca and a.es_calendario(t)]
    for t in [*(t for t in marcadas if t.nombre.casefold() in cerca), *por_fecha, *por_nombre, hechos, *marcadas]:
        columna = _columna_fecha(t)
        if columna:
            return t.nombre, columna.nombre
    return None


def _une_fechas(a: _Analisis, r: _Relacion) -> bool:
    return any(_es_fecha(c) for c in a.tablas[r.hacia[0].casefold()].columnas
               if c.nombre.casefold() == r.hacia[1].casefold())


def _sugerir_dimensiones(a: _Analisis, hechos: _Tabla) -> list[tuple[str, str]]:
    """Textos de negocio de las tablas que describen a los hechos; si no hay, los de la propia tabla."""
    unidas = {(t.casefold(), c.casefold()) for r in a.modelo.relaciones for t, c in (r.desde, r.hacia)}

    def textos(t: _Tabla) -> list[tuple[str, str]]:
        return [(t.nombre, c.nombre) for c in t.columnas
                if c.tipo.lower() == "string" and not c.oculta and not t.oculta
                and (t.nombre.casefold(), c.nombre.casefold()) not in unidas
                and not _N_CLAVE.search(_norm(c.nombre)) and not _N_DETALLE.search(_norm(c.nombre))]

    cerca = a.alcanza(hechos.nombre, solo_uno=True)
    halladas = [d for t in a.modelo.tablas if t.nombre.casefold() in cerca and not a.es_calendario(t)
                for d in textos(t)] or textos(hechos)
    return sorted(halladas, key=lambda d: not _N_NEGOCIO.search(_norm(d[1])))[:MAX_DIMENSIONES]


def _sugerir_explicativas(a: _Analisis, objetivo: _Medida, fecha: tuple[str, str]) -> list[_Medida]:
    """Otras sumas del modelo que no salgan de lo mismo que se proyecta.

    El margen o las ventas del año anterior CONTIENEN las ventas: usarlas para
    explicarlas da un ajuste perfecto que no sirve para proyectar. Por eso se
    descarta toda medida que cite a la elegida, o que use sus mismas columnas.
    """
    propia = a.lectura(objetivo)
    numeros = {(t.nombre.casefold(), c.nombre.casefold()) for t in a.modelo.tablas for c in t.columnas
               if c.tipo.lower() not in ("string", "datetime", "boolean")}

    def sirve(m: _Medida) -> bool:
        otra = a.lectura(m)
        hechos = a.hechos(m).nombre
        return (m is not objetivo and not _oculta(a, m) and otra.clase <= SUMA and not _N_META.search(_norm(m.nombre))
                and objetivo.nombre.casefold() not in otra.medidas and m.nombre.casefold() not in propia.medidas
                and not (propia.columnas & otra.columnas & numeros)
                and fecha[0].casefold() in a.alcanza(hechos) | {hechos.casefold()})

    return [m for m in a.medidas.values() if sirve(m)][:MAX_EXPLICATIVAS]


# ──────────────────────────────────────────────────────────────────── DAX ────
def _campo(ref: Any, clave: str, que: str) -> str:
    v = ref.get(clave) if isinstance(ref, Mapping) else None
    if not isinstance(v, str) or not v.strip():
        raise ErrorModelo(f"Falta {que}.")
    if any(ord(c) < 32 for c in v):
        raise ErrorModelo(f"«{v.strip()[:60]!r}» no es un nombre válido: tiene saltos de línea o tabulaciones.")
    return _sin_punto_y_coma(v)


def _sin_punto_y_coma(v: str) -> str:
    # El control de sólo lectura rechaza cualquier «;» para que no entren dos consultas en una.
    if ";" in v:
        raise ErrorModelo(f"«{v[:60]}» tiene un punto y coma y el control de sólo lectura no lo deja pasar: "
                          "cambialo en el modelo o elegí otro.")
    return v


def _citar(tabla: str, columna: str) -> str:
    return "'" + tabla.replace("'", "''") + "'[" + columna.replace("]", "]]") + "]"


def _columna(ref: Any, que: str) -> str:
    return _citar(_campo(ref, "tabla", f"la tabla de {que}"), _campo(ref, "columna", f"la columna de {que}"))


def _literal(v: Any) -> str:
    if v is None:
        return "BLANK()"
    if isinstance(v, bool):
        return "TRUE()" if v else "FALSE()"
    if isinstance(v, date):
        return f"DATE({v.year}, {v.month}, {v.day})"
    if isinstance(v, int) or (isinstance(v, float) and math.isfinite(v)):
        return repr(v)
    if isinstance(v, str):
        return '"' + _sin_punto_y_coma(v).replace('"', '""') + '"'
    raise ErrorModelo(f"No se puede filtrar por el valor «{str(v)[:60]}».")


def _filtros(filtros: Sequence[Mapping[str, Any]] | None, fecha: str) -> list[tuple[str, str]]:
    """(tabla que filtra, expresión) de cada filtro pedido."""
    salida = []
    for f in filtros or []:
        columna = _columna(f, "un filtro")
        if columna.casefold() == fecha.casefold():
            raise ErrorModelo("El período no se elige con un filtro sobre la fecha: usá la cantidad de meses o desde "
                              "cuándo.")
        valores = list(f.get("valores") or [])
        if not valores:
            raise ErrorModelo(f"El filtro sobre {columna} no tiene ningún valor.")
        salida.append((f["tabla"], f"TREATAS({{{', '.join(map(_literal, valores))}}}, {columna})"))
    return salida


def _unicos(pares: Iterable[tuple[str, str]]) -> list[str]:
    """Nombres sin repetir, ni siquiera cambiando mayúsculas (DAX y DuckDB no las distinguen)."""
    usados: set[str] = set()
    salida = []
    for tabla, nombre in pares:
        base = " ".join(nombre.split()) or "columna"        # el almacén también junta los espacios
        libre = base if base.casefold() not in usados or not tabla else f"{base} ({tabla})"
        n = 2
        while libre.casefold() in usados:
            libre, n = f"{base} ({n})", n + 1
        usados.add(libre.casefold())
        salida.append(libre)
    return salida


def columnas_de_salida(medidas: Sequence[Mapping[str, Any]],
                       dimensiones: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Con qué nombre sale cada columna de ``consulta_dax``. La primera medida es la que se proyecta."""
    if not medidas:
        raise ErrorModelo("Elegí la medida a proyectar.")
    nombres = [_campo(m, "nombre", "el nombre de la medida") for m in medidas]
    dims = [(_campo(d, "tabla", "la tabla de una dimensión"), _campo(d, "columna", "la columna de una dimensión"))
            for d in dimensiones]
    # Un corchete en el nombre de salida obligaría a cada lector a descifrar el escape: van paréntesis.
    pares = [("", "Mes"), ("", nombres[0]), *dims, *(("", n) for n in nombres[1:])]
    alias = _unicos((t, n.replace("[", "(").replace("]", ")")) for t, n in pares)
    return {"fecha": alias[0], "valor": alias[1], "dimensiones": alias[2:2 + len(dims)],
            "explicativas": alias[2 + len(dims):]}


def _desde(desde: date | str) -> str:
    try:
        d = desde if isinstance(desde, date) else date.fromisoformat(str(desde)[:10])
    except ValueError as exc:
        raise ErrorModelo(f"«{str(desde)[:30]}» no es una fecha: escribila como 2021-03-01.") from exc
    if d.year < 1901:
        raise ErrorModelo("La fecha de inicio es anterior a 1901.")
    return f"DATE({d.year}, {d.month}, 1)"


def _ventana(dia: str, medida: str, filtros: str, meses: int, desde: date | str | None) -> list[str]:
    """Las variables ``__Desde`` y ``__Hasta`` (sin incluir) del período."""
    if desde is not None:
        return ["VAR __Hasta = EDATE(DATE(YEAR(TODAY()), MONTH(TODAY()), 1), 1)", f"VAR __Desde = {_desde(desde)}"]
    if isinstance(meses, bool) or not isinstance(meses, int) or not 1 <= meses <= MESES_MAX:
        raise ErrorModelo(f"La cantidad de meses va de 1 a {MESES_MAX}.")
    return [f'VAR __ConDatos = MAXX(SUMMARIZECOLUMNS({dia}, {filtros}"__v", {medida}), {dia})',
            "VAR __Ultimo = IF(ISBLANK(__ConDatos) || __ConDatos > TODAY(), TODAY(), __ConDatos)",
            "VAR __Hasta = EDATE(DATE(YEAR(__Ultimo), MONTH(__Ultimo), 1), 1)",
            f"VAR __Desde = EDATE(__Hasta, -{meses})"]


def consulta_dax(fecha: Mapping[str, Any], medidas: Sequence[Mapping[str, Any]],
                 dimensiones: Sequence[Mapping[str, Any]], meses: int = 72, desde: date | str | None = None,
                 filtros: Sequence[Mapping[str, Any]] | None = None) -> str:
    """El DAX que trae las medidas por mes (y por dimensión), sin suponer que el modelo tiene una columna de mes.

    La primera medida es la que se proyecta; las demás son explicativas. Salen
    las columnas de ``columnas_de_salida``, ordenadas por mes.

    Por qué está escrita así:

    * **La medida se evalúa en el mes entero, no se suma por día.** Sumar los
      días (``GROUPBY`` + ``SUMX``) sólo vale para una suma. Un cliente que
      compra tres días del mes es un cliente, no tres; un margen no es la suma
      de los márgenes. Por eso ``__PorDia`` se usa sólo para saber QUÉ
      combinaciones de mes y dimensión existen —su valor se tira— y después
      cada una se calcula de nuevo con todos los días del mes en el filtro.
    * **El mes filtra la columna de fecha y no una de mes.** No supone que
      exista, y es lo que necesitan las funciones de tiempo: ``TOTALYTD`` y
      compañía reemplazan el filtro de la fecha, aunque el calendario no esté
      marcado como tabla de fechas. Con un filtro sobre ``Calendario[Mes]`` en
      un modelo sin marcar, un acumulado daría lo mismo que el mes.
    * **Las dimensiones filtran solas.** ``__d1`` es la misma columna del modelo
      con otro nombre: conserva su linaje, y ``CALCULATE`` convierte la fila en
      filtro. ``__Mes`` es calculada, no tiene linaje y no filtra: por eso el
      rango va explícito. (``DEFINE COLUMN`` sería más corto, pero Microsoft
      la reserva para uso interno.)
    * **Los filtros van dos veces**: al buscar las combinaciones y al calcular.
      En la segunda envuelven todo con ``CALCULATETABLE``: adentro de cada
      ``CALCULATE`` pisarían el valor de la fila si filtran la misma columna, y
      cada línea mostraría el total de todas.
    * **Lo de la tabla de fechas es al revés: va adentro.** Si el calendario
      está marcado, filtrar su fecha en un ``CALCULATE`` borra los demás filtros
      que tuviera (así funciona ``TOTALYTD``). Una dimensión «Tipo de día» daría
      el mes entero en cada valor; como argumento del mismo ``CALCULATE`` se
      cruza con el rango en vez de perderse.
    * **Sólo la medida a proyectar decide las combinaciones.** Una explicativa
      sin relación con la dimensión tiene valor para todas, y llenaría el
      resultado de filas vacías.

    El período son los últimos ``meses`` hasta el último mes con datos —no hasta
    hoy: un modelo sin actualizar igual tiene historia— y nunca pasa del mes
    actual, porque un calendario suele llegar a fin de año y un acumulado tiene
    valor en los meses que todavía no pasaron. Con ``desde`` se fija el inicio y
    ``meses`` no se usa. El mes en curso sale incompleto: lo decide quien proyecta.
    """
    dia = _columna(fecha, "la fecha")
    salida = columnas_de_salida(medidas, dimensiones)
    refs = ["[" + m["nombre"].replace("]", "]]") + "]" for m in medidas]
    dims = [_columna(d, "una dimensión") for d in dimensiones]
    if len({c.casefold() for c in [dia, *dims]}) <= len(dims):
        raise ErrorModelo("Hay una dimensión repetida, o es la misma columna que la fecha.")
    del_calendario = fecha["tabla"].casefold()
    pedidos = [(f"__Filtro{i}", *f) for i, f in enumerate(_filtros(filtros, dia), 1)]
    usar = "".join(f"{n}, " for n, _, _ in pedidos)
    adentro = [f"TREATAS({{[__d{i}]}}, {c})" for i, (c, d) in enumerate(zip(dims, dimensiones, strict=True), 1)
               if d["tabla"].casefold() == del_calendario]
    adentro += [n for n, tabla, _ in pedidos if tabla.casefold() == del_calendario]
    afuera = [n for n, _, _ in pedidos if n not in adentro]

    mes = f"DATE(YEAR({dia}), MONTH({dia}), 1)"
    claves = "".join(f', "__d{i}", {c}' for i, c in enumerate(dims, 1))
    definir = [
        *(f"VAR {n} = {expresion}" for n, _, expresion in pedidos),
        *_ventana(dia, refs[0], usar, meses, desde),
        f"VAR __Dias = FILTER(ALL({dia}), {dia} >= __Desde && {dia} < __Hasta)",
        f'VAR __PorDia = SUMMARIZECOLUMNS({", ".join([dia, *dims])}, __Dias, {usar}"__v", {refs[0]})',
        f'VAR __Combinaciones = DISTINCT(SELECTCOLUMNS(__PorDia, "__Mes", {mes}{claves}))']
    en_el_mes = ", ".join([f"{dia} >= __Inicio && {dia} < __Fin", *adentro])
    valores = ",\n".join(
        f'            "__v{i}", VAR __Inicio = [__Mes] VAR __Fin = EDATE(__Inicio, 1)\n'
        f"                RETURN CALCULATE({r}, {en_el_mes})" for i, r in enumerate(refs, 1))
    alias = [(salida["fecha"], "__Mes"), *((a, f"__d{i}") for i, a in enumerate(salida["dimensiones"], 1)),
             *((a, f"__v{i}") for i, a in enumerate([salida["valor"], *salida["explicativas"]], 1))]
    columnas = ",\n".join(f"    {_literal(a)}, [{interno}]" for a, interno in alias)
    return ("DEFINE\n" + "\n".join("    " + v for v in definir)
            + "\nEVALUATE\nSELECTCOLUMNS(\n    CALCULATETABLE(\n        ADDCOLUMNS(\n            __Combinaciones,\n"
            + valores + "\n        )" + "".join(f",\n        {n}" for n in afuera) + "\n    ),\n"
            + columnas + f"\n)\nORDER BY [{salida['fecha']}]")


# ────────────────────────────────────────────────────── API REST de Power BI ──
# Fijo en el código: si el servidor fuera un parámetro, el token podría terminar en cualquier lado.
API = "https://api.powerbi.com/v1.0/myorg"
TOPE_FILAS, TOPE_VALORES, TOPE_BYTES = 100_000, 1_000_000, 15_000_000     # los que publica Microsoft
_CREDENCIAL = re.compile(r"[A-Za-z0-9._~+/=-]+")
_FECHA_ISO = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z?")
_AJUSTE = ("tu cuenta necesita permiso de lectura y compilación (Build) sobre el modelo, y un administrador tiene que "
           "tener activado «Dataset Execute Queries REST API» en el portal de administración (Configuración de "
           "integración). Un modelo que vive en Analysis Services no se lee por acá: usá el conector")


def _guid(v: str | None, que: str) -> str:
    v = (v or "").strip()
    if not _GUID.fullmatch(v):
        raise ErrorModelo(f"El identificador {que} no es válido. Es el código con guiones que está en la dirección del "
                          "modelo en app.powerbi.com, como 1a2b3c4d-0000-0000-0000-000000000000.")
    return v


def _limpiar_token(token: str | None) -> str:
    limpio = re.sub(r"^Bearer\s+", "", (token or "").strip(), flags=re.I)
    # Se controla acá y no al enviar: la biblioteca HTTP, ante un carácter inválido, muestra el valor en su error.
    if not _CREDENCIAL.fullmatch(limpio):
        raise ErrorModelo("Falta el token de Power BI." if not limpio else
                          "El token no es válido: copialo entero, en una sola línea y sin espacios.")
    return limpio


def preparar_rest(modelo_id: str | None, token: str | None, dax: str, area_id: str | None = None) -> tuple[str, str, str]:
    """(dirección, token, consulta) ya validados, sin salir a la red: para avisar antes de lanzar el trabajo."""
    grupo = f"/groups/{_guid(area_id, 'del área de trabajo')}" if area_id and area_id.strip() else ""
    url = f"{API}{grupo}/datasets/{_guid(modelo_id, 'del modelo')}/executeQueries"
    try:
        return url, _limpiar_token(token), AASC.solo_lectura(dax)
    except AASC.ErrorAAS as exc:
        raise ErrorModelo(str(exc)) from exc


def _cliente_http() -> httpx.Client:
    return httpx.Client(timeout=httpx.Timeout(240, connect=15), trust_env=True)


def ejecutar_rest(modelo_id: str, token: str, dax: str, area_id: str | None = None,
                  cliente: httpx.Client | None = None) -> pd.DataFrame:
    """El resultado de una consulta DAX de lectura contra un modelo publicado en Power BI o Fabric.

    Sin ``area_id`` busca en «Mi área de trabajo». Lo que haya que contarle al
    usuario (un resultado cortado por los topes de Power BI) va en
    ``df.attrs["avisos"]``.
    """
    url, limpio, consulta = preparar_rest(modelo_id, token, dax, area_id)
    propio = cliente or _cliente_http()
    try:
        # Sin seguir redirecciones: el token no se le manda a ningún otro servidor.
        r = propio.post(url, headers={"Authorization": f"Bearer {limpio}"}, follow_redirects=False,
                        json={"queries": [{"query": consulta}], "serializerSettings": {"includeNulls": True}})
    except httpx.TimeoutException:
        raise ErrorModelo("Power BI tardó demasiado en contestar: probá con menos meses o menos dimensiones.") from None
    except httpx.HTTPError as exc:
        # Sin encadenar la causa: su texto terminaría en el detalle del trabajo.
        raise ErrorModelo(f"No se pudo hablar con Power BI ({type(exc).__name__}): revisá la conexión o el proxy.") from None
    finally:
        if cliente is None:
            propio.close()
    return _resultado(r, limpio)


def _resultado(r: httpx.Response, token: str) -> pd.DataFrame:
    try:
        cuerpo = r.json()
    except ValueError:
        cuerpo = None
    if r.status_code != 200:
        raise ErrorModelo(_explicar(r, cuerpo).replace(token, "•••"))
    if not isinstance(cuerpo, dict):
        raise ErrorModelo("Power BI contestó algo que no es un resultado: probá de nuevo.")
    filas, dichos = _filas(cuerpo)
    if dichos and not filas:
        raise ErrorModelo(f"Power BI no pudo correr la consulta: {dichos[0]}".replace(token, "•••"))
    df = pd.DataFrame(filas)
    avisos = [f"Power BI avisó: {d}".replace(token, "•••") for d in dichos]
    # Una fila más no entraba: casi seguro el resultado está cortado.
    if (len(df) >= TOPE_FILAS or (len(df) + 1) * len(df.columns) > TOPE_VALORES or len(r.content) >= TOPE_BYTES):
        miles = f"{len(df):,}".replace(",", ".")
        avisos.insert(0, f"El resultado llegó al tope de Power BI ({miles} filas) y puede estar cortado. Como sale "
                         "ordenado por mes, faltarían los últimos meses: pedí menos dimensiones o menos meses.")
    df.columns = limpiar_columnas(df.columns)
    df = _con_fechas(df)
    df.attrs["avisos"] = avisos
    return df


def _filas(cuerpo: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """Las filas de la primera tabla y los errores, que con un 200 pueden venir en tres lugares."""
    resultados = _lista(cuerpo, "results")
    tablas = [t for x in resultados for t in _lista(x, "tables")]
    dichos = [_dicho(x["error"]) for x in [cuerpo, *resultados, *tablas] if x.get("error")]
    return (_lista(tablas[0], "rows") if tablas else []), dichos


def _dicho(error: Any) -> str:
    """El mensaje del motor. El útil («no existe la tabla X») viene escondido adentro de ``pbi.error``."""
    if not isinstance(error, dict):
        return str(error)[:400]
    interno = error.get("pbi.error")
    detalles = [_lista(e, "details") for e in (interno, error) if isinstance(e, dict)]
    textos = [d["detail"].get("value") for grupo in detalles for d in grupo if isinstance(d.get("detail"), dict)]
    utiles = [str(t) for t in textos if t]
    return (" ".join(utiles) or str(error.get("message") or error.get("code") or "sin detalle"))[:400]


def _explicar(r: httpx.Response, cuerpo: Any) -> str:
    error = cuerpo.get("error") if isinstance(cuerpo, dict) else None
    codigo = str(error.get("code") or "") if isinstance(error, dict) else ""
    estado = r.status_code
    if "expired" in codigo.lower():                 # Power BI lo manda como 403, no como 401
        return "El token venció (duran cerca de una hora): pedí uno nuevo y volvé a intentar."
    if estado == 401:
        return ("Power BI rechazó el token (401): venció —duran cerca de una hora—, no es un token de Power BI, o la "
                "cuenta no tiene permiso sobre el modelo. Pedí uno nuevo y volvé a intentar.")
    if estado in (403, 404):
        que = "no dejó leer el modelo" if estado == 403 else "no encontró el modelo"
        return f"Power BI {que} ({estado}). Revisá los identificadores; además, {_AJUSTE}."
    if estado == 429:
        espera = r.headers.get("Retry-After", "")
        return ("Power BI frenó los pedidos (429): admite 120 consultas por minuto por usuario. "
                + (f"Esperá {espera} segundos" if espera.isdigit() else "Esperá un minuto") + " y volvé a intentar.")
    if estado == 400:
        return f"Power BI no pudo correr la consulta: {_dicho(error) if error else 'sin detalle'}"
    return f"Power BI contestó con un error ({estado}): probá de nuevo en unos minutos."


def limpiar_columnas(nombres: Iterable[Any]) -> list[str]:
    """``Tabla[Col]`` → ``Col`` y ``[Alias]`` → ``Alias``; si dos quedan iguales, se les agrega la tabla."""
    pares = []
    for n in nombres:
        m = re.fullmatch(r"([^\[]*)\[(.*)\]", str(n), re.S)
        pares.append((m[1].strip("'"), m[2].replace("]]", "]")) if m else ("", str(n)))
    return _unicos(pares)


def _con_fechas(df: pd.DataFrame) -> pd.DataFrame:
    """JSON no tiene fechas: una columna cuyos valores son todos ``2024-01-01T00:00:00`` vuelve a serlo."""
    fechas = {}
    for c in df.columns:
        valores = df[c].dropna()
        if len(valores) and all(isinstance(v, str) and _FECHA_ISO.fullmatch(v) for v in valores):
            try:
                fechas[c] = pd.to_datetime(df[c], format="ISO8601")
            except (ValueError, OverflowError):     # p. ej. 9999-12-31 como «sin fin»: queda como texto
                continue
    return df.assign(**fechas)
