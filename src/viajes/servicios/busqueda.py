"""Caso de uso: matriz de fechas. Une el motor (puro) con la fuente protegida y el repositorio."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta

from viajes.almacen.sqlite_repo import RepoSQLite
from viajes.dominio.modelos import SolicitudEscalas, SolicitudMatriz, Vuelo
from viajes.dominio.puertos import FuentePrecios, FuenteVuelos
from viajes.fuentes.base import FuenteProtegida
from viajes.motor.escalas import Combinacion, ResultadoEscalas, ejecutar_escalas, ordenar_hubs
from viajes.motor.estrategias import ResultadoEstrategias, ejecutar_estrategias
from viajes.motor.matriz import ResultadoMatriz, ejecutar_matriz, generar_pares
from viajes.visas.evaluador import Evaluador, cargar_hubs, cargar_paises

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


def _calendario(
    protegida: FuenteProtegida, usar: bool, s: SolicitudMatriz, evaluador, incluir_con_visa: bool
):
    """El calendario de la fuente (p. ej. SerpApi), protegido como sus búsquedas; None si no tiene o si
    la búsqueda filtra escalas: el de SerpApi ignora exclude_conns (verificado el 29-dic-2026) y
    ordenaría las fechas por rutas que el viajero no puede tomar (BOG→NRT: 10 % peor que sin él)."""
    filtra = (
        evaluador is not None
        and not incluir_con_visa
        and any(set(cargar_hubs()) - set(evaluador.hubs(o, d)) for o in s.origenes for d in s.destinos)
    )
    return protegida.calendario if usar and not filtra and hasattr(protegida.fuente, "calendario") else None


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
    usar_calendario: bool = True,
) -> Busqueda:
    protegida = FuenteProtegida(fuente, repo, usar_cache=usar_cache, pausa=pausa)
    buscar, descartados = _filtrada(protegida, evaluador, incluir_con_visa, al_avanzar)
    cal = _calendario(protegida, usar_calendario, s, evaluador, incluir_con_visa)
    resultado = ejecutar_matriz(s, buscar, cal)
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
    viables, con_visa = _hubs_viables(s.hubs, evaluador, incluir_con_visa)
    s = s.model_copy(update={"hubs": viables})
    protegida = FuenteProtegida(fuente, repo, usar_cache=usar_cache, pausa=pausa)
    buscar, descartados = _filtrada(protegida, evaluador, incluir_con_visa, al_avanzar)
    resultado = ejecutar_escalas(s, buscar)
    return BusquedaEscalas(
        resultado, protegida.consultas_red, protegida.desde_cache, descartados[0], con_visa
    )


@dataclass
class BusquedaEstrategias:
    resultado: ResultadoEstrategias
    consultas_red: int
    desde_cache: int
    descartados_por_visa: int
    hubs_con_visa: list[str]


def buscar_estrategias(
    s: SolicitudEscalas,
    regreso_desde: list[str],
    fuente: FuenteVuelos,
    repo: RepoSQLite,
    *,
    usar_cache: bool = True,
    pausa: tuple[float, float] = (2.0, 4.0),
    evaluador: Evaluador | None = None,
    incluir_con_visa: bool = False,
    al_avanzar: Callable[[], None] | None = None,
) -> BusquedaEstrategias:
    """Ida y vuelta, dos sencillos, open-jaw y stopovers para unas fechas fijas (ver motor/estrategias)."""
    viables, con_visa = _hubs_viables(s.hubs, evaluador, incluir_con_visa)
    s = s.model_copy(update={"hubs": viables})
    protegida = FuenteProtegida(fuente, repo, usar_cache=usar_cache, pausa=pausa)
    buscar, descartados = _filtrada(protegida, evaluador, incluir_con_visa, al_avanzar)
    resultado = ejecutar_estrategias(s, regreso_desde, buscar)
    return BusquedaEstrategias(
        resultado, protegida.consultas_red, protegida.desde_cache, descartados[0], con_visa
    )


def _hubs_viables(hubs: list[str], evaluador: Evaluador | None, incluir_con_visa: bool):
    """Un stopover es entrar al país: se omiten los hubs cuya `entrada` exige visa."""
    if evaluador is None or incluir_con_visa:
        return hubs, []
    con_visa = [h for h in hubs if evaluador.destino(h).estado == "requiere_visa"]
    return [h for h in hubs if h not in con_visa], con_visa


@dataclass
class BusquedaMejor:
    directos: list[Vuelo]  # top de la matriz
    stopovers: list[Combinacion]  # la mejor por (hub, fechas), de todas las fechas probadas
    consultas_red: int
    desde_cache: int
    descartados_por_visa: int
    hubs_con_visa: list[str]
    detenido_por: str | None = None
    motivo: str | None = None
    prefiltro: list[str] = field(default_factory=list)  # qué hizo el prefiltro en cada par de fechas


def _mejor_por_lista(matriz, evaluador: Evaluador) -> list[Vuelo]:
    """La más barata de cada (ruta, fechas) en cada lista de visa: una vía EE. UU. no tapa la de Madrid."""
    mejores, vistas = [], set()
    for v in matriz.todos:  # ya ordenados por precio
        lista = evaluador.categoria(v.origen, v.destino, [t.destino for t in v.ida[:-1]])
        if (clave := (v.origen, v.destino, v.fecha_ida, v.fecha_regreso, lista)) not in vistas:
            vistas.add(clave)
            mejores.append(v)
    return mejores


def buscar_mejor(
    s: SolicitudMatriz,
    hubs: list[str],
    dias_hub: list[int],
    fuente: FuenteVuelos,
    repo: RepoSQLite,
    *,
    top_fechas: int = 2,
    top_hubs: int = 3,
    usar_cache: bool = True,
    pausa: tuple[float, float] = (6.0, 10.0),
    evaluador: Evaluador | None = None,
    incluir_con_visa: bool = False,
    al_avanzar: Callable[[], None] | None = None,
    precios: FuentePrecios | None = None,
    hubs_google: int = 4,
    usar_calendario: bool = True,
) -> BusquedaMejor:
    """Etapa 1: matriz directa (40 % del presupuesto) para hallar las fechas baratas.
    Etapa 2: stopovers en los `top_fechas` mejores pares de fechas con el resto, repartido.
    Una sola fuente protegida: la caché y el cortacircuito valen para las dos etapas.
    Con `precios` (Travelpayouts), los hubs se ordenan gratis por precio orientativo y Google
    solo confirma los `hubs_google` mejores.
    """
    protegida = FuenteProtegida(fuente, repo, usar_cache=usar_cache, pausa=pausa)
    buscar, descartados = _filtrada(protegida, evaluador, incluir_con_visa, al_avanzar)
    viables, con_visa = _hubs_viables(hubs, evaluador, incluir_con_visa)

    total = s.max_consultas
    matriz = ejecutar_matriz(
        s.model_copy(update={"max_consultas": max(1, total * 2 // 5)}),
        buscar,
        _calendario(protegida, usar_calendario, s, evaluador, incluir_con_visa),
    )
    usadas, stopovers = matriz.consultas, []
    detenido_por, motivo = matriz.detenido_por, matriz.motivo
    # el tiquete 1 regresa hasta max(dias_hub) días después: que no pase de la última fecha pedida
    margen = timedelta(days=max(dias_hub, default=0))
    fechas, vistos = [], set()
    for v in matriz.todos:  # por precio; un vuelo por par de fechas
        par = (v.origen, v.destino, v.fecha_ida, v.fecha_regreso)
        if par not in vistos and v.fecha_regreso + margen <= s.fecha_hasta and len(fechas) < top_fechas:
            vistos.add(par)
            fechas.append(v)
    paises, memo, prefiltro = cargar_paises(), {}, []

    def minimo(o, d, mes):
        if (o, d, mes) not in memo:
            memo[o, d, mes] = precios.minimo(o, d, mes)
        return memo[o, d, mes]

    for i, v in enumerate(fechas):
        if detenido_por or usadas >= total:
            break
        extremos = {paises.get(v.origen), paises.get(v.destino)}
        hubs_fecha = [h for h in viables if paises.get(h) not in extremos]
        if precios:
            mes = f"{v.fecha_ida:%Y-%m}"
            try:
                t1 = {h: minimo(v.origen, h, mes) for h in hubs_fecha}
                t2 = {h: minimo(h, v.destino, mes) for h in hubs_fecha}
                ordenados = ordenar_hubs(hubs_fecha, t1, t2)
                prefiltro.append(
                    f"{v.origen} {v.fecha_ida}: Travelpayouts ordenó {len(ordenados)} hubs; "
                    f"Google confirma {', '.join(ordenados[:hubs_google])}"
                )
                hubs_fecha = ordenados[:hubs_google]
            except Exception as e:  # el prefiltro es opcional: si falla se sigue solo con Google
                prefiltro.append(
                    f"{v.origen} {v.fecha_ida}: prefiltro no disponible ({e!r:.80}); solo Google"
                )
        cupo = (total - usadas) // (len(fechas) - i)  # lo que sobre de un par pasa al siguiente
        se = SolicitudEscalas(
            origen=v.origen,
            destino=v.destino,
            ida=v.fecha_ida,
            regreso=v.fecha_regreso,
            hubs=hubs_fecha,
            dias=dias_hub,
            top_hubs=top_hubs,
            max_consultas=max(1, cupo),
            adultos=s.adultos,
            cabina=s.cabina,
            maletas_bodega=s.maletas_bodega,
            moneda=s.moneda,
        )
        r = ejecutar_escalas(se, buscar)
        usadas += r.consultas
        stopovers += r.combinaciones
        detenido_por, motivo = r.detenido_por, r.motivo
    stopovers.sort(key=lambda c: c.precio)
    return BusquedaMejor(
        _mejor_por_lista(matriz, evaluador) if evaluador else matriz.top,
        stopovers,
        protegida.consultas_red,
        protegida.desde_cache,
        descartados[0],
        con_visa,
        detenido_por,
        motivo,
        prefiltro,
    )
