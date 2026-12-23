"""La web de venta: que el JavaScript de la página no llame a la nada.

Las páginas de `web/` no tienen build ni empaquetador: son HTML con el guion
adentro, que es lo que las hace desplegables en cualquier lado. El costo de eso
es que **nadie las compila**, así que una función que no existe no se descubre
hasta que un visitante toca el botón.

Y pasó: `setLang()` llamaba a `cambiarVideos(lang)`, que no estaba definida en
ninguna parte. La página tiraba `ReferenceError` en cada cambio de idioma y los
seis videos —narrados y subtitulados en español, inglés y portugués— se
quedaban siempre en el español con el que arrancaban. El visitante elegía
inglés, veía todo el sitio en inglés y escuchaba la voz en castellano.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pandas as pd
import pytest

WEB = Path(__file__).resolve().parents[2] / "web"
PAGINAS = sorted(WEB.glob("*.html"))

# Lo que el navegador ya trae puesto. No es la lista completa de la plataforma
# web: es la de lo que estas páginas usan, que es lo que hay que reconocer para
# no confundir un global legítimo con una función inventada.
DEL_NAVEGADOR = {
    "alert", "confirm", "fetch", "setTimeout", "setInterval", "clearTimeout",
    "requestAnimationFrame", "encodeURIComponent", "decodeURIComponent",
    "parseInt", "parseFloat", "isNaN", "String", "Number", "Boolean", "Object",
    "Array", "Date", "Math", "JSON", "RegExp", "Promise", "Error", "Map", "Set",
    "URL", "URLSearchParams", "IntersectionObserver", "MutationObserver",
    "ResizeObserver", "FormData", "Intl", "atob", "btoa", "crypto", "TextEncoder",
    "TextDecoder", "Uint8Array", "BigInt", "structuredClone", "queueMicrotask",
    "print", "open", "matchMedia", "getComputedStyle", "scrollTo",
    "Blob", "File", "FileReader", "Image", "Audio", "AbortController",
    "Response", "Request", "Headers", "Symbol", "WeakMap", "ArrayBuffer",
}
PALABRAS = {
    "if", "for", "while", "switch", "catch", "function", "return", "typeof",
    "new", "delete", "void", "in", "of", "do", "else", "case", "throw", "await",
    "yield", "instanceof", "async",
}

GUIONES = WEB / "video" / "guiones.js"
IDIOMAS = ("es", "en", "pt")


def _scripts(html: str) -> str:
    """Todo el JavaScript de una página: el embebido y el de sus archivos propios."""
    propios = [(WEB / src).read_text(encoding="utf-8")
               for src in re.findall(r'<script[^>]*\bsrc="([^"]+)"', html, re.I)]
    embebido = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, re.S | re.I)
    return "\n".join(propios + embebido)


def _portada() -> str:
    return (WEB / "index.html").read_text(encoding="utf-8")


def _narracion() -> dict:
    return json.loads(re.search(r"^window\.NARRACION\s*=\s*(\{.*?^\});",
                                GUIONES.read_text(encoding="utf-8"), re.S | re.M).group(1))


def _definidas(js: str) -> set[str]:
    nombres: set[str] = set()
    nombres |= set(re.findall(r"\bfunction\s+([A-Za-z_$][\w$]*)", js))
    nombres |= set(re.findall(r"\b(?:var|let|const)\s+([A-Za-z_$][\w$]*)", js))
    # `algo = function(...)` y `algo = (...) => {}` asignados a un nombre suelto
    nombres |= set(re.findall(r"^\s*([A-Za-z_$][\w$]*)\s*=\s*(?:function|\()", js, re.M))
    return nombres


def _llamadas(js: str) -> set[str]:
    """Nombres invocados como función suelta, sin punto adelante."""
    sin_cadenas = re.sub(r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"|`(?:\\.|[^`\\])*`", "''", js)
    sin_comentarios = re.sub(r"/\*.*?\*/|//[^\n]*", "", sin_cadenas, flags=re.S)
    return {m.group(1) for m in
            re.finditer(r"(?<![.\w$])([A-Za-z_$][\w$]*)\s*\(", sin_comentarios)
            if m.group(1) not in PALABRAS}


@pytest.mark.parametrize("pagina", PAGINAS, ids=lambda p: p.name)
def test_no_llama_funciones_que_no_existen(pagina: Path):
    js = _scripts(pagina.read_text(encoding="utf-8"))
    if not js.strip():
        pytest.skip("la página no trae JavaScript embebido")
    faltan = _llamadas(js) - _definidas(js) - DEL_NAVEGADOR
    assert not faltan, (f"{pagina.name} llama a {sorted(faltan)}, que no está "
                        f"definida en la página ni la trae el navegador")


def _videos_declarados(html: str) -> list[str]:
    return re.findall(r'<video[^>]*data-video="([^"]+)"', html)


def test_cada_video_existe_en_los_tres_idiomas():
    """Si falta un archivo, el visitante que elige ese idioma se queda sin video."""
    declarados = _videos_declarados((WEB / "index.html").read_text(encoding="utf-8"))
    assert declarados, "la página de venta no declara ningún video"
    for base in declarados:
        for lang in ("es", "en", "pt"):
            for ext in ("mp4", "webm", "vtt", "webp"):
                f = WEB / "video" / f"{base}-{lang}.{ext}"
                assert f.exists() and f.stat().st_size > 0, f"falta {f.name}"


def test_el_idioma_cambia_el_archivo_del_video():
    """La página tiene que reapuntar las fuentes, no sólo traducir los textos."""
    html = (WEB / "index.html").read_text(encoding="utf-8")
    js = _scripts(html)
    assert "cambiarVideos" in js
    cuerpo = js[js.index("function cambiarVideos"):]
    cuerpo = cuerpo[:cuerpo.index("\n}")]
    assert "source" in cuerpo and "load()" in cuerpo, \
        "cambiar el idioma tiene que reapuntar las fuentes y recargar el video"
    assert "track" in cuerpo, "y también la pista de subtítulos"


def _cues(vtt: str) -> list[tuple[float, float, str]]:
    def seg(marca: str) -> float:
        h, m, s = marca.split(":")
        return int(h) * 3600 + int(m) * 60 + float(s)

    salida = []
    for bloque in vtt.split("\n\n"):
        lineas = [ln for ln in bloque.strip().splitlines() if ln.strip()]
        if not lineas or "-->" not in lineas[0]:
            continue
        desde, hasta = lineas[0].split("-->")
        salida.append((seg(desde.strip()), seg(hasta.strip().split()[0]),
                       " ".join(lineas[1:])))
    return salida


@pytest.mark.parametrize("lang", ["es", "en", "pt"])
def test_los_subtitulos_no_se_pisan_entre_si(lang: str):
    """Dos carteles a la vez es texto encima de texto sobre la grabación."""
    for vtt in sorted((WEB / "video").glob(f"*-{lang}.vtt")):
        cues = _cues(vtt.read_text(encoding="utf-8"))
        assert cues, f"{vtt.name} no tiene ningún cartel"
        for (d1, h1, _), (d2, _, _) in zip(cues, cues[1:], strict=False):
            assert h1 <= d2 + 1e-6, f"{vtt.name}: un cartel sigue puesto en {d2:.2f}s"
            assert h1 > d1, f"{vtt.name}: cartel de duración cero en {d1:.2f}s"


# Palabras que el visitante del sitio no tiene por qué saber. El número del
# holdout se ve en pantalla; la voz no lo nombra. Quien mira el video decide si
# le sirve el producto, no si entiende la sigla.
JERGA = ("auc", "holdout", "tf-idf", "tfidf", "hiperparám", "hyperparam",
         "leakage", "overfitting", "ensemble", "vectoriz", "walk-forward",
         "cardinalidad", "percentil", "regularización", "shap", "wmape", "backtest")


@pytest.mark.parametrize("video", ["recorrido", "proyeccion"])
@pytest.mark.parametrize("lang", ["es", "en", "pt"])
def test_el_video_se_entiende_sin_saber_de_datos(video: str, lang: str):
    """Los videos de entrada al sitio los mira cualquiera."""
    narracion = _narracion()
    dicho = " ".join(p["text"] for p in narracion[video][lang]).lower()
    encontradas = [t for t in JERGA if t in dicho]
    assert not encontradas, (f"la narración de {video} en {lang} usa "
                             f"{encontradas}: se muestra en pantalla, no se nombra")


@pytest.mark.parametrize("lang", ["es", "en", "pt"])
def test_el_subtitulo_dice_lo_mismo_que_la_voz(lang: str):
    """Salen del mismo guion: si se separan, se lee una cosa y se escucha otra."""
    narracion = _narracion()
    for nombre, por_idioma in narracion.items():
        dicho = " ".join(p["text"] for p in por_idioma[lang])
        vtt = WEB / "video" / f"{nombre}-{lang}.vtt"
        escrito = " ".join(t for _, _, t in _cues(vtt.read_text(encoding="utf-8")))
        assert " ".join(escrito.split()) == " ".join(dicho.split()), \
            f"{vtt.name} no coincide con el guion de la narración"


# ── La página no tiene build: lo que la compilación atraparía, se prueba acá ──

def _claves_de(js: str, idioma: str) -> set[str]:
    """Las claves de `I18N.<idioma>` en textos.js."""
    dicc = js[js.index("var I18N"):js.index("var FRASES")]
    trozo = dicc[dicc.index(f"\n  {idioma}: {{"):]
    trozo = trozo[:trozo.index("\n  }")]
    sin_textos = re.sub(r"\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'", "''", trozo)
    return set(re.findall(r"(\w+): ''", sin_textos))


@pytest.mark.parametrize("lang", ["pt", "en"])
def test_cada_texto_del_sitio_tiene_su_traduccion(lang: str):
    """Una clave que falta deja un párrafo en castellano en medio de la página traducida."""
    en_la_pagina = set(re.findall(r'data-(?:i|alt)="(\w+)"', _portada())) | {"titulo"}
    traducidas = _claves_de((WEB / "textos.js").read_text(encoding="utf-8"), lang)
    assert en_la_pagina - traducidas == set(), "falta traducir"
    assert traducidas - en_la_pagina == set(), "sobran traducciones de textos que ya no están"


def test_las_imagenes_y_los_archivos_que_usa_la_portada_existen():
    html = _portada()
    for ruta in re.findall(r'(?:src|href|poster)="([^"#:]+)"', html):
        if not ruta.startswith("/api"):
            assert (WEB / ruta.split("?")[0].lstrip("/")).is_file(), f"la portada pide {ruta} y no está"
    capturas = re.findall(r'data-captura="(\w+)"', html)
    assert capturas
    for nombre in capturas:
        for lang in IDIOMAS:
            assert (WEB / "capturas" / f"{nombre}-{lang}.webp").is_file(), f"falta {nombre}-{lang}.webp"


def test_la_portada_no_le_pide_nada_a_terceros():
    """Vende que los datos no salen del equipo: no puede avisarle a nadie quién la visita."""
    pedidos = re.findall(r'<(?:script|img|iframe|source|video)[^>]*\bsrc="(https?:)?//', _portada())
    hojas = [h for h in re.findall(r'<link rel="(?:stylesheet|preload)"[^>]*href="([^"]+)"', _portada())
             if "//" in h]
    estilo = (WEB / "sitio.css").read_text(encoding="utf-8")
    assert not pedidos and not hojas
    assert "//" not in "".join(re.findall(r"url\(([^)]+)\)", estilo)) and "@import" not in estilo


def test_los_videos_regrabados_no_quedan_tapados_por_la_cache():
    """`/video/` se sirve con caché de un año: la versión tiene que ser una sola en toda la página."""
    en_js = re.search(r'VERSION_VIDEO = "(\?v=\d+)"', (WEB / "sitio.js").read_text(encoding="utf-8")).group(1)
    en_html = re.findall(r'(?:src|poster)="video/[^"?]+(\?[^"]*)?"', _portada())
    assert en_html and set(en_html) == {en_js}


def test_la_duracion_que_anuncia_cada_video_es_la_suya():
    js = (WEB / "sitio.js").read_text(encoding="utf-8")
    tabla = js[js.index("var DURACION"):js.index("};", js.index("var DURACION"))]
    for video in _videos_declarados(_portada()):
        fila = re.search(rf"{video}:\s*\{{(.*?)\}}", tabla).group(1)
        for lang in IDIOMAS:
            m, s = re.search(rf'{lang}: "(\d+):(\d\d)"', fila).groups()
            ultimo = _cues((WEB / "video" / f"{video}-{lang}.vtt").read_text(encoding="utf-8"))[-1][1]
            assert 0 <= int(m) * 60 + int(s) - ultimo <= 8, f"{video}-{lang} dice {m}:{s} y termina en {ultimo:.0f} s"


def _proyeccion() -> dict:
    js = (WEB / "datos-proyeccion.js").read_text(encoding="utf-8")
    return json.loads(js[js.index("{"):js.rindex("}") + 1])


def test_el_grafico_de_la_portada_muestra_los_datos_del_ejemplo():
    """La historia del gráfico es la suma por mes de examples/ventas_mensuales.csv, no un dibujo."""
    ventas = pd.read_csv(WEB.parent / "examples" / "ventas_mensuales.csv", sep=";", encoding="utf-8-sig")
    por_mes = ventas.groupby(ventas["Fecha"].str[:7])["Ventas"].sum()
    historico = _proyeccion()["historico"]
    assert len(historico) == 60
    for p in historico:
        assert p["real"] == pytest.approx(por_mes[p["mes"]] / 1000, abs=0.06), p["mes"]


def test_los_numeros_de_la_portada_salen_de_la_misma_proyeccion():
    d = _proyeccion()
    futuro, historico, r = d["futuro"], d["historico"], d["resumen"]
    ciegos = [p for p in historico if p["ciego"] is not None]
    assert len(futuro) == 60 and len(ciegos) == 12
    assert all(p["min"] <= p["valor"] <= p["max"] for p in futuro)
    assert r["proximos12"] == pytest.approx(sum(p["valor"] for p in futuro[:12]), rel=1e-3)
    # El error informado junta varias distancias; la línea dibujada es la de 1 a 3 meses antes, que erra menos.
    de_la_linea = 100 * sum(abs(p["real"] - p["ciego"]) for p in ciegos) / sum(p["real"] for p in ciegos)
    assert de_la_linea <= r["error"] < r["errorRepetir"]
    html = _portada()
    for clave, valor in (("k-proximos", f"{r['proximos12'] / 1000:.1f} M"), ("k-error", f"{r['error']:.1f} %"),
                         ("k-repetir", f"{r['errorRepetir']:.1f} %"), ("k-variacion", f"+{r['variacion']:.1f} %")):
        assert f'id="{clave}">{valor.replace(".", ",")}<' in html, f"{clave} no dice {valor}"


def test_la_comparacion_publica_dice_lo_que_dice_la_documentacion():
    """Los números de la M3 en la página son los de docs/PRONOSTICO.md, redondeados."""
    doc = (WEB.parent / "docs" / "PRONOSTICO.md").read_text(encoding="utf-8")
    fila = {n: float(re.search(rf"\| \**{re.escape(n)}[^|]*\| \**(\d,\d+)", doc).group(1).replace(",", "."))
            for n in ("Repetir el año anterior", "Theta", "Este motor", "ForecastPro")}
    html = _portada()
    assert [float(v) for v in re.findall(r'data-num="([\d.]+)"', html)] == [round(v, 2) for v in fila.values()]
    mejora = round(100 * (1 - fila["Este motor"] / fila["Repetir el año anterior"]))
    assert f"un {mejora} % menos que repetir el año anterior" in html
