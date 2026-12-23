"""De lo calculado al resultado del contrato: números redondeados y frases que dicen lo que se midió."""
from __future__ import annotations

import datetime as dt
import math
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import numpy as np
import pandas as pd

from . import arboles as A
from . import explicar as E
from . import metodos as T
from . import validacion as V
from .contrato import HORIZONTE_MAX, HORIZONTE_MIN, MESES_HISTORIA, VERSION
from .datos import decimales
from .metodos import INGENUO, M
from .motor import Calculo, Segmento, opciones_de_horizonte
from .validacion import redondo

#: Desde qué mejora contra repetir el año anterior se dice que el modelo aporta (regla de la casa).
SKILL_APORTA = 20.0
SKILL_MINIMO = 5.0
#: Una brecha entre selección y tramo ciego mayor a esto (en %) dice que la elección no generaliza.
BRECHA_GRANDE = 60.0
ERROR_BUENO, ERROR_ACEPTABLE = 10.0, 20.0
MAX_ENSAYOS = 160
_CORTO = {n: n.split(" (")[0] for n in [*T.POR_NOMBRE, A.ARBOLES]}


def _a_un_decimal(v: float) -> Decimal:
    """Redondea como el navegador: 3,55 es 3,6. Con el redondeo binario, la frase diría 3,5 y la tarjeta 3,6."""
    return Decimal(str(float(v))).quantize(Decimal("0.1"), ROUND_HALF_UP)


def _p(v: float | None, d: int = 1) -> str:
    if v is None:
        return "—"
    return (f"{_a_un_decimal(v)}" if d == 1 else f"{v:.{d}f}").replace(".", ",") + " %"


def _var(ahora: float | None, antes: float | None) -> float | None:
    if ahora is None or antes is None or not antes > 0:
        return None
    return redondo(100 * (ahora / antes - 1), 1)


def _juntar(c: Calculo, v: np.ndarray) -> float | None:
    """Un año de una venta se suma; un año de un precio se promedia."""
    v = v[np.isfinite(v)]
    return None if not len(v) else redondo(np.sum(v) if c.panel.aditiva else np.mean(v), c.panel.decimales)


# ─────────────────────────────────────────────────── historia y futuro ───────
def _bandas_pasadas(c: Calculo) -> dict[int, V.Banda]:
    """La banda de cada corte, con los errores que ya se conocían en ese momento."""
    return {o: V.Banda(V.errores_relativos(c.recorrido, c.panel.total, c.panel.mide(), o)) for o in c.recorrido.lineas}


def _desde(c: Calculo, i: int, minimo: int) -> tuple[int, float] | None:
    """`(corte, valor)` del último corte que proyectó el mes `i` con al menos `minimo` meses de anticipación."""
    for o in sorted(c.recorrido.lineas, reverse=True):
        adelante = i - o + 1
        if adelante >= minimo:
            linea = c.recorrido.lineas[o][""]
            return (o, float(linea[adelante - 1])) if adelante <= len(linea) and adelante < minimo + V.PASO else None
    return None


def historico(c: Calculo, bandas: dict[int, V.Banda]) -> list[dict[str, Any]]:
    p, filas, d = c.panel, [], c.panel.decimales
    for i in range(max(0, p.n - MESES_HISTORIA), p.n):
        real = redondo(p.real[i], d)
        cerca, lejos = _desde(c, i, 1), _desde(c, i, 10)
        fila = {"periodo": E.periodo(p.meses[i]), "real": real, "proyectado": None, "proyectado_12": None,
                "inferior": None, "superior": None, "desvio": None, "desvio_pct": None, "meses_antes": None,
                "tramo": "inicio", "corregido": i in p.corregidos or real is None}
        if lejos:
            fila["proyectado_12"] = redondo(lejos[1], d)
        if cerca:
            o, v = cerca
            adelante = i - o + 1
            ancho = bandas[o].ancho(np.array([adelante]))[0]
            base = V.base_relativa(np.array([v]), float(np.mean(np.abs(p.total.hasta(o)[-M:]))))[0]
            fila |= {"proyectado": redondo(v, d), "meses_antes": adelante,
                     "tramo": "holdout" if i >= p.n - c.recorrido.ciegos else "seleccion"}
            if math.isfinite(ancho):
                piso = 0.0 if np.min(p.total.hasta(o)) >= 0 else -math.inf
                fila |= {"inferior": redondo(max(piso, v - ancho * base), d), "superior": redondo(v + ancho * base, d)}
            if real is not None:
                fila |= {"desvio": redondo(v - real, d), "desvio_pct": redondo(100 * (v - real) / abs(real), 1) if real else None}
        filas.append(fila)
    return filas


def _ancho_de_reserva(y: np.ndarray, h: np.ndarray) -> np.ndarray:
    """Sin errores medidos: cuánto se aparta un año del anterior, que crece con los años."""
    escala = float(np.mean(np.abs(y)))
    if escala == 0:
        return np.zeros(len(h))
    d = np.abs(y[M:] - y[:-M]) / V.base_relativa(y[M:], escala) if len(y) > M else np.array([0.3])
    return float(np.quantile(d, V.NIVEL_BANDA)) * np.sqrt(np.ceil(h / M))


def futuro(c: Calculo) -> list[dict[str, Any]]:
    p, y, v, d = c.panel, c.panel.y, c.futuro, c.panel.decimales
    h = np.arange(1, c.h + 1)
    ancho = c.banda.ancho(h) if c.banda.medido else _ancho_de_reserva(y, h)
    margen = ancho * V.base_relativa(v, float(np.mean(np.abs(y[-M:]))))
    piso = 0.0 if np.min(y) >= 0 else -np.inf
    todo = np.r_[y, v]
    filas = []
    for i in range(c.h):
        antes = redondo(todo[p.n + i - M], d)
        valor = redondo(v[i], d)
        filas.append({"periodo": E.periodo(p.meses[-1] + pd.DateOffset(months=i + 1)), "valor": valor,
                      "inferior": min(valor, redondo(max(piso, v[i] - margen[i]), d)),
                      "superior": max(valor, redondo(v[i] + margen[i], d)), "anio_anterior": antes,
                      "variacion_pct": _var(valor, antes), "respaldo": "medido" if i < c.banda.medido else "extrapolado"})
    return filas


def anual(c: Calculo, fut: list[dict[str, Any]]) -> list[dict[str, Any]]:
    p = c.panel
    desde = p.meses[max(0, p.n - MESES_HISTORIA)].year
    filas: list[dict[str, Any]] = []
    anterior: dict[str, Any] | None = None
    for a in range(p.meses[0].year, int(fut[-1]["periodo"][:4]) + 1):
        real = p.real[p.meses.year == a]
        meses = [f for f in fut if f["periodo"].startswith(str(a))]
        reales = int(np.isfinite(real).sum())
        partes = {k: np.r_[real, [f[k] for f in meses]] for k in ("valor", "inferior", "superior")}
        fila = {"anio": a, "real": _juntar(c, real), "proyectado": _juntar(c, np.array([f["valor"] for f in meses], dtype=float)),
                "total": _juntar(c, partes["valor"]) or 0.0, "meses_reales": reales, "meses_proyectados": len(meses),
                "completo": reales + len(meses) == M, "variacion_pct": None,
                "inferior": _juntar(c, partes["inferior"]) if meses else None,
                "superior": _juntar(c, partes["superior"]) if meses else None}
        # Un año a medias contra uno entero da una caída que no existe.
        if anterior and anterior["completo"] and fila["completo"]:
            fila["variacion_pct"] = _var(fila["total"], anterior["total"])
        anterior = fila
        if a >= desde and reales + len(meses):
            filas.append(fila)
    return filas


# ─────────────────────────────────────────────────────────── validación ──────
def _cobertura(c: Calculo, bandas: dict[int, V.Banda]) -> float | None:
    """De los meses ciegos, cuántos cayeron en la banda armada con los errores que se conocían antes."""
    p, r, y = c.panel, c.recorrido, c.panel.total
    if not r.ciegos:
        return None
    banda, adentro, total = bandas[p.n - r.ciegos], 0, 0
    if not banda.medido:
        return None
    for t in V.tramos_ciegos(r, y, p.mide(), ""):
        h = np.arange(1, len(t.real) + 1)
        margen = banda.ancho(h) * V.base_relativa(t.pred, float(np.mean(np.abs(y.hasta(t.corte)[-M:]))))
        ok = np.isfinite(t.real)
        adentro += int(np.sum(np.abs(t.real - t.pred)[ok] <= margen[ok]))
        total += int(ok.sum())
    return redondo(100 * adentro / total, 1) if total else None


def _direccion(c: Calculo) -> float | None:
    """Parado un año atrás: en cuántos meses acertó si iba a subir o bajar contra el año anterior."""
    p, r = c.panel, c.recorrido
    o = p.n - r.ciegos
    if not r.ciegos or o not in r.lineas or o < M:
        return None
    antes = p.y[o - M: o - M + r.ciegos]
    real, pred = p.real[o:], r.lineas[o][""][: r.ciegos]
    ok = np.isfinite(real) & (real != antes)
    return redondo(100 * np.mean(np.sign(real - antes)[ok] == np.sign(pred - antes)[ok]), 1) if ok.any() else None


def _ingenuo(c: Calculo, o: int, h: int) -> np.ndarray:
    return T.proyectar(INGENUO, c.panel.total.hasta(o), h, c.panel.meses, {})


def validacion(c: Calculo) -> dict[str, Any]:
    p, r, mide = c.panel, c.recorrido, c.panel.mide()
    ciega = c.ciega if c.ciega and c.ciega.tramos else None
    base = ciega or c.final
    sel, sel_i = V.metricas(base.tramos), V.metricas(base.tramos_ingenuo)
    hay = bool(r.ciegos and ciega)
    hold = V.metricas(V.tramos_ciegos(r, p.total, mide, "")) if hay else None
    hold_i = V.metricas(V.tramos_ciegos(r, p.total, mide, INGENUO)) if hay else None
    a, b = (hold, hold_i) if hay else (sel, sel_i)
    skill = redondo(100 * (1 - a["wmape"] / b["wmape"]), 1) if a["wmape"] is not None and b["wmape"] else None
    brecha = redondo(100 * (hold["wmape"] / sel["wmape"] - 1), 1) if hay and hold["wmape"] is not None and sel["wmape"] else None
    cortes, por_h = [], {}
    for o, linea in sorted(r.lineas.items()):
        k = min(len(linea[""]), p.n - o)
        real, pred, ing = np.where(mide[o: o + k], p.real[o: o + k], np.nan), linea[""][:k], _ingenuo(c, o, k)
        uno = lambda q, real=real, k=k: redondo(V.wmape([V.Tramo(0, real[:M], q[:M], np.ones(min(k, M)), 1)]), 2)  # noqa: E731
        cortes.append({"corte": E.periodo(p.meses[o - 1]), "tramo": "holdout" if o >= p.n - r.ciegos else "seleccion",
                       "wmape": uno(pred), "wmape_ingenuo": uno(ing)})
        for i in np.flatnonzero(np.isfinite(real)):
            por_h.setdefault(int(i) + 1, []).append((abs(pred[i] - real[i]), abs(ing[i] - real[i]), abs(real[i])))
    horizontes = []
    for h in sorted(por_h):
        e, ei, t = (float(sum(col)) for col in zip(*por_h[h], strict=True))
        horizontes.append({"meses_adelante": h, "wmape": redondo(100 * e / t, 2) if t else None,
                           "wmape_ingenuo": redondo(100 * ei / t, 2) if t else None, "n": len(por_h[h])})
    primero = min((t.corte for t in base.tramos), default=p.n)
    tramos = [{"tramo": "entrenamiento", "desde": E.periodo(p.meses[0]), "hasta": E.periodo(p.meses[max(0, primero - 1)])}]
    fin_sel = p.n - r.ciegos if hay else p.n
    if primero < fin_sel:
        tramos.append({"tramo": "seleccion", "desde": E.periodo(p.meses[primero]), "hasta": E.periodo(p.meses[fin_sel - 1])})
    if hay:
        tramos.append({"tramo": "holdout", "desde": E.periodo(p.meses[fin_sel]), "hasta": E.periodo(p.meses[-1])})
    return {"seleccion": sel, "holdout": hold, "ingenuo_seleccion": sel_i, "ingenuo_holdout": hold_i, "brecha_pct": brecha,
            "skill_pct": skill, "direccion_pct": _direccion(c), "tramos": tramos, "cortes": cortes, "por_horizonte": horizontes}


# ─────────────────────────────────────────────────────────── el modelo ───────
def ranking(c: Calculo, val: dict[str, Any]) -> list[dict[str, Any]]:
    """Todos los métodos con los dos errores: con el que se eligió hoy, y el de los meses ciegos sin haberlos visto."""
    d = c.final
    filas = []
    for n in [m.nombre for m in T.CATALOGO] + [A.ARBOLES]:
        m = d.por_familia.get(n)
        if not m:
            filas.append(_fila(n, _familia(n), {}, None, None, 0, "no_evaluado",
                               d.motivos.get(n) or d.motivos.get("todos") or "No se pudo correr"))
            continue
        ciego = V.metricas(V.tramos_ciegos(c.recorrido, c.panel.total, c.panel.mide(), n))
        solo, dentro = list(d.pesos) == [n], n in d.pesos
        motivo = ("Fue el que menos erró" if solo and n != INGENUO else "Ningún modelo le ganó" if solo
                  else f"Pesa {_p(100 * d.pesos[n], 0)} en el ensamble" if dentro
                  else "Es la vara: hay que ganarle" if n == INGENUO else "Erró más que los elegidos")
        filas.append(_fila(n, _familia(n), d.configs.get(n, {}), m, ciego, m["probadas"],
                           "elegido" if solo else "componente" if dentro else "descartado", motivo))
    if len(d.pesos) > 1:
        filas.append(_fila(d.nombre, "ensamble", {}, V.metricas(d.tramos), val["holdout"], 0, "elegido",
                           d.politica if d.medida else "Con poca historia no se elige: se promedia"))
    orden = {"elegido": 0, "componente": 1, "descartado": 2, "no_evaluado": 3}
    return sorted(filas, key=lambda f: (orden[f["estado"]], f["seleccion_wmape"] if f["seleccion_wmape"] is not None else 1e9))


def _familia(n: str) -> str:
    return "arboles" if n == A.ARBOLES else T.POR_NOMBRE[n].familia


def _fila(n, familia, config, sel, ciego, probadas, estado, motivo) -> dict[str, Any]:
    sel, ciego = sel or {}, ciego or {}
    return {"modelo": n, "familia": familia, "hiperparametros": _legible(config), "seleccion_wmape": sel.get("wmape"),
            "seleccion_mase": sel.get("mase"), "holdout_wmape": ciego.get("wmape"), "holdout_mase": ciego.get("mase"),
            "sesgo": ciego.get("sesgo") if ciego.get("sesgo") is not None else sel.get("sesgo"),
            "configuraciones": probadas, "estado": estado, "motivo": motivo}


_PARAMETROS = {
    "ventana": "ventana (meses)", "conserva": "ritmo que conserva", "anios": "años de estacionalidad", "vida_media": "vida media (meses)",
    "alpha": "regularización", "amortigua": "amortiguación", "pendiente": "peso de la tendencia", "arboles": "árboles",
    "minimo_por_hoja": "mínimo por hoja", "variables_por_arbol": "variables por árbol", "regularizacion": "regularización",
}


def _parametro(k: str) -> str:
    return _PARAMETROS.get(k, k.replace("_", " "))


def _legible(config: dict[str, Any]) -> dict[str, Any]:
    return {_parametro(k): v for k, v in config.items()}


def _modelo(c: Calculo, val: dict[str, Any]) -> dict[str, Any]:
    d, ciega = c.final, c.ciega
    comun = sum(min(d.pesos.get(n, 0), ciega.pesos.get(n, 0)) for n in d.pesos) if ciega else 0.0
    return {"elegido": d.nombre, "porque": _porque(c, val, comun), "politica": d.politica, "estable": bool(comun >= 0.5),
            "componentes": [{"modelo": n, "peso_pct": redondo(100 * w, 1), "hiperparametros": _legible(d.configs.get(n, {}))}
                            for n, w in d.pesos.items()]}


def _porque(c: Calculo, val: dict[str, Any], comun: float) -> str:
    d, hold, sel = c.final, val["holdout"], val["seleccion"]
    if not d.medida:
        return (f"{d.motivos.get('todos', 'No se pudo medir')}. Se promedian métodos simples sin elegir ninguno: tomalo "
                "como una referencia, no como un número medido.")
    partes = []
    if hold and hold["wmape"] is not None:
        partes.append(f"En los últimos {c.recorrido.ciegos} meses, que no se usaron para elegir nada, el procedimiento erró "
                      f"{_p(hold['wmape'])}; repetir el año anterior erró {_p(val['ingenuo_holdout']['wmape'])}.")
    elif sel["wmape"] is not None:
        partes.append(f"En las pruebas hacia atrás erró {_p(sel['wmape'])} contra {_p(val['ingenuo_seleccion']['wmape'])} de "
                      "repetir el año anterior. No alcanza la historia para reservar meses ciegos.")
    n = sum(f["probadas"] for f in d.por_familia.values())
    probado = f"Se probaron {n} configuraciones de {len(d.por_familia)} métodos"
    mejor = f"«{_CORTO[d.mejor_solo]}»"
    if d.politica == V.PROMEDIO:
        partes.append(f"{probado}. El que menos erró solo fue {mejor} ({_p(d.error_solo)}), y promediar los que quedaron cerca "
                      f"dio {_p(d.error_junto)}. Se usa el promedio: con pocos cortes para medir, el ganador de hoy suele no ser "
                      "el de mañana, y combinar se equivoca menos.")
    elif d.mejor_solo == INGENUO:
        partes.append(f"{probado} y ninguno se acercó a repetir el año anterior, así que se proyecta con eso: un modelo más "
                      "complejo no agregaría nada.")
    elif math.isfinite(d.error_junto) and d.error_junto > 0:
        partes.append(f"{probado} y {mejor} erró {_p(d.error_solo)} contra {_p(d.error_junto)} de promediar los mejores: una "
                      "diferencia así de grande ya no es suerte.")
    else:
        partes.append(f"{probado} y {mejor} fue el que menos erró.")
    if c.ciega and c.ciega.medida and comun < 0.5:
        partes.append(f"Ojo: hace {c.recorrido.ciegos or V.PASO} meses se habría elegido «{c.ciega.nombre}». El modelo que gana "
                      "cambia con los datos nuevos, así que mirá la banda tanto como la línea.")
    return " ".join(partes)


def _busqueda(c: Calculo, semilla: int) -> dict[str, Any]:
    d = c.final
    espacio = [{"modelo": m.nombre, "parametro": _parametro(k), "valores": ", ".join(map(_texto, v))}
               for m in T.CATALOGO if m.nombre in d.por_familia for k, v in m.grilla.items()]
    if A.ARBOLES in d.por_familia:
        espacio += [{"modelo": A.ARBOLES, "parametro": _parametro(k), "valores": ", ".join(map(_texto, v))}
                    for k, v in A.ESPACIO.items()]
    ensayos = [e | {"hiperparametros": _legible(e["hiperparametros"])} for e in d.ensayos if e["wmape"] is not None]
    return {"probadas": sum(f["probadas"] for f in d.por_familia.values()), "semilla": semilla, "espacio": espacio,
            "ensayos": ensayos[:MAX_ENSAYOS]}


def _texto(v: Any) -> str:
    return str(v).replace(".", ",") if isinstance(v, float) else str(v)


# ───────────────────────────────────────────────────── calidad y lectura ─────
def clase(wmape: float | None, skill: float | None, brecha: float | None, medido: bool) -> str:
    """ALTA: le gana claro a lo trivial y erra poco. NO_PROYECTABLE: ni le gana ni erra poco."""
    if wmape is None or skill is None:
        return "NO_PROYECTABLE" if wmape is None or wmape > ERROR_ACEPTABLE else "BAJA"
    if not medido:
        return "BAJA"
    if skill <= 0:
        # Repetir el año anterior ya alcanza. Si además erra poco, la serie se proyecta sola.
        return "MEDIA" if wmape <= ERROR_BUENO / 2 else "BAJA" if wmape <= ERROR_ACEPTABLE else "NO_PROYECTABLE"
    if skill >= SKILL_APORTA and wmape <= ERROR_BUENO and (brecha is None or brecha <= BRECHA_GRANDE or wmape <= ERROR_BUENO / 2):
        return "ALTA"
    if wmape <= ERROR_ACEPTABLE and (skill >= SKILL_MINIMO or wmape <= ERROR_BUENO):
        return "MEDIA"
    return "BAJA" if wmape <= 2 * ERROR_ACEPTABLE else "NO_PROYECTABLE"


_LECTURA = {
    "ALTA": ("ok", "Sirve para presupuestar."),
    "MEDIA": ("revisar", "Sirve como referencia: usá la banda además de la línea."),
    "BAJA": ("revisar", "Tomala como orden de magnitud, no como número de presupuesto."),
    "NO_PROYECTABLE": ("alerta", "Con estos datos no hay una proyección confiable: la línea es sólo la continuación de lo último."),
}


def _calidad(c: Calculo, val: dict[str, Any], partes: dict[str, Any] | None) -> dict[str, Any]:
    a = val["holdout"] or val["seleccion"]
    k = clase(a["wmape"], val["skill_pct"], val["brecha_pct"], val["holdout"] is not None)
    nivel, texto = _LECTURA[k]
    if a["wmape"] is not None and val["skill_pct"] is not None:
        donde = f"los últimos {c.recorrido.ciegos} meses" if val["holdout"] else "las pruebas hacia atrás"
        que = (f"erró {_p(a['wmape'])} en {donde}, {_p(abs(val['skill_pct']), 0)} "
               f"{'menos' if val['skill_pct'] > 0 else 'más'} que repetir el año anterior")
        texto += f" El programa {que}."
    if not val["holdout"]:
        texto += " Falta historia para medirlo en meses que no se hayan usado para elegir."
    return {"clase": k, "nivel": nivel, "texto": texto, "piso_ruido_pct": E.piso_de_ruido(partes, c.panel.y),
            "quiebre": E.quiebre(c.panel)}


def _segmento(c: Calculo, s: Segmento, total_futuro: float | None) -> dict[str, Any]:
    p, n = c.panel, c.panel.n
    mide = p.mide() & np.isfinite(s.historia.crudo)
    hold = V.metricas(V.tramos_ciegos(s.recorrido, s.historia, mide, ""))
    ing = V.metricas(V.tramos_ciegos(s.recorrido, s.historia, mide, INGENUO))
    if hold["wmape"] is None:
        hold, ing = V.metricas(s.decision.tramos), V.metricas(s.decision.tramos_ingenuo)
    skill = redondo(100 * (1 - hold["wmape"] / ing["wmape"]), 1) if hold["wmape"] is not None and ing["wmape"] else None
    desde, d = max(0, n - MESES_HISTORIA), max(p.decimales, decimales(s.historia.crudo))
    pasado = [None] * (n - desde)
    for o, linea in sorted(s.recorrido.lineas.items()):
        for i, v in enumerate(linea[""]):
            if o + i < n:
                pasado[o + i - desde] = redondo(v, d)
    ult, prox = _juntar(c, s.historia.crudo[-M:]), _juntar(c, s.futuro[:M])
    return {"segmento": s.nombre, "ultimos_12": ult, "proximos_12": prox, "variacion_pct": _var(prox, ult),
            "participacion_pct": redondo(100 * prox / total_futuro, 1) if prox is not None and total_futuro and p.aditiva else None,
            "wmape": hold["wmape"], "skill_pct": skill, "clase": clase(hold["wmape"], skill, None, bool(s.recorrido.ciegos)),
            "modelo": s.decision.nombre,
            "periodos": [E.periodo(m) for m in p.meses[desde:]] + [E.periodo(p.meses[-1] + pd.DateOffset(months=i + 1)) for i in range(c.h)],
            "real": [redondo(v, d) for v in s.historia.crudo[desde:]] + [None] * c.h,
            "proyectado": pasado + [redondo(v, d) for v in s.futuro]}


def _kpis(c: Calculo, fut: list[dict[str, Any]], anios: list[dict[str, Any]], val: dict[str, Any], cobertura: float | None) -> dict[str, Any]:
    p = c.panel
    ult, prev = _juntar(c, p.real[-M:]), _juntar(c, p.real[-2 * M: -M]) if p.n >= 2 * M else None
    prox = _juntar(c, c.futuro[:M])
    este = p.meses[-1].year
    por_anio = {a["anio"]: a for a in anios}
    cierre, sig = por_anio.get(este), por_anio.get(este + 1)
    sig = sig if sig and sig["completo"] else None
    a = val["holdout"]
    return {"ultimos_12": ult, "ultimos_12_var_pct": _var(ult, prev), "proximos_12": prox, "proximos_12_var_pct": _var(prox, ult),
            "cierre_anio": cierre["total"] if cierre and cierre["completo"] else None, "cierre_anio_etiqueta": str(este),
            "cierre_anio_var_pct": cierre["variacion_pct"] if cierre else None,
            "proximo_anio": sig["total"] if sig else None, "proximo_anio_etiqueta": str(este + 1),
            "proximo_anio_var_pct": sig["variacion_pct"] if sig else None,
            "precision_pct": max(0.0, float(100 - _a_un_decimal(a["wmape"]))) if a and a["wmape"] is not None else None,
            "mejora_vs_ingenuo_pct": val["skill_pct"] if a else None, "sesgo_pct": a["sesgo"] if a else None,
            "cobertura_banda_pct": cobertura, "banda_nivel_pct": 100 * V.NIVEL_BANDA}


def _avisos(c: Calculo, val: dict[str, Any], fut: list[dict[str, Any]], calidad: dict[str, Any], interanual: bool,
            cobertura: float | None) -> list[dict[str, str]]:
    out = [{"nivel": n, "texto": t} for n, t in c.panel.avisos]
    lejos = [f["periodo"] for f in fut if f["respaldo"] == "extrapolado"]
    if lejos:
        medido = f"El error se pudo medir hasta {c.banda.medido} meses de distancia" if c.banda.medido else "No hay historia para medir el error"
        out.append({"nivel": "revisar", "texto": f"{medido}. Desde {lejos[0][:7]} la proyección es extrapolación: la banda se "
                                                 "ensancha por cuenta, no por medición."})
    if val["brecha_pct"] is not None and val["brecha_pct"] > BRECHA_GRANDE:
        out.append({"nivel": "revisar", "texto": f"El error en los meses ciegos fue {_p(val['brecha_pct'], 0)} mayor que en la "
                                                 "selección: algo cambió en el último año o la serie es difícil. Creele al de los meses ciegos."})
    if cobertura is not None and cobertura < 100 * V.NIVEL_BANDA - 20:
        out.append({"nivel": "revisar", "texto": f"En los meses ciegos, la banda del {100 * V.NIVEL_BANDA:.0f} % contuvo el "
                                                 f"{_p(cobertura, 0)} de los valores reales: quedó corta. Tomala como un mínimo de incertidumbre."})
    if calidad["quiebre"]:
        out.append({"nivel": "revisar", "texto": calidad["quiebre"]})
    if not c.panel.aditiva:
        out.append({"nivel": "info", "texto": "Los totales por año y de 12 meses son promedios: lo que se proyecta no se suma."})
    if len(c.segmentos) > 1 and c.panel.aditiva:
        out.append({"nivel": "info", "texto": "Cada segmento eligió su propio modelo y después se ajustó para que la suma dé el total, que "
                                              "es lo que se midió con más precisión."})
    out.append({"nivel": "info", "texto": "Las correlaciones comparan la variación contra el mismo mes del año anterior: en niveles, dos series "
                                          "que crecen parecen relacionadas aunque no lo estén." if interanual else
                "Con menos de tres años, las correlaciones se miden sobre los valores: si las dos series crecen, parecen relacionadas "
                "aunque no lo estén."})
    return out


# ──────────────────────────────────────────────────────────── todo junto ─────
def armar(c: Calculo, meta: dict[str, Any]) -> dict[str, Any]:
    p = c.panel
    bandas = _bandas_pasadas(c)
    hist, fut = historico(c, bandas), futuro(c)
    anios, val, cobertura = anual(c, fut), validacion(c), _cobertura(c, bandas)
    partes = E.descomponer(p, min(p.n, MESES_HISTORIA))
    corr, interanual = E.correlaciones(p, meta["columna_valor"])
    calidad = _calidad(c, val, partes)
    d = c.final
    explicacion = (E.shap(c.bosque, p, d.configs[A.ARBOLES], d.niveles.get(A.ARBOLES, 1.0), 100 * d.pesos.get(A.ARBOLES, 0.0), c.h)
                   if A.ARBOLES in d.por_familia else None)
    ultimo = p.meses[-1]
    total = _juntar(c, c.futuro[:M])
    return {
        "version": VERSION,
        "meta": meta | {"segundos": redondo(c.segundos, 1), "generado": dt.datetime.now().isoformat(timespec="seconds")},
        "serie": {"desde": E.periodo(p.meses[0]), "hasta": E.periodo(ultimo), "meses_disponibles": p.n, "meses_mostrados": len(hist)},
        "historico": hist, "futuro": fut,
        "horizonte": {"meses": c.h, "hasta": fut[-1]["periodo"], "minimo": HORIZONTE_MIN, "maximo": HORIZONTE_MAX,
                      "medido_hasta": min(c.banda.medido, c.h), "opciones": opciones_de_horizonte(ultimo)},
        "anual": anios, "kpis": _kpis(c, fut, anios, val, cobertura), "modelo": _modelo(c, val), "validacion": val,
        "ranking": ranking(c, val), "busqueda": _busqueda(c, meta["semilla"]), "explicacion": explicacion, "correlaciones": corr,
        "descomposicion": partes, "segmentos": [_segmento(c, s, total) for s in c.segmentos], "calidad": calidad,
        "avisos": _avisos(c, val, fut, calidad, interanual, cobertura),
        "variables_excluidas": [{"variable": v, "motivo": m} for v, m in p.excluidas],
    }
