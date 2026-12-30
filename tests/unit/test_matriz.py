from datetime import date, datetime, timedelta
from decimal import Decimal

from viajes.dominio.errores import FuenteBloqueada
from viajes.dominio.modelos import ConsultaVuelo, SolicitudMatriz, Tramo, Vuelo
from viajes.motor.matriz import ejecutar_matriz, generar_pares, seleccionar_pares


def solicitud(**cambios) -> SolicitudMatriz:
    datos = dict(
        origenes=["CLO"],
        destinos=["NRT"],
        fecha_desde=date(2027, 3, 1),
        fecha_hasta=date(2027, 3, 31),
        duraciones=[10, 11, 12, 13, 14],
        max_consultas=60,
    )
    datos.update(cambios)
    return SolicitudMatriz(**datos)


def vuelo(c: ConsultaVuelo, precio: int) -> Vuelo:
    salida = datetime.combine(c.fecha_ida, datetime.min.time())
    return Vuelo(
        aerolineas=["X"],
        precio=Decimal(precio),
        moneda="COP",
        ida=[
            Tramo(
                origen=c.origen,
                destino=c.destino,
                salida=salida,
                llegada=salida,
                aerolinea="X",
                duracion_min=60,
            )
        ],
        escalas=0,
        duracion_min=60,
        url_reserva="https://example.test",
        fuente="falsa",
        consultado_en=datetime(2026, 12, 21),
        fecha_regreso=c.fecha_regreso,
    )


def test_generar_pares_respeta_rango_y_duracion():
    pares = generar_pares(
        solicitud(fecha_desde=date(2027, 3, 1), fecha_hasta=date(2027, 3, 12), duraciones=[10, 11])
    )
    # el regreso nunca pasa de fecha_hasta
    assert pares == [
        (date(2027, 3, 1), date(2027, 3, 11)),
        (date(2027, 3, 1), date(2027, 3, 12)),
        (date(2027, 3, 2), date(2027, 3, 12)),
    ]


def test_seleccionar_pares_devuelve_todos_si_caben():
    pares = generar_pares(solicitud(fecha_hasta=date(2027, 3, 12), duraciones=[10, 11]))
    assert seleccionar_pares(pares, max_consultas=10) == pares


def test_seleccionar_pares_muestrea_rejilla_gruesa_sin_pasar_el_limite():
    pares = generar_pares(solicitud())  # 30 días x 5 duraciones ≈ 115 pares
    elegidos = seleccionar_pares(pares, max_consultas=20)
    assert 0 < len(elegidos) <= 20
    assert len({ida for ida, _ in elegidos}) > 3  # cubre varias fechas, no solo el inicio


def test_matriz_devuelve_top_ordenado_por_precio():
    precios = {date(2027, 3, d): 1000 + d for d in range(1, 32)}

    def buscar(c):
        return [vuelo(c, precios[c.fecha_ida])]

    r = ejecutar_matriz(solicitud(max_consultas=500, top=3), buscar)
    assert [v.precio for v in r.top] == [1001, 1001, 1001]  # las 3 duraciones más baratas salen el 1-mar
    assert r.top[0].fecha_ida == date(2027, 3, 1)
    assert r.consultas == len(generar_pares(solicitud()))
    assert r.detenido_por is None


def test_matriz_refina_alrededor_de_la_fecha_mas_barata():
    # elegimos una fecha barata que la rejilla gruesa (2/3 del presupuesto) no visita;
    # los precios bajan hacia ella, así que solo el refinado puede encontrarla
    pares = generar_pares(solicitud())
    idas_gruesa = {ida for ida, _ in seleccionar_pares(pares, 20)}
    barata = next(date(2027, 3, d) for d in range(3, 25) if date(2027, 3, d) not in idas_gruesa)

    def buscar(c):
        dist = abs((c.fecha_ida - barata).days)
        return [vuelo(c, 500 if dist == 0 else 2000 - 50 * (10 - min(dist, 10)))]

    r = ejecutar_matriz(solicitud(max_consultas=30, top=1), buscar)
    assert r.consultas <= 30
    assert r.top[0].fecha_ida == barata


def test_matriz_se_detiene_ante_bloqueo_y_devuelve_parciales():
    llamadas = []

    def buscar(c):
        llamadas.append(c)
        if len(llamadas) == 3:
            raise FuenteBloqueada("google_flights", "CAPTCHA")
        return [vuelo(c, 1000)]

    r = ejecutar_matriz(solicitud(max_consultas=20), buscar)
    assert len(llamadas) == 3  # no siguió después del bloqueo
    assert r.detenido_por == "bloqueo"
    assert len(r.top) == 2


def test_matriz_combina_origenes_y_destinos():
    vistos = set()

    def buscar(c):
        vistos.add((c.origen, c.destino))
        return []

    ejecutar_matriz(solicitud(origenes=["CLO", "BOG"], destinos=["NRT"], max_consultas=10), buscar)
    assert vistos == {("CLO", "NRT"), ("BOG", "NRT")}


def test_top_muestra_una_opcion_por_combinacion_de_fechas():
    def buscar(c):  # cada consulta trae 3 itinerarios; solo el más barato debe competir
        base = 10_000 + 10 * c.fecha_ida.day  # las variantes (+1, +2) son más baratas que el día siguiente
        return [vuelo(c, base), vuelo(c, base + 1), vuelo(c, base + 2)]

    r = ejecutar_matriz(solicitud(duraciones=[10], max_consultas=500, top=5), buscar)
    combinaciones = [(v.fecha_ida, v.fecha_regreso) for v in r.top]
    assert len(set(combinaciones)) == 5


def test_duraciones_sueltas_solo_generan_esas():
    pares = generar_pares(
        solicitud(fecha_desde=date(2027, 11, 1), fecha_hasta=date(2028, 1, 10), duraciones=[15, 20, 30])
    )
    assert {(r - i).days for i, r in pares} == {15, 20, 30}
    assert max(r for _, r in pares) <= date(2028, 1, 10)


def test_rejilla_gruesa_cubre_todas_las_duraciones_aunque_el_paso_sea_multiplo():
    # 100 pares intercalados 15/20/30 y paso 9: el muestreo por posición solo veía los de 15 días
    s = solicitud(
        fecha_desde=date(2027, 10, 1),
        fecha_hasta=date(2027, 11, 24),
        duraciones=[15, 20, 30],
        max_consultas=19,
    )
    pedidas = []

    def buscar(c):
        pedidas.append((c.fecha_regreso - c.fecha_ida).days)
        return [vuelo(c, 1000)]

    ejecutar_matriz(s, buscar)
    assert {15, 20, 30} <= set(pedidas)


def test_con_calendario_confirma_primero_lo_mas_barato_de_cada_duracion():
    # sintético: el calendario marca baratas dos fechas; se confirman antes que el resto
    baratas = {10: date(2027, 3, 7), 14: date(2027, 3, 9)}
    pedidos, hechas = [], []

    def calendario(c):
        pedidos.append(c)
        idas = [c.desde + timedelta(days=i) for i in range((c.hasta - c.desde).days + 1)]
        return {ida: Decimal(900 if baratas.get(c.dias) == ida else 2000) for ida in idas}

    def buscar(c):
        hechas.append((c.fecha_ida, (c.fecha_regreso - c.fecha_ida).days))
        return [vuelo(c, 1000)]

    r = ejecutar_matriz(solicitud(max_consultas=30), buscar, calendario)
    fin = date(2027, 3, 31)
    assert [(c.dias, c.desde, c.hasta) for c in pedidos] == [
        (d, date(2027, 3, 1), fin - timedelta(days=d)) for d in (10, 11, 12, 13, 14)
    ]
    assert hechas[:2] == [(baratas[10], 10), (baratas[14], 14)]
    assert r.consultas == len(hechas) + 5 <= 30  # el calendario también gasta presupuesto


def test_calendario_no_se_usa_si_caben_todas_las_fechas_o_no_sale_a_cuenta():
    pedidos = []

    def calendario(c):
        pedidos.append(c)
        return {}

    def buscar(c):
        return [vuelo(c, 1000)]

    ejecutar_matriz(solicitud(fecha_hasta=date(2027, 3, 15), duraciones=[10]), buscar, calendario)
    ejecutar_matriz(solicitud(max_consultas=12), buscar, calendario)  # 5 calendarios > 12 // 3
    assert not pedidos


def test_bloqueo_en_el_calendario_detiene_la_matriz():
    def calendario(c):
        raise FuenteBloqueada("serpapi", "Your account has run out of searches.")

    hechas = []
    r = ejecutar_matriz(solicitud(max_consultas=30), lambda c: hechas.append(c) or [], calendario)
    assert r.detenido_por == "bloqueo"
    assert not hechas
