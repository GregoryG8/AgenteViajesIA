"""Caso de uso: stopover del programa de una aerolínea, con UN solo tiquete multi-ciudad por su hub.

Compara el mismo tiquete (misma aerolínea, mismas fechas) sin parar con parar k días en el hub a la
ida. Los programas (hotel gratis, etc.) solo valen así, no con tiquetes separados.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

from viajes.almacen.sqlite_repo import RepoSQLite
from viajes.dominio.errores import FuenteBloqueada
from viajes.dominio.modelos import ConsultaVuelo, Vuelo
from viajes.dominio.puertos import FuenteVuelos
from viajes.fuentes.base import FuenteProtegida


@dataclass
class BusquedaPrograma:
    directo: Vuelo | None  # el mismo tiquete ida y vuelta, sin parar
    opciones: list[tuple[int, Vuelo]]  # (días entre tu salida y la salida del hub, el más barato)
    consultas_red: int
    desde_cache: int
    detenido_por: str | None = None
    motivo: str | None = None


def buscar_programa(
    base: ConsultaVuelo,
    hub: str,
    dias: list[int],
    fuente: FuenteVuelos,
    repo: RepoSQLite,
    *,
    usar_cache: bool = True,
    pausa: tuple[float, float] = (0.5, 1.0),
    al_avanzar: Callable[[], None] | None = None,
) -> BusquedaPrograma:
    # se validan todas antes de gastar una sola consulta (ValueError si el hub queda fuera del viaje)
    paradas = [
        ConsultaVuelo.model_validate(
            {**base.model_dump(), "escala_en": hub, "fecha_escala": base.fecha_ida + timedelta(days=k)}
        )
        for k in dias
    ]
    protegida = FuenteProtegida(fuente, repo, usar_cache=usar_cache, pausa=pausa)
    mejores, detenido_por, motivo = [], None, None
    for c in [base, *paradas]:
        try:
            vuelos = protegida.buscar(c)
        except FuenteBloqueada as e:
            detenido_por, motivo = "bloqueo", e.motivo
            break
        finally:
            if al_avanzar:
                al_avanzar()
        mejores.append(min(vuelos, key=lambda v: v.precio, default=None))
    directo = mejores[0] if mejores else None
    opciones = [(k, v) for k, v in zip(dias, mejores[1:], strict=False) if v]
    return BusquedaPrograma(
        directo, opciones, protegida.consultas_red, protegida.desde_cache, detenido_por, motivo
    )
