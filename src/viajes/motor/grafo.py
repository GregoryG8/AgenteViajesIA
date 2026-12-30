"""Grafo de tiquetes: cada arista es un tiquete ida y vuelta (a⇄b) con su precio; un camino con
hubs son tiquetes separados con stopover en cada hub. Lógica pura, sin fuentes ni red."""

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Camino:
    nodos: tuple[str, ...]
    tramos: tuple[tuple[str, str, Decimal], ...]

    @property
    def precio(self) -> Decimal:
        return sum((p for _, _, p in self.tramos), Decimal(0))

    @property
    def hubs(self) -> tuple[str, ...]:
        return self.nodos[1:-1]


def caminos(
    origen: str, destino: str, aristas: dict[tuple[str, str], Decimal], max_hubs: int = 2
) -> list[Camino]:
    """Todos los caminos simples origen→…→destino con hasta `max_hubs` hubs; por precio y, si
    empatan, primero el de menos tiquetes (menos riesgo de perder una conexión)."""
    salidas: dict[str, list[tuple[str, Decimal]]] = {}
    for (a, b), p in aristas.items():
        salidas.setdefault(a, []).append((b, p))
    encontrados: list[Camino] = []

    def explorar(nodos: tuple[str, ...], tramos: tuple) -> None:
        for b, p in salidas.get(nodos[-1], []):
            if b in nodos:
                continue
            if b == destino:
                encontrados.append(Camino((*nodos, b), (*tramos, (nodos[-1], b, p))))
            elif len(nodos) <= max_hubs:  # nodos = origen + hubs ya usados
                explorar((*nodos, b), (*tramos, (nodos[-1], b, p)))

    explorar((origen,), ())
    return sorted(encontrados, key=lambda c: (c.precio, len(c.tramos)))
