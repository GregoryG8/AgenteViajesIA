"""Travelpayouts (Aviasales) Data API: precios mínimos en caché de búsquedas recientes de usuarios.

Gratis con token de afiliado; límite de 600 peticiones/min. Son precios ORIENTATIVOS: solo sirven
para ordenar candidatos, que luego se confirman con Google Flights. Nunca se muestran como precio final.
"""

import json
import urllib.parse
import urllib.request
from collections.abc import Callable
from decimal import Decimal

URL = "https://api.travelpayouts.com/aviasales/v3/prices_for_dates"


def descargar_urllib(url: str, cabeceras: dict[str, str]) -> str:
    with urllib.request.urlopen(urllib.request.Request(url, headers=cabeceras), timeout=30) as r:
        return r.read().decode("utf-8")


class Travelpayouts:
    nombre = "travelpayouts"

    def __init__(
        self,
        token: str,
        moneda: str = "COP",
        descargar: Callable[[str, dict[str, str]], str] = descargar_urllib,
    ):
        self.token, self.moneda, self.descargar = token, moneda, descargar

    def minimo(self, origen: str, destino: str, mes: str | None) -> Decimal | None:
        """Precio ida y vuelta más bajo visto para salidas en `mes` (AAAA-MM), o en cualquier fecha
        si `mes` es None; None si no hay datos."""
        params = {
            "origin": origen,
            "destination": destino,
            "one_way": "false",
            "currency": self.moneda.lower(),
            "sorting": "price",
            "limit": 1,
        }
        if mes:
            params["departure_at"] = mes
        q = urllib.parse.urlencode(params)
        # el token va en cabecera, nunca en la URL (las URL acaban en logs)
        datos = json.loads(self.descargar(f"{URL}?{q}", {"X-Access-Token": self.token}))
        if not datos.get("success"):
            raise RuntimeError(f"Travelpayouts: {datos.get('error')}")
        return Decimal(datos["data"][0]["price"]) if datos["data"] else None
