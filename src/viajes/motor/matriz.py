"""Matriz de fechas: prueba combinaciones (ida, regreso) y devuelve las más baratas.

Si las combinaciones superan `max_consultas`, gasta 2/3 del presupuesto en una
rejilla gruesa y el resto refinando alrededor de las 3 opciones más baratas.
Con un calendario de precios (1 consulta por ruta y duración), la rejilla gruesa son
las fechas más baratas del calendario en vez de un muestreo por pasos.
"""

import math
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from itertools import zip_longest

from viajes.dominio.errores import FuenteBloqueada
from viajes.dominio.modelos import ConsultaCalendario, ConsultaVuelo, SolicitudMatriz, Vuelo

Par = tuple[date, date]
Buscar = Callable[[ConsultaVuelo], list[Vuelo]]
Calendario = Callable[[ConsultaCalendario], dict[date, Decimal]]


@dataclass
class ResultadoMatriz:
    top: list[Vuelo]
    consultas: int
    detenido_por: str | None = None  # "bloqueo" o None
    motivo: str | None = None
    todos: list[Vuelo] = field(default_factory=list)


def generar_pares(s: SolicitudMatriz) -> list[Par]:
    pares = []
    ida = s.fecha_desde
    while ida <= s.fecha_hasta:
        for dias in s.duraciones:
            regreso = ida + timedelta(days=dias)
            if regreso <= s.fecha_hasta:
                pares.append((ida, regreso))
        ida += timedelta(days=1)
    return pares


def seleccionar_pares[T](pares: list[T], max_consultas: int) -> list[T]:
    """Muestreo uniforme: todos si caben; si no, uno de cada `paso`."""
    if len(pares) <= max_consultas:
        return list(pares)
    paso = math.ceil(len(pares) / max_consultas)
    return pares[::paso][:max_consultas]


def _vecinos(ruta: tuple[str, str], par: Par) -> list[tuple[str, str, date, date]]:
    ida, regreso = par
    dias = (regreso - ida).days
    salida = []
    for d_ida in (-1, 1, -2, 2):
        nueva = ida + timedelta(days=d_ida)
        salida.append((*ruta, nueva, nueva + timedelta(days=dias)))
    for d_dur in (-1, 1):
        salida.append((*ruta, ida, regreso + timedelta(days=d_dur)))
    return salida


def _por_calendario(s: SolicitudMatriz, candidatos: list[tuple], calendario: Calendario) -> list[tuple]:
    """Candidatos con precio en el calendario, de más barato a más caro, alternando ruta y duración
    para no dejar ninguna sin probar; luego los que el calendario no trajo."""
    precios = {}
    for o in s.origenes:
        for d in s.destinos:
            for dias in s.duraciones:
                hasta = s.fecha_hasta - timedelta(days=dias)
                if hasta >= s.fecha_desde:
                    cal = ConsultaCalendario(
                        origen=o,
                        destino=d,
                        desde=s.fecha_desde,
                        hasta=hasta,
                        dias=dias,
                        adultos=s.adultos,
                        cabina=s.cabina,
                        moneda=s.moneda,
                    )
                    for ida, precio in calendario(cal).items():
                        precios[o, d, ida, ida + timedelta(days=dias)] = precio
    grupos = defaultdict(list)
    for c in sorted((c for c in candidatos if c in precios), key=precios.__getitem__):
        grupos[c[0], c[1], (c[3] - c[2]).days].append(c)
    ordenados = [c for fila in zip_longest(*grupos.values()) for c in fila if c]
    return ordenados + [c for c in candidatos if c not in precios]


def ejecutar_matriz(
    s: SolicitudMatriz, buscar: Buscar, calendario: Calendario | None = None
) -> ResultadoMatriz:
    pares = generar_pares(s)
    validos = set(pares)
    # por duración y luego fecha: el muestreo por paso cubre cada duración en proporción (intercalados,
    # un paso múltiplo del número de duraciones caía siempre en la misma)
    candidatos = sorted(
        ((o, d, ida, reg) for o in s.origenes for d in s.destinos for ida, reg in pares),
        key=lambda c: (c[0], c[1], (c[3] - c[2]).days, c[2]),
    )
    rutas = len(s.origenes) * len(s.destinos) * len(s.duraciones)
    # el calendario sale a cuenta solo si no caben todas y cuesta a lo sumo un tercio del presupuesto
    usar_calendario = (
        calendario is not None and len(candidatos) > s.max_consultas and rutas <= s.max_consultas // 3
    )
    presupuesto = s.max_consultas - (rutas if usar_calendario else 0)

    hechos: set[tuple] = set()
    vuelos: list[Vuelo] = []
    mejor_por_candidato: dict[tuple, float] = {}

    def consultar(cand) -> None:
        o, d, ida, reg = cand
        hechos.add(cand)
        encontrados = buscar(s.consulta(o, d, ida, reg))
        for v in encontrados:
            v.fecha_regreso = v.fecha_regreso or reg
        vuelos.extend(encontrados)
        if encontrados:
            mejor_por_candidato[cand] = float(min(v.precio for v in encontrados))

    gastadas = 0
    try:
        if len(candidatos) <= s.max_consultas:
            gruesa = candidatos
        elif usar_calendario:
            gastadas = rutas  # se cuentan aunque luego algo se bloquee
            gruesa = _por_calendario(s, candidatos, calendario)[: max(1, presupuesto * 2 // 3)]
        else:
            gruesa = seleccionar_pares(candidatos, max(1, s.max_consultas * 2 // 3))
        for cand in gruesa:
            consultar(cand)
        # refinado: vecinos de las 3 mejores, mientras quede presupuesto
        while len(hechos) < presupuesto:
            mejores = sorted(mejor_por_candidato, key=mejor_por_candidato.get)[:3]
            pendientes = [
                v
                for c in mejores
                for v in _vecinos((c[0], c[1]), (c[2], c[3]))
                if v not in hechos and (v[2], v[3]) in validos
            ]
            if not pendientes:
                break
            consultar(pendientes[0])
    except FuenteBloqueada as e:
        return _resultado(s, vuelos, len(hechos) + gastadas, "bloqueo", e.motivo)

    return _resultado(s, vuelos, len(hechos) + gastadas)


def _resultado(s, vuelos, consultas, detenido_por=None, motivo=None) -> ResultadoMatriz:
    ordenados = sorted(vuelos, key=lambda v: (v.precio, v.duracion_min, v.escalas))
    # el top compara combinaciones de fechas: solo la mejor opción de cada (ruta, ida, regreso)
    mejores, vistas = [], set()
    for v in ordenados:
        clave = (v.origen, v.destino, v.fecha_ida, v.fecha_regreso)
        if clave not in vistas:
            vistas.add(clave)
            mejores.append(v)
    return ResultadoMatriz(
        top=mejores[: s.top], consultas=consultas, detenido_por=detenido_por, motivo=motivo, todos=ordenados
    )
