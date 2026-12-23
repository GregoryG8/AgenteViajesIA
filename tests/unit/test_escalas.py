from datetime import date, datetime, time, timedelta
from decimal import Decimal

from viajes.dominio.errores import FuenteBloqueada
from viajes.dominio.modelos import SolicitudEscalas, Tramo, Vuelo
from viajes.motor.escalas import ejecutar_escalas

IDA, REGRESO = date(2027, 3, 7), date(2027, 3, 22)


def solicitud(**kw):
    base = dict(
        origen="BOG",
        destino="NRT",
        ida=IDA,
        regreso=REGRESO,
        hubs=["MAD", "IST"],
        dias=[1, 2, 3],
        top_hubs=1,
        max_consultas=50,
    )
    return SolicitudEscalas(**(base | kw))


def vuelo(c, precio, sale=time(8), llega_dias=0, llega=time(20)):
    salida = datetime.combine(c.fecha_ida, sale)
    llegada = datetime.combine(c.fecha_ida + timedelta(days=llega_dias), llega)
    return Vuelo(
        aerolineas=["X"],
        precio=Decimal(precio),
        moneda="COP",
        ida=[Tramo(origen=c.origen, destino=c.destino, salida=salida, llegada=llegada, duracion_min=600)],
        escalas=0,
        duracion_min=600,
        url_reserva="u",
        fuente="f",
        consultado_en=salida,
    )


def test_combina_los_dias_mas_baratos_de_cada_tiquete_y_compara_con_el_directo():
    def buscar(c):
        if (c.origen, c.destino) == ("BOG", "NRT"):
            return [vuelo(c, 9_000_000)]
        if c.destino == "MAD":  # tiquete 1: más barato si vuelves 3 días después
            return [vuelo(c, 3_000_000 - (c.fecha_regreso - REGRESO).days * 100_000)]
        if c.origen == "MAD":  # tiquete 2: más barato si sales de Madrid 1 día después
            return [vuelo(c, 4_000_000 + (c.fecha_ida - IDA).days * 100_000)]
        return [vuelo(c, 8_000_000)]

    r = ejecutar_escalas(solicitud(), buscar)
    mejor = r.combinaciones[0]
    assert (mejor.hub, mejor.dias_ida, mejor.dias_regreso) == ("MAD", 1, 3)
    assert mejor.precio == 2_700_000 + 4_100_000
    assert r.directo.precio == 9_000_000


def test_descarta_combinaciones_sin_tiempo_real_en_el_hub():
    # el tiquete 1 llega a Madrid al día siguiente a las 10:00 y el 2 sale ese día a las 08:00
    def buscar(c):
        if c.destino == "MAD":
            return [vuelo(c, 1_000_000, llega_dias=1, llega=time(10))]
        if c.origen == "MAD":
            return [vuelo(c, 1_000_000, sale=time(8))]
        return []

    r = ejecutar_escalas(solicitud(hubs=["MAD"], dias=[1, 2]), buscar)
    assert r.combinaciones[0].dias_ida == 2
    assert r.combinaciones[0].horas_en_hub_ida == 22


def test_solo_amplia_los_dias_en_los_mejores_hubs_y_respeta_el_presupuesto():
    pedidas = []

    def buscar(c):
        pedidas.append(c)
        return [vuelo(c, 1_000_000 if "MAD" in (c.origen, c.destino) else 5_000_000)]

    r = ejecutar_escalas(solicitud(), buscar)
    # 1 directo + 2 hubs x 2 tiquetes con el día del medio + MAD con los otros 2 días
    assert r.consultas == len(pedidas) == 1 + 4 + 4
    assert not any(c.fecha_ida == IDA + timedelta(days=1) for c in pedidas if c.origen == "IST")
    assert ejecutar_escalas(solicitud(max_consultas=4), buscar).consultas <= 4


def test_bloqueo_devuelve_lo_que_haya():
    n = 0

    def buscar(c):
        nonlocal n
        n += 1
        if n > 3:
            raise FuenteBloqueada("f", "CAPTCHA")
        return [vuelo(c, 1_000_000)]

    r = ejecutar_escalas(solicitud(), buscar)
    assert r.detenido_por == "bloqueo"
    assert [c.hub for c in r.combinaciones] == ["MAD"]


def test_ordenar_hubs_por_precio_estimado_de_los_dos_tiquetes():
    from viajes.motor.escalas import ordenar_hubs

    t1 = {"MAD": Decimal(3), "IST": Decimal(5), "CDG": None, "DOH": Decimal(1)}
    t2 = {"MAD": Decimal(3), "IST": Decimal(2), "CDG": Decimal(1), "DOH": None}
    # primero los que tienen ambos datos (MAD 6, IST 7); CDG solo tiene el 2; DOH, sin el 2, al final
    assert ordenar_hubs(["DOH", "CDG", "IST", "MAD"], t1, t2) == ["MAD", "IST", "CDG", "DOH"]
