"""Caso de uso: matriz de fechas. Une el motor (puro) con la fuente protegida y el repositorio."""

from collections.abc import Callable
from dataclasses import dataclass

from viajes.almacen.sqlite_repo import RepoSQLite
from viajes.dominio.modelos import SolicitudMatriz
from viajes.dominio.puertos import FuenteVuelos
from viajes.fuentes.base import FuenteProtegida
from viajes.motor.matriz import ResultadoMatriz, ejecutar_matriz, generar_pares
from viajes.visas.evaluador import Evaluador

SEG_POR_PETICION = 3.0  # medido a ojo con fast-flights; solo para el aviso de tiempo


@dataclass
class Busqueda:
    resultado: ResultadoMatriz
    consultas_red: int
    desde_cache: int
    descartados_por_visa: int = 0


def total_consultas(s: SolicitudMatriz) -> int:
    return min(s.max_consultas, len(generar_pares(s)) * len(s.origenes) * len(s.destinos))


def estimar_segundos(s: SolicitudMatriz, pausa: tuple[float, float]) -> int:
    """Peor caso: nada en caché."""
    return round(total_consultas(s) * (SEG_POR_PETICION + sum(pausa) / 2))


def buscar_matriz(s: SolicitudMatriz, fuente: FuenteVuelos, repo: RepoSQLite, *,
                  usar_cache: bool = True, pausa: tuple[float, float] = (2.0, 4.0),
                  evaluador: Evaluador | None = None, incluir_con_visa: bool = False,
                  al_avanzar: Callable[[], None] | None = None) -> Busqueda:
    protegida = FuenteProtegida(fuente, repo, usar_cache=usar_cache, pausa=pausa)
    descartados = 0

    def buscar(c):
        nonlocal descartados
        if evaluador and not incluir_con_visa:
            # Google devuelve ~12 opciones: sin el filtro, las que exigen visa ocupan los cupos baratos
            c = c.model_copy(update={"conexiones": evaluador.hubs(c.origen, c.destino)})
        try:
            vuelos = protegida.buscar(c)
        finally:
            if al_avanzar:
                al_avanzar()
        if evaluador is None:
            return vuelos
        viables = []
        for v in vuelos:
            m = evaluador.transito(v)
            v.migracion, v.notas_migracion = m.estado, m.notas
            if m.estado == "requiere_visa" and not incluir_con_visa:
                descartados += 1
            else:
                viables.append(v)
        # el motor solo ve lo viable: así el refinado busca alrededor de opciones que sí puedes tomar
        return viables

    resultado = ejecutar_matriz(s, buscar)
    return Busqueda(resultado, protegida.consultas_red, protegida.desde_cache, descartados)
