"""Grafo de caminos baratos con precios orientativos (Travelpayouts): gratis, sin gastar la cuota
de Google/SerpApi. Sirve para elegir qué hubs confirmar después con `buscar_mejor`."""

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal

from viajes.dominio.puertos import FuentePrecios
from viajes.motor.grafo import Camino, caminos
from viajes.programas import programas_en
from viajes.visas.evaluador import ORDEN_LISTAS, Evaluador, cargar_paises


@dataclass
class CaminoEvaluado:
    camino: Camino
    # sin_visa | en_linea | sin_dato | con_visa (un stopover nunca es "escala": se entra). Un tiquete
    # único origen⇄destino es sin_dato: Travelpayouts no dice por dónde conecta (puede ser EE. UU.)
    lista: str
    aproximado: bool  # algún tramo no tenía dato para el mes y se usó el de otra fecha
    programas: list[dict]  # programas de stopover de aerolíneas en sus hubs


def armar_grafo(
    origen: str,
    destino: str,
    mes: str,
    hubs: list[str],
    precios: FuentePrecios,
    evaluador: Evaluador,
    *,
    max_hubs: int = 2,
    primeros: int = 8,
    ultimos: int = 12,
    al_avanzar: Callable[[], None] | None = None,
) -> list[CaminoEvaluado]:
    """Aristas origen→hub (si no hay dato del mes, el más barato de otra fecha, marcado como
    aproximado), hub→destino del mes y, con 2 hubs, de los `primeros` hubs más baratos desde el
    origen a los `ultimos` más baratos hacia el destino."""
    paises = cargar_paises()
    extremos = {paises.get(origen), paises.get(destino)}
    hubs = [h for h in dict.fromkeys(hubs) if paises.get(h) not in extremos]
    aristas: dict[tuple[str, str], Decimal] = {}
    aproximadas: set[tuple[str, str]] = set()

    def poner(a: str, b: str, aproximar: bool = False) -> None:
        p = precios.minimo(a, b, mes)
        if p is None and aproximar and (p := precios.minimo(a, b, None)) is not None:
            aproximadas.add((a, b))
        if p is not None:
            aristas[a, b] = p
        if al_avanzar:
            al_avanzar()

    poner(origen, destino, aproximar=True)
    for h in hubs:
        poner(origen, h, aproximar=True)
        poner(h, destino)
    if max_hubs >= 2:

        def mas_baratos(clave, n):
            return sorted((h for h in hubs if clave(h) in aristas), key=lambda h: aristas[clave(h)])[:n]

        for a in mas_baratos(lambda h: (origen, h), primeros):
            for b in mas_baratos(lambda h: (h, destino), ultimos):
                if a != b:
                    poner(a, b)

    evaluados = []
    for c in caminos(origen, destino, aristas, max_hubs):
        lista = max(
            (evaluador.categoria(origen, destino, [], stopover=h) for h in c.hubs),
            key=ORDEN_LISTAS.index,
            default="sin_dato",
        )
        aproximado = any((a, b) in aproximadas for a, b, _ in c.tramos)
        evaluados.append(CaminoEvaluado(c, lista, aproximado, programas_en(list(c.hubs))))
    return evaluados
