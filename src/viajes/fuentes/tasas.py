"""Tasas de cambio gratis (sin cuenta) para pasar el costo de los trámites a la moneda del tiquete.

open.er-api.com actualiza una vez al día y pide citarlo; se guarda un día en data/ para no repetir.
"""

import json
from collections.abc import Callable
from datetime import date
from pathlib import Path

from viajes.fuentes.serpapi import descargar_urllib

URL = "https://open.er-api.com/v6/latest/USD"
FUENTE = "https://www.exchangerate-api.com"  # atribución que pide el plan gratis


def tasas(cache: Path, hoy: date, bajar: Callable[[str], str] = descargar_urllib) -> dict[str, float] | None:
    """Unidades de cada moneda por 1 USD. Sin red sirve la última guardada; None si nunca se bajó."""
    guardado = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else None
    if guardado and guardado["fecha"] == str(hoy):
        return guardado["rates"]
    try:
        d = json.loads(bajar(URL))
        if d.get("result") != "success":
            raise ValueError(d.get("error-type", "respuesta inesperada"))
        rates = d["rates"]
    except (OSError, ValueError, KeyError):
        return guardado["rates"] if guardado else None
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({"fecha": str(hoy), "rates": rates}), encoding="utf-8")
    return rates
