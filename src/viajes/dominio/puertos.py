from decimal import Decimal
from typing import Protocol

from viajes.dominio.modelos import ConsultaVuelo, Vuelo


class FuenteVuelos(Protocol):
    """Toda fuente devuelve el mismo modelo `Vuelo`. Ante bloqueo lanza `FuenteBloqueada`."""

    nombre: str

    def buscar(self, c: ConsultaVuelo) -> list[Vuelo]: ...


class FuentePrecios(Protocol):
    """Precios orientativos (en caché, no en vivo): solo para ordenar candidatos antes de confirmarlos."""

    def minimo(self, origen: str, destino: str, mes: str | None) -> Decimal | None:
        """Ida y vuelta más barata vista para salidas en `mes` (AAAA-MM) o, con None, en cualquier fecha."""
        ...
