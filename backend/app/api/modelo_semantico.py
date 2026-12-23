"""Endpoints de modelos semánticos (Power BI, Fabric, Analysis Services) como origen."""
from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Any, Literal

import pandas as pd
from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field, SecretStr
from starlette.concurrency import run_in_threadpool

from ..config import settings
from ..core import conector_aas as AASC
from ..core import connectors as C
from ..core import jobs, storage
from ..core import licensing as L
from ..core import modelo_semantico as MS


class _SinEco(APIRoute):
    """El 422 de fábrica devuelve lo que se mandó, y acá eso puede incluir el token de Power BI."""

    def get_route_handler(self) -> Callable:
        original = super().get_route_handler()

        async def atender(request: Request):
            try:
                return await original(request)
            except RequestValidationError as exc:
                raise HTTPException(422, [{k: e[k] for k in ("type", "loc", "msg")} for e in exc.errors()]) from None

        return atender


router = APIRouter(prefix="/api/modelo-semantico", tags=["modelo-semantico"], route_class=_SinEco)


@router.post("/leer")
async def leer(archivo: UploadFile = File(...)) -> dict[str, Any]:
    """El catálogo de un .pbit, model.bim, TMDL o PBIP en .zip. No toca datos ni guarda el archivo."""
    crudo = await archivo.read(MS.TOPE_ARCHIVO + 1)
    if len(crudo) > MS.TOPE_ARCHIVO:
        raise HTTPException(413, f"El archivo pasa los {max(MS.TOPE_ARCHIVO // MS.MB, 1)} MB: la definición de un "
                                 "modelo no ocupa tanto. " + MS.COMO_EXPORTAR)
    try:
        return await run_in_threadpool(MS.leer_bytes, archivo.filename or "modelo", crudo)
    except MS.ErrorModelo as exc:
        raise HTTPException(400, str(exc)) from exc


class Columna(BaseModel):
    tabla: str
    columna: str


class Medida(BaseModel):
    tabla: str = ""                     # sólo informativa: el nombre de una medida no se repite en el modelo
    nombre: str


class Filtro(Columna):
    valores: list[str | int | float | bool | None]


class ConsultaBody(BaseModel):
    fecha: Columna
    medidas: list[Medida]               # la primera es la que se proyecta
    dimensiones: list[Columna] = []
    meses: int = 72
    desde: date | None = None
    filtros: list[Filtro] = []


@router.post("/consulta")
def consulta(body: ConsultaBody) -> dict[str, Any]:
    """El DAX que trae la serie por mes y los nombres con que salen sus columnas."""
    p = body.model_dump()
    try:
        return {"dax": MS.consulta_dax(p["fecha"], p["medidas"], p["dimensiones"], p["meses"], p["desde"],
                                       p["filtros"]),
                "columnas": MS.columnas_de_salida(p["medidas"], p["dimensiones"])}
    except MS.ErrorModelo as exc:
        raise HTTPException(400, str(exc)) from exc


class TraerBody(BaseModel):
    via: Literal["rest", "conector"]
    dax: str
    nombre: str = ""
    area_id: str | None = None          # rest: vacío es «Mi área de trabajo»
    modelo_id: str | None = None        # rest: el GUID del modelo; conector: su nombre, si no es el del perfil
    token: SecretStr | None = None      # vive lo que dura el trabajo: no se guarda ni se registra
    connector_id: str | None = None
    no_suman: list[str] = Field(default_factory=list, max_length=50)    # columnas de salida que son cocientes o conteos


def _por_rest(body: TraerBody) -> tuple[Callable[[], pd.DataFrame], dict[str, Any]]:
    token = body.token.get_secret_value() if body.token else None
    MS.preparar_rest(body.modelo_id, token, body.dax, body.area_id)
    return (lambda: MS.ejecutar_rest(body.modelo_id, token, body.dax, body.area_id),
            {"via": "rest", "modelo_id": body.modelo_id, "area_id": body.area_id})


def _por_conector(body: TraerBody) -> tuple[Callable[[], pd.DataFrame], dict[str, Any]]:
    if not body.connector_id:
        raise MS.ErrorModelo("Elegí la conexión guardada de Analysis Services.")
    try:
        perfil = C.get_profile(body.connector_id)
    except C.ConnectionError_ as exc:
        raise HTTPException(404, str(exc)) from exc
    if perfil.get("engine") != C.AAS:
        raise MS.ErrorModelo("Esa conexión no es de Analysis Services ni de Power BI: no entiende DAX.")
    AASC.solo_lectura(body.dax)

    def leer_aas() -> pd.DataFrame:
        df = AASC.leer(perfil, body.dax, None, body.modelo_id)
        return df.set_axis(MS.limpiar_columnas(df.columns), axis=1)

    return leer_aas, {"via": "conector", "connection": perfil["id"], "host": perfil.get("host"),
                      "database": body.modelo_id or perfil.get("database")}


@router.post("/traer")
def traer(body: TraerBody) -> dict[str, Any]:
    """Corre la consulta en segundo plano y deja el resultado como el dataset de todas las pestañas."""
    L.require("sql_connectors")
    try:
        buscar, origen = _por_rest(body) if body.via == "rest" else _por_conector(body)
    except (MS.ErrorModelo, AASC.ErrorAAS) as exc:
        raise HTTPException(400, str(exc)) from exc
    nombre = body.nombre.strip() or "Modelo semántico"
    dax = body.dax

    def trabajo(progress: Callable[[float, str], None]) -> dict[str, Any]:
        progress(5.0, "Consultando el modelo…")
        df = buscar()
        avisos = df.attrs.get("avisos", [])
        if df.empty:
            raise MS.ErrorModelo("La consulta no devolvió ninguna fila: revisá la fecha y los filtros elegidos, y que "
                                 "tu cuenta vea datos en ese modelo (puede tener seguridad por filas).")
        L.check_rows(len(df))
        progress(70.0, f"{len(df):,} filas leídas")
        paso = max(int(settings.chunk_rows), 1)
        meta = storage.ingest_frames((df.iloc[i:i + paso] for i in range(0, len(df), paso)), nombre, source="modelo",
                                     origin={"engine": C.AAS, **origen, "sql": dax, "avisos": avisos, "no_suman": body.no_suman})
        storage.elegir_dataset_activo(meta.id)
        return {"dataset_id": meta.id, "filas": meta.rows, "avisos": avisos}

    return jobs.run("extract", f"Modelo semántico · {nombre}", trabajo, meta={"via": body.via})
