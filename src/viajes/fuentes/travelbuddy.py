"""Travel Buddy (RapidAPI, plan BASIC gratis: 120 consultas/mes): segunda opinión NO oficial sobre la entrada.

Sus términos dejan guardar un par hasta un día y piden decir que el dato es no oficial. No trae tránsito.
Con el plan gratis, pasada la cuota responde 429 (no cobra); ante cualquier error se deja de preguntar.
"""

import json
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import date
from pathlib import Path

URL = "https://visa-requirement.p.rapidapi.com/v2/visa/check"
HOST = "visa-requirement.p.rapidapi.com"
FUENTE = "https://travel-buddy.ai/api/"
# green sin visa; yellow eTA o trámite rápido; blue eVisa o visa a la llegada; red visa antes de viajar
COLOR = {"green": "libre", "yellow": "tramite", "blue": "tramite", "red": "requiere_visa"}
POR_CODIGO = {
    429: "cuota del mes agotada o muchas consultas seguidas",
    401: "clave no válida",
    403: "sin suscripción",
}


def pedir(cuerpo: dict, clave: str) -> dict:
    cabeceras = {"Content-Type": "application/json", "x-rapidapi-key": clave, "x-rapidapi-host": HOST}
    req = urllib.request.Request(URL, json.dumps(cuerpo).encode(), cabeceras, method="POST")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def entrada(
    pasaporte: str,
    paises: list[str],
    clave: str,
    cache: Path,
    hoy: date,
    pedir: Callable[[dict, str], dict] = pedir,
) -> tuple[dict[str, str], str | None]:
    """País → libre | tramite | requiere_visa, y por qué se dejó de preguntar (None si no hubo problema)."""
    guardado = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {}
    vigente = guardado.get("fecha") == str(hoy) and guardado.get("pasaporte") == pasaporte
    datos: dict[str, str] = guardado["paises"] if vigente else {}
    aviso = None
    for pais in dict.fromkeys(paises):
        if pais in datos:
            continue
        try:
            d = pedir({"passport": pasaporte, "destination": pais}, clave)
        except urllib.error.HTTPError as e:
            aviso = POR_CODIGO.get(e.code, f"HTTP {e.code}")
            break
        except (OSError, ValueError) as e:
            aviso = f"sin respuesta ({e})"
            break
        color = (d.get("data") or {}).get("visa_rules", {}).get("primary_rule", {}).get("color")
        if not d.get("error") and color in COLOR:  # `error: true` llega con HTTP 200 (par desconocido)
            datos[pais] = COLOR[color]
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(
        json.dumps({"fecha": str(hoy), "pasaporte": pasaporte, "paises": datos}), encoding="utf-8"
    )
    return {p: datos[p] for p in paises if p in datos}, aviso
