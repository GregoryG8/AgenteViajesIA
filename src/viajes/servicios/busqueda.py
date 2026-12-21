"""Caso de uso: matriz de fechas. Une el motor (puro) con la fuente protegida y el repositorio."""

from collections.abc import Callable
from dataclasses import dataclass

from viajes.almacen.sqlite_repo import RepoSQLite
from viajes.dominio.modelos import SolicitudMatriz
from viajes.dominio.puertos import FuenteVuelos
from viajes.fuentes.base import FuenteProtegida
from viajes.motor.matriz import ResultadoMatriz, ejecutar_matriz, generar_pares

SEG_POR_PETICION = 3.0  # medido a ojo con fast-flights; solo para el aviso de tiempo


@dataclass
class Busqueda:
    resultado: ResultadoMatriz
    consultas_red: int
    desde_cache: int


def total_consultas(s: SolicitudMatriz) -> int:
    return min(s.max_consultas, len(generar_pares(s)) * len(s.origenes) * len(s.destinos))


def estimar_segundos(s: SolicitudMatriz, pausa: tuple[float, float]) -> int:
    """Peor caso: nada en caché."""
    return round(total_consultas(s) * (SEG_POR_PETICION + sum(pausa) / 2))


def buscar_matriz(s: SolicitudMatriz, fuente: FuenteVuelos, repo: RepoSQLite, *,
                  usar_cache: bool = True, pausa: tuple[float, float] = (2.0, 4.0),
                  al_avanzar: Callable[[], None] | None = None) -> Busqueda:
    protegida = FuenteProtegida(fuente, repo, usar_cache=usar_cache, pausa=pausa)

    def buscar(c):
        try:
            return protegida.buscar(c)
        finally:
            if al_avanzar:
                al_avanzar()

    resultado = ejecutar_matriz(s, buscar)
    return Busqueda(resultado, protegida.consultas_red, protegida.desde_cache)
