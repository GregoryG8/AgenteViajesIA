from typing import Protocol

from viajes.dominio.modelos import ConsultaVuelo, Vuelo


class FuenteVuelos(Protocol):
    """Toda fuente devuelve el mismo modelo `Vuelo`. Ante bloqueo lanza `FuenteBloqueada`."""

    nombre: str

    def buscar(self, c: ConsultaVuelo) -> list[Vuelo]: ...
