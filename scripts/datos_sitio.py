"""Escribe la proyección que se ve en la portada del sitio.

La portada mostraba un tablero dibujado, con números inventados a mano. Ahora
muestra lo que el motor responde de verdad sobre `examples/ventas_mensuales.csv`
(ventas sintéticas): si el motor cambia, se vuelve a correr esto y la página
cambia con él. Una prueba compara el archivo contra los datos del ejemplo.

Uso:
    python scripts/datos_sitio.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pandas as pd

RAIZ = Path(__file__).resolve().parents[1]
EJEMPLO = RAIZ / "examples" / "ventas_mensuales.csv"
DESTINO = RAIZ / "web" / "datos-proyeccion.js"
HORIZONTE = 60
CABECERA = """\
// Lo escribe scripts/datos_sitio.py: no se edita a mano.
// Es la salida del motor sobre examples/ventas_mensuales.csv (ventas sintéticas).
"""


def calcular() -> dict[str, Any]:
    sys.path.insert(0, str(RAIZ / "backend"))
    from app.core.pronostico import motor

    df = pd.read_csv(EJEMPLO, sep=";", encoding="utf-8-sig")
    return motor.pronosticar(df, "Fecha", "Ventas", agregacion="sum", horizonte=HORIZONTE,
                             dimension="Pais", explicativas=("PrecioPromedio", "Publicidad"),
                             profundidad="normal")


def para_la_web(r: dict[str, Any]) -> dict[str, Any]:
    """Sólo lo que la portada dibuja, en miles para que el archivo sea liviano."""
    miles = lambda v: None if v is None else round(v / 1000, 1)  # noqa: E731
    k, v = r["kpis"], r["validacion"]
    return {
        "historico": [{"mes": p["periodo"][:7], "real": miles(p["real"]),
                       "ciego": miles(p["proyectado"]) if p["tramo"] == "holdout" else None}
                      for p in r["historico"]],
        "futuro": [{"mes": p["periodo"][:7], "valor": miles(p["valor"]), "min": miles(p["inferior"]),
                    "max": miles(p["superior"]), "medido": p["respaldo"] == "medido"}
                   for p in r["futuro"]],
        "resumen": {"proximos12": miles(k["proximos_12"]), "variacion": k["proximos_12_var_pct"],
                    "error": v["holdout"]["wmape"], "errorRepetir": v["ingenuo_holdout"]["wmape"],
                    "banda": k["banda_nivel_pct"], "clase": r["calidad"]["clase"]},
    }


def main() -> None:
    datos = para_la_web(calcular())
    DESTINO.write_text(CABECERA + "window.PROYECCION = " + json.dumps(datos, ensure_ascii=False) + ";\n",
                       encoding="utf-8")
    print(f"{len(datos['historico'])} meses reales y {len(datos['futuro'])} proyectados → {DESTINO.name}")
    print(datos["resumen"])


if __name__ == "__main__":
    main()
