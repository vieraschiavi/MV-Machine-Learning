"""Endpoints del pronóstico mensual: proyectar, volver a ver y exportar.

Proyectar corre como trabajo en segundo plano: son decenas de segundos, no una
respuesta. El resultado queda guardado en el workspace, así que cerrar la
ventana no lo pierde y dos personas miran el mismo número.
"""
from __future__ import annotations

import re
import time
from typing import Any, Literal

import pandas as pd
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ..core import jobs, storage, workspace
from ..core import licensing as L
from ..core.pronostico import archivo, datos, motor
from ..core.pronostico.contrato import HORIZONTE_MAX, HORIZONTE_MIN

router = APIRouter(prefix="/api/pronostico", tags=["pronostico"])


def _otras_hojas(ds_id: str) -> list[dict[str, Any]]:
    """Hojas del mismo libro de Excel que sí tienen fecha y valor."""
    out = []
    for d in storage.hermanas(ds_id):
        try:
            c = storage.clasificar_columnas(d["id"])
        except storage.IngestError:
            continue
        if c["fechas"] and c["numericas"]:
            out.append({"id": d["id"], "name": d.get("name"), "sheet": (d.get("origin") or {}).get("sheet")})
    return out


@router.get("/columnas/{ds_id}")
def columnas(ds_id: str) -> dict[str, Any]:
    """Qué sirve de fecha, de valor, de apertura y de explicación, y con qué conviene empezar."""
    try:
        out = datos.sugerir(ds_id)
    except storage.IngestError as exc:
        raise HTTPException(404, f"Dataset inexistente: {ds_id}") from exc
    ultimo = pd.Timestamp(out["hasta"]) if out["hasta"] else pd.Timestamp.today().replace(day=1).normalize()
    out["horizonte"] = {"minimo": HORIZONTE_MIN, "maximo": HORIZONTE_MAX,
                        "por_defecto": motor.horizonte_por_defecto(ultimo), "opciones": motor.opciones_de_horizonte(ultimo)}
    out["otras_hojas"] = [] if out["fechas"] and out["numericas"] else _otras_hojas(ds_id)
    return out


class PronosticarBody(BaseModel):
    dataset_id: str | None = None                # sin él, el dataset activo del workspace
    columna_tiempo: str | None = None            # sin ellas, las que sugiere `columnas`
    columna_valor: str | None = None
    agregacion: Literal["sum", "avg", "count", "min", "max"] = "sum"
    horizonte: int | None = Field(None, ge=HORIZONTE_MIN, le=HORIZONTE_MAX)
    dimension: str | None = None
    explicativas: list[str] = Field(default_factory=list, max_length=50)
    filtro: dict[str, str] | None = None
    profundidad: Literal["rapida", "normal", "profunda"] = "normal"
    titulo: str = Field("", max_length=200)


@router.post("")
def pronosticar(body: PronosticarBody) -> dict[str, Any]:
    try:
        ds = storage.dataset_para(body.dataset_id)
        meta = storage.load_meta(ds)
        sugerido = datos.sugerir(ds)["sugerido"]
    except storage.IngestError as exc:
        raise HTTPException(404, str(exc)) from exc
    # Los topes del nivel, antes de encolar: que la negativa llegue ahora y no después de esperar.
    L.check_rows(meta.rows)
    tiempo, valor = body.columna_tiempo or sugerido["tiempo"], body.columna_valor or sugerido["valor"]
    if not tiempo or not (valor or body.agregacion == "count"):
        falta = "una columna de fecha" if not tiempo else "una columna numérica"
        raise HTTPException(400, f"Para proyectar hace falta {falta} y este dataset no tiene. Columnas que trae: "
                                 f"{', '.join(c['name'] for c in meta.columns[:12])}.")
    existentes = {c["name"] for c in meta.columns}
    for c in [tiempo, valor, body.dimension, *body.explicativas, *(body.filtro or {})]:
        if c and c not in existentes:
            raise HTTPException(400, f"La columna «{c}» no existe en el dataset.")
    profundidad = "rapida" if L.current_tier().name == "demo" else body.profundidad
    titulo = body.titulo or f"{valor or 'Cantidad de filas'} · {meta.name}"

    def work(progress) -> dict[str, Any]:
        r = motor.pronosticar_dataset(ds, tiempo, valor or tiempo, agregacion=body.agregacion, horizonte=body.horizonte,
                                      dimension=body.dimension, explicativas=body.explicativas, filtro=body.filtro,
                                      profundidad=profundidad, titulo=titulo, progreso=progress)
        return {"id": archivo.guardar(r), "titulo": titulo}

    return jobs.run("forecast", f"Pronóstico de «{valor or 'filas'}»", work, meta={"dataset_id": ds})


@router.get("")
def listar() -> list[dict[str, Any]]:
    return archivo.listar()


@router.get("/{pid}")
def leer(pid: str) -> dict[str, Any]:
    try:
        return archivo.leer(pid)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.delete("/{pid}")
def borrar(pid: str) -> dict[str, Any]:
    try:
        archivo.borrar(pid)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {"ok": True}


@router.get("/{pid}/exportar")
def exportar(pid: str, formato: Literal["excel", "powerbi"] = "excel") -> FileResponse:
    from ..core.pronostico import salidas
    L.require("export_excel" if formato == "excel" else "scoring")
    r = leer(pid)
    base = re.sub(r"[^\w\-]+", "_", r["meta"]["titulo"]).strip("_")[:60] or "pronostico"
    ext = "xlsx" if formato == "excel" else "zip"
    destino = workspace.dir_for("exports") / f"Pronostico_{base}_{time.strftime('%Y%m%d_%H%M%S')}.{ext}"
    ruta = salidas.a_excel(r, destino) if formato == "excel" else salidas.empaquetar_powerbi(r, destino)
    return FileResponse(ruta, filename=ruta.name, media_type="application/octet-stream")
