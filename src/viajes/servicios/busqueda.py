"""Caso de uso: matriz de fechas. Une el motor (puro) con la fuente protegida y el repositorio."""

from collections.abc import Callable
from dataclasses import dataclass

from viajes.almacen.sqlite_repo import RepoSQLite
from viajes.dominio.modelos import SolicitudEscalas, SolicitudMatriz
from viajes.dominio.puertos import FuenteVuelos
from viajes.fuentes.base import FuenteProtegida
from viajes.motor.escalas import ResultadoEscalas, ejecutar_escalas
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


def _filtrada(
    protegida: FuenteProtegida,
    evaluador: Evaluador | None,
    incluir_con_visa: bool,
    al_avanzar: Callable[[], None] | None,
):
    """Envuelve la fuente: pide solo escalas viables y descarta las que exigen visa de tránsito."""
    descartados = [0]

    def buscar(c):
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
                descartados[0] += 1
            else:
                viables.append(v)
        # el motor solo ve lo viable: así el refinado busca alrededor de opciones que sí puedes tomar
        return viables

    return buscar, descartados


def buscar_matriz(
    s: SolicitudMatriz,
    fuente: FuenteVuelos,
    repo: RepoSQLite,
    *,
    usar_cache: bool = True,
    pausa: tuple[float, float] = (2.0, 4.0),
    evaluador: Evaluador | None = None,
    incluir_con_visa: bool = False,
    al_avanzar: Callable[[], None] | None = None,
) -> Busqueda:
    protegida = FuenteProtegida(fuente, repo, usar_cache=usar_cache, pausa=pausa)
    buscar, descartados = _filtrada(protegida, evaluador, incluir_con_visa, al_avanzar)
    resultado = ejecutar_matriz(s, buscar)
    return Busqueda(resultado, protegida.consultas_red, protegida.desde_cache, descartados[0])


@dataclass
class BusquedaEscalas:
    resultado: ResultadoEscalas
    consultas_red: int
    desde_cache: int
    descartados_por_visa: int
    hubs_con_visa: list[str]  # hubs omitidos: el stopover exige entrar al país


def buscar_escalas(
    s: SolicitudEscalas,
    fuente: FuenteVuelos,
    repo: RepoSQLite,
    *,
    usar_cache: bool = True,
    pausa: tuple[float, float] = (2.0, 4.0),
    evaluador: Evaluador | None = None,
    incluir_con_visa: bool = False,
    al_avanzar: Callable[[], None] | None = None,
) -> BusquedaEscalas:
    con_visa = []
    if evaluador and not incluir_con_visa:
        con_visa = [h for h in s.hubs if evaluador.destino(h).estado == "requiere_visa"]
        s = s.model_copy(update={"hubs": [h for h in s.hubs if h not in con_visa]})
    protegida = FuenteProtegida(fuente, repo, usar_cache=usar_cache, pausa=pausa)
    buscar, descartados = _filtrada(protegida, evaluador, incluir_con_visa, al_avanzar)
    resultado = ejecutar_escalas(s, buscar)
    return BusquedaEscalas(
        resultado, protegida.consultas_red, protegida.desde_cache, descartados[0], con_visa
    )
