"""Los pronósticos guardados del workspace: un JSON por corrida, con el resultado del contrato."""
from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from .. import storage as S
from .. import workspace

PREFIJO = "pron_"
MAX_GUARDADOS = 100


def _carpeta() -> Path:
    # Dentro de «models» para que viaje con las copias del workspace y respete MV_MODEL_DIR.
    p = workspace.dir_for("models") / "pronosticos"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _ruta(pid: str) -> Path:
    if not (pid.startswith(PREFIJO) and S.SAFE_ID.match(pid)):
        raise FileNotFoundError(f"Pronóstico inexistente: {pid}")
    return _carpeta() / f"{pid}.json"


def _resumen(pid: str, r: dict[str, Any]) -> dict[str, Any]:
    return {"id": pid, "titulo": r["meta"]["titulo"], "generado": r["meta"]["generado"], "dataset_id": r["meta"]["dataset_id"],
            "clase": r["calidad"]["clase"], "precision_pct": r["kpis"]["precision_pct"]}


def guardar(resultado: dict[str, Any]) -> str:
    """Escribe el resultado y devuelve su id. Se conservan los últimos `MAX_GUARDADOS`."""
    pid = f"{PREFIJO}{uuid.uuid4().hex[:12]}"
    ruta = _ruta(pid)
    provisorio = ruta.with_suffix(".tmp")
    provisorio.write_text(json.dumps({"resumen": _resumen(pid, resultado), "resultado": resultado}, ensure_ascii=False,
                                     allow_nan=False), encoding="utf-8")
    provisorio.replace(ruta)                     # nunca queda uno a medio escribir
    for viejo in _ordenados()[MAX_GUARDADOS:]:
        viejo.unlink(missing_ok=True)
    return pid


def _ordenados() -> list[Path]:
    return sorted(_carpeta().glob(f"{PREFIJO}*.json"), key=lambda p: p.stat().st_mtime, reverse=True)


def leer(pid: str) -> dict[str, Any]:
    ruta = _ruta(pid)
    if not ruta.exists():
        raise FileNotFoundError(f"Pronóstico inexistente: {pid}")
    return json.loads(ruta.read_text(encoding="utf-8"))["resultado"]


def listar() -> list[dict[str, Any]]:
    out = []
    for p in _ordenados():
        try:
            out.append(json.loads(p.read_text(encoding="utf-8"))["resumen"])
        except (OSError, ValueError, KeyError):
            continue                             # un archivo roto no tapa a los demás
    return out


def borrar(pid: str) -> None:
    ruta = _ruta(pid)
    if not ruta.exists():
        raise FileNotFoundError(f"Pronóstico inexistente: {pid}")
    ruta.unlink()
