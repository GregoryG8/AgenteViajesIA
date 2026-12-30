"""Estrategias para abaratar unas fechas fijas, comparadas contra la ida y vuelta normal.

Orden de las consultas (si el presupuesto se acaba, quedan las primeras): ida y vuelta (la base), dos
sencillos (la ida sencilla se comparte con cada regreso), por cada `regreso_desde` el open-jaw de un
solo tiquete y su versión en dos sencillos, y al final los stopovers en los hubs (motor de escalas).
"""

from collections.abc import Callable
from dataclasses import dataclass

from viajes.dominio.errores import FuenteBloqueada
from viajes.dominio.modelos import ConsultaVuelo, OpcionViaje, SolicitudEscalas, Vuelo
from viajes.motor.escalas import ejecutar_escalas

Buscar = Callable[[ConsultaVuelo], list[Vuelo]]


@dataclass
class ResultadoEstrategias:
    opciones: list[OpcionViaje]  # de la más barata a la más cara; la mejor de cada estrategia y ciudad
    consultas: int
    detenido_por: str | None = None
    motivo: str | None = None


def ejecutar_estrategias(
    s: SolicitudEscalas, regreso_desde: list[str], buscar: Buscar
) -> ResultadoEstrategias:
    opciones: list[OpcionViaje] = []
    n = 0

    def mejor(c: ConsultaVuelo) -> Vuelo | None:
        nonlocal n
        n += 1
        vuelos = buscar(c)
        for v in vuelos:
            v.fecha_regreso = v.fecha_regreso or c.fecha_regreso
        return min(vuelos, key=lambda v: v.precio, default=None)

    def queda(k: int = 1) -> bool:
        return n + k <= s.max_consultas

    def resultado(detenido_por=None, motivo=None) -> ResultadoEstrategias:
        return ResultadoEstrategias(sorted(opciones, key=lambda o: o.precio), n, detenido_por, motivo)

    base = s.consulta(s.origen, s.destino, s.ida, s.regreso)
    try:
        if v := mejor(base):
            opciones.append(OpcionViaje(estrategia="ida_vuelta", vuelos=[v]))
        ida = mejor(s.consulta(s.origen, s.destino, s.ida, None)) if queda() else None
        for desde in [s.destino, *regreso_desde]:
            otra = None if desde == s.destino else desde
            if queda() and (vuelta := mejor(s.consulta(desde, s.origen, s.regreso, None))) and ida:
                opciones.append(
                    OpcionViaje(estrategia="dos_sencillos", vuelos=[ida, vuelta], regreso_desde=otra)
                )
            if otra and queda():
                c = ConsultaVuelo.model_validate({**base.model_dump(), "regreso_desde": otra})
                if v := mejor(c):
                    opciones.append(OpcionViaje(estrategia="open_jaw", vuelos=[v], regreso_desde=otra))
        if s.hubs and queda(3):  # el directo de escalas sale de la caché: ya se buscó arriba
            r = ejecutar_escalas(s.model_copy(update={"max_consultas": s.max_consultas - n}), buscar)
            n += r.consultas
            opciones += [
                OpcionViaje(estrategia="stopover", vuelos=[c.tiquete1, c.tiquete2], hub=c.hub)
                for c in r.combinaciones
            ]
            if r.detenido_por:
                return resultado(r.detenido_por, r.motivo)
    except FuenteBloqueada as e:
        return resultado("bloqueo", e.motivo)
    return resultado()
