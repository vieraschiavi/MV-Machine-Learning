"""Genera `ventas_mensuales.csv`: ventas por mes y país, sintéticas.

Es el ejemplo de la pestaña **Proyecciones** y el que se ve en el video y en la
portada del sitio. Tiene lo que tiene una serie comercial de verdad: tendencia,
un diciembre fuerte y un enero flojo, un país que crece más que los otros, una
caída que después se recupera y ruido que ningún modelo puede adivinar.

El precio y la publicidad mueven las ventas de verdad en la fórmula, para que la
pantalla que explica «qué mueve el número» tenga algo que encontrar.

Los datos son inventados. No hay ninguna cifra real acá.

Uso:
    python examples/generar_ventas.py
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

DESDE = "2019-01-01"
MESES = 95                 # hasta noviembre de 2026
SEMILLA = 20261223

# país → (ventas de arranque en miles, crecimiento mensual, ruido)
PAISES = {
    "Uruguay": (410, 0.0030, 0.035),
    "Argentina": (980, 0.0042, 0.050),
    "Chile": (720, 0.0068, 0.040),
    "Paraguay": (260, 0.0051, 0.045),
}
# Cuánto se aparta cada mes del año de un mes promedio.
ESTACION = (0.86, 0.88, 0.98, 0.97, 1.02, 0.99, 0.98, 1.01, 1.02, 1.05, 1.07, 1.17)
CAIDA = (14, 26)           # de marzo de 2020 a marzo de 2021


def _bache(i: int) -> float:
    """Una caída del 16 % que se recupera de a poco."""
    desde, hasta = CAIDA
    if not desde <= i < hasta:
        return 1.0
    return 1 - 0.16 * (hasta - i) / (hasta - desde)


def generar(semilla: int = SEMILLA) -> pd.DataFrame:
    r = np.random.default_rng(semilla)
    filas = []
    for i, mes in enumerate(pd.date_range(DESDE, periods=MESES, freq="MS")):
        for pais, (base, ritmo, ruido) in PAISES.items():
            precio = 24 + 0.06 * i + r.normal(0, 0.9)
            publicidad = base * (0.05 + 0.012 * np.sin(i / 7)) * r.normal(1, 0.16)
            ventas = (base * (1 + ritmo) ** i * ESTACION[mes.month - 1] * _bache(i)
                      * (1 - 0.012 * (precio - 24 - 0.06 * i))
                      * (1 + 0.9 * (publicidad / base - 0.05))
                      * r.normal(1, ruido))
            filas.append((f"{mes:%Y-%m-%d}", pais, round(ventas * 1000),
                          round(precio, 2), round(publicidad * 1000)))
    return pd.DataFrame(filas, columns=["Fecha", "Pais", "Ventas",
                                        "PrecioPromedio", "Publicidad"])


if __name__ == "__main__":
    destino = Path(__file__).resolve().parent / "ventas_mensuales.csv"
    datos = generar()
    datos.to_csv(destino, index=False, sep=";", encoding="utf-8-sig")
    print(f"{len(datos)} filas → {destino.name}")
