"""Programas de stopover de aerolíneas (hotel gratis o con descuento en su hub), curados a mano
con fuente en `datos/programas_stopover.toml`. Aplican con UN solo tiquete de esa aerolínea que
pase por su hub, no con tiquetes separados."""

import tomllib
from functools import cache

from viajes.visas.evaluador import RAIZ


@cache
def cargar_programas() -> list[dict]:
    return tomllib.loads((RAIZ / "datos" / "programas_stopover.toml").read_text(encoding="utf-8"))["programa"]


def programas_en(hubs: list[str], aerolineas: list[str] | None = None) -> list[dict]:
    """Programas cuyo hub está en `hubs` y, si se pasan aerolíneas, que vuele alguna de ellas."""
    return [
        p
        for p in cargar_programas()
        if set(p["hubs"]) & set(hubs) and (aerolineas is None or p["aerolinea"] in aerolineas)
    ]
