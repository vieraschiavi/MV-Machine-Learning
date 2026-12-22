"""Lee un SQL carácter por carácter, para saber qué es código y qué es texto.

La barrera de sólo lectura del conector sacaba los comentarios con una regex y
después los literales. Ese orden se da vuelta: en «SELECT '--' DROP TABLE t» el
«--» está adentro de un texto, pero la regex borraba el DROP antes de mirarlo, y
SQL Server —que no necesita «;» para encadenar sentencias— lo ejecutaba. Hay que
leer de izquierda a derecha y con las reglas de cada motor, que citan distinto.

Variantes: "ansi" (SQLite, DuckDB), "tsql", "postgres", "mysql" y
"mysql_sin_barra" (MySQL con NO_BACKSLASH_ESCAPES).
"""
from __future__ import annotations

import re

_VARIANTES = {
    "sqlite": ("ansi",),
    "duckdb": ("ansi", "postgres"),          # cita como PostgreSQL y también con $$
    "sqlserver": ("tsql",),
    "fabric": ("tsql",),
    "postgresql": ("postgres",),
    "mysql": ("mysql", "mysql_sin_barra"),
}
_TODAS = ("ansi", "tsql", "postgres", "mysql", "mysql_sin_barra")


def variantes(motor: str | None) -> tuple[str, ...]:
    """Cómo hay que leer el SQL de ese motor. Desconocido (`custom`): de todas las formas."""
    return _VARIANTES.get(motor or "", _TODAS)


_DOLAR = re.compile(r"\$(?:[^\W\d]\w*)?\$")


def _fin_cita(sql, i, cierre, barra):
    """Índice siguiente al cierre de la cita que empieza en i (o el final)."""
    n = len(sql)
    j = i + 1
    while j < n:
        if barra and sql[j] == "\\":
            j += 2
        elif sql[j] == cierre:
            if sql[j + 1:j + 2] != cierre:
                return j + 1
            j += 2                               # comilla duplicada = escapada
        else:
            j += 1
    return n


def _fin_comentario(sql, i, anidado):
    """Índice siguiente al «*/» del comentario que empieza en i (o el final)."""
    n, j, nivel = len(sql), i + 2, 1
    while j < n:
        if sql.startswith("*/", j):
            nivel, j = nivel - 1, j + 2
            if not nivel:
                return j
        elif anidado and sql.startswith("/*", j):
            nivel, j = nivel + 1, j + 2
        else:
            j += 1
    return n


def codigo_sql(sql, variante="ansi"):
    """[(tipo, texto)] con lo que el motor lee como código.

    Tipos: "cod" (código tal cual), "cit" (identificador citado, sin las
    comillas) y "lit" (un texto: su contenido no se devuelve). Los
    comentarios salen como un espacio.
    """
    mysql = variante.startswith("mysql")
    barra = variante == "mysql"
    salida, n, i, ini = [], len(sql), 0, 0

    def cortar(hasta):
        if hasta > ini:
            salida.append(("cod", sql[ini:hasta]))

    while i < n:
        c = sql[i]
        pieza = None
        if c == "'":
            previo = sql[i - 1:i].lower() if i else ""
            suelta = not re.match(r"\w", sql[i - 2:i - 1] if i > 1 else " ")
            escapa = barra or (variante == "postgres" and previo == "e" and suelta)
            fin, pieza = _fin_cita(sql, i, "'", escapa), ("lit", "")
        elif c == '"' or (c == "`" and variante not in ("postgres", "tsql")):
            fin = _fin_cita(sql, i, c, barra and c == '"')
            pieza = ("cit", sql[i + 1:fin - 1].replace(c * 2, c))
        elif c == "[" and variante in ("ansi", "tsql"):
            fin = _fin_cita(sql, i, "]", False) if variante == "tsql" else (sql.find("]", i) + 1 or n)
            pieza = ("cit", sql[i + 1:fin - 1])
        elif sql.startswith("/*", i):
            fin, pieza = _fin_comentario(sql, i, variante in ("tsql", "postgres")), ("cod", " ")
        elif (sql.startswith("--", i) and (not mysql or i + 2 >= n or sql[i + 2] <= " ")) or \
                (c == "#" and mysql):
            fin = sql.find("\n", i)
            fin, pieza = (n if fin < 0 else fin), ("cod", " ")
        elif c == "$" and variante == "postgres" and not re.match(r"\w", sql[i - 1:i] or " "):
            m = _DOLAR.match(sql, i)
            if m:
                cierre = sql.find(m.group(), m.end())
                fin, pieza = (n if cierre < 0 else cierre + len(m.group())), ("lit", "")
        if pieza is None:
            i += 1
            continue
        cortar(i)
        salida.append(pieza)
        i = ini = fin
    cortar(n)
    return salida


def para_buscar(piezas, con_citados=True):
    """El código como texto, con los literales vacíos y sin signos en lo citado."""
    partes = []
    for tipo, txt in piezas:
        if tipo == "cod":
            partes.append(txt)
        elif tipo == "lit":
            partes.append("''")
        else:
            partes.append('"' + (re.sub(r"[^\w\s]", " ", txt) if con_citados else "") + '"')
    return "".join(partes)
