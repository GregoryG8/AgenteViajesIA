"""Tiquetes separados con stopover: tiquete 1 origen⇄hub y tiquete 2 hub⇄destino.

Dos idas y vueltas suelen salir más baratas que cuatro solo ida. Cada consulta del tiquete 1
fija su regreso (regreso + k días en el hub) y cada una del tiquete 2 fija su ida (ida + k),
así que los días de la ida y del regreso se combinan libremente sin consultas extra.
Fase 1: todos los hubs con el día del medio. Fase 2: los `top_hubs` mejores con el resto de días.
"""

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from viajes.dominio.errores import FuenteBloqueada
from viajes.dominio.modelos import ConsultaVuelo, SolicitudEscalas, Vuelo

Buscar = Callable[[ConsultaVuelo], list[Vuelo]]
MIN_HORAS_EN_HUB = 12  # menos que esto es autotransbordo (riesgoso), no stopover


@dataclass
class Combinacion:
    hub: str
    tiquete1: Vuelo  # origen⇄hub
    tiquete2: Vuelo  # hub⇄destino
    dias_ida: int  # días nominales en el hub a la ida
    dias_regreso: int

    @property
    def precio(self) -> Decimal:
        return self.tiquete1.precio + self.tiquete2.precio

    @property
    def horas_en_hub_ida(self) -> float:
        return (self.tiquete2.ida[0].salida - self.tiquete1.ida[-1].llegada).total_seconds() / 3600


@dataclass
class ResultadoEscalas:
    combinaciones: list[Combinacion]  # la mejor por hub, de la más barata a la más cara
    directo: Vuelo | None
    consultas: int
    detenido_por: str | None = None
    motivo: str | None = None


def ejecutar_escalas(s: SolicitudEscalas, buscar: Buscar) -> ResultadoEscalas:
    t1: dict[str, dict[int, list[Vuelo]]] = defaultdict(dict)  # hub -> días al regreso -> vuelos
    t2: dict[str, dict[int, list[Vuelo]]] = defaultdict(dict)  # hub -> días a la ida -> vuelos
    directos: list[Vuelo] = []
    n = 0

    def consultar(o, d, ida, reg) -> list[Vuelo]:
        nonlocal n
        n += 1
        vuelos = buscar(s.consulta(o, d, ida, reg))
        for v in vuelos:
            v.fecha_regreso = v.fecha_regreso or reg
        return vuelos

    def probar(hub: str, k: int) -> bool:
        if n + 2 > s.max_consultas:
            return False
        t1[hub][k] = consultar(s.origen, hub, s.ida, s.regreso + timedelta(days=k))
        t2[hub][k] = consultar(hub, s.destino, s.ida + timedelta(days=k), s.regreso)
        return True

    def resultado(detenido_por=None, motivo=None) -> ResultadoEscalas:
        mejores = [c for h in t1 if (c := _mejor(h, t1[h], t2.get(h, {}))) is not None]
        mejores.sort(key=lambda c: c.precio)
        directo = min(directos, key=lambda v: v.precio, default=None)
        return ResultadoEscalas(mejores, directo, n, detenido_por, motivo)

    k0 = s.dias[len(s.dias) // 2]
    try:
        directos = consultar(s.origen, s.destino, s.ida, s.regreso)
        for hub in s.hubs:
            if not probar(hub, k0):
                break
        for c in resultado().combinaciones[: s.top_hubs]:
            for k in s.dias:
                if k != k0 and not probar(c.hub, k):
                    break
    except FuenteBloqueada as e:
        return resultado("bloqueo", e.motivo)
    return resultado()


def _mejor(hub: str, t1: dict[int, list[Vuelo]], t2: dict[int, list[Vuelo]]) -> Combinacion | None:
    candidatas = (
        Combinacion(hub, a, b, kb, ka)
        for ka, vuelos1 in t1.items()
        for a in vuelos1
        for kb, vuelos2 in t2.items()
        for b in vuelos2
    )
    validas = [c for c in candidatas if c.horas_en_hub_ida >= MIN_HORAS_EN_HUB]
    return min(validas, key=lambda c: c.precio, default=None)


def ordenar_hubs(
    hubs: list[str], tiquete1: dict[str, Decimal | None], tiquete2: dict[str, Decimal | None]
) -> list[str]:
    """Ordena hubs por precio estimado (tiquete 1 + tiquete 2) con precios orientativos.

    Primero los hubs con dato de ambos tiquetes (por la suma); luego los que solo tienen el
    tiquete 2 (por ese precio); al final los que no tienen tiquete 2. No se inventa el tiquete 1
    que falta: un tramo hub→destino corto y barato (ICN→NRT) no dice nada de llegar al hub.
    """

    def clave(h: str):
        t1, t2 = tiquete1.get(h), tiquete2.get(h)
        if t2 is None:
            return (2, Decimal(0))
        return (1, t2) if t1 is None else (0, t1 + t2)

    return sorted(hubs, key=clave)
