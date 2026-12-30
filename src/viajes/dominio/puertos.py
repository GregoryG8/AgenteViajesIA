from datetime import date
from decimal import Decimal
from typing import Protocol

from viajes.dominio.modelos import ConsultaCalendario, ConsultaVuelo, Vuelo


class FuenteVuelos(Protocol):
    """Toda fuente devuelve el mismo modelo `Vuelo`. Ante bloqueo lanza `FuenteBloqueada`."""

    nombre: str

    def buscar(self, c: ConsultaVuelo) -> list[Vuelo]: ...


class FuentePrecios(Protocol):
    """Precios orientativos (en caché, no en vivo): solo para ordenar candidatos antes de confirmarlos."""

    def minimo(self, origen: str, destino: str, mes: str | None) -> Decimal | None:
        """Ida y vuelta más barata vista para salidas en `mes` (AAAA-MM) o, con None, en cualquier fecha."""
        ...


class FuenteCalendario(Protocol):
    """Precio por fecha de salida (Google en vivo, por cualquier ruta): ordena fechas, no es precio final."""

    nombre: str

    def calendario(self, c: ConsultaCalendario) -> dict[date, Decimal]: ...
