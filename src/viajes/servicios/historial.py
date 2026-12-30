"""Caso de uso: precios mínimos guardados de cada consulta de una ruta (para ver si sube o baja)."""

import json
from datetime import date

from viajes.almacen.sqlite_repo import RepoSQLite


def historial_precios(
    repo: RepoSQLite, origen: str, destino: str, ida: date | None = None, regreso: date | None = None
) -> dict:
    """{min, max, ultimo, serie}: una fila por consulta hecha (no por caché), de la más vieja a la última."""
    serie = [
        {
            "consultado_en": f["consultado_en"],
            "fecha_ida": f["fecha_ida"],
            "fecha_regreso": f["fecha_regreso"],
            "precio": int(f["precio"]),
            "moneda": f["moneda"],
            "aerolineas": json.loads(f["aerolineas"]),
            "escalas": f["escalas"],
            "fuente": f["fuente"],
        }
        for f in repo.historial(origen, destino)
        if (ida is None or f["fecha_ida"] == ida.isoformat())
        and (regreso is None or f["fecha_regreso"] == regreso.isoformat())
    ]
    por_precio = sorted(serie, key=lambda f: f["precio"])
    return {
        "min": por_precio[0] if serie else None,
        "max": por_precio[-1] if serie else None,
        "ultimo": serie[-1] if serie else None,
        "serie": serie,
    }
