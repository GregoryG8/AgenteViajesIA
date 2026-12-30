from datetime import date, datetime, time, timedelta
from decimal import Decimal

from viajes.dominio.errores import FuenteBloqueada
from viajes.dominio.modelos import TIQUETES_SEPARADOS, OpcionViaje, SolicitudEscalas, Tramo, Vuelo
from viajes.motor.estrategias import ejecutar_estrategias

S = SolicitudEscalas(
    origen="BOG",
    destino="NRT",
    ida=date(2027, 10, 17),
    regreso=date(2027, 11, 16),
    hubs=["MAD"],
    dias=[2],
    top_hubs=1,
    max_consultas=20,
)
IDA_Y_VUELTA = {("BOG", "NRT"): 6_000_000, ("BOG", "MAD"): 2_000_000, ("MAD", "NRT"): 3_600_000}
SENCILLOS = {("BOG", "NRT"): 2_500_000, ("NRT", "BOG"): 3_000_000, ("KIX", "BOG"): 2_800_000}


def vuelo(puntos, salida, precio, regreso=None) -> Vuelo:
    tramos = [
        Tramo(origen=a, destino=b, salida=salida, llegada=salida + timedelta(hours=12), duracion_min=720)
        for a, b in zip(puntos, puntos[1:], strict=False)
    ]
    return Vuelo(
        aerolineas=["X"],
        precio=Decimal(precio),
        moneda="COP",
        ida=tramos,
        fecha_regreso=regreso,
        escalas=len(tramos) - 1,
        duracion_min=720,
        url_reserva="https://x.test",
        fuente="falsa",
        consultado_en=datetime(2026, 12, 30),
    )


def fuente(bloquear_en=None):
    llamadas = []

    def buscar(c):
        llamadas.append(c)
        if bloquear_en and len(llamadas) >= bloquear_en:
            raise FuenteBloqueada("falsa", "CAPTCHA")
        if c.regreso_desde:  # open-jaw de un solo tiquete
            precio = 5_200_000
        elif c.fecha_regreso is None:
            precio = SENCILLOS[(c.origen, c.destino)]
        else:
            precio = IDA_Y_VUELTA[(c.origen, c.destino)]
        salida = datetime.combine(c.fecha_ida, time(8))
        return [vuelo([c.origen, c.destino], salida, precio)]

    return buscar, llamadas


def test_compara_cada_estrategia_contra_la_ida_y_vuelta():
    buscar, llamadas = fuente()
    r = ejecutar_estrategias(S, ["KIX"], buscar)
    assert [(o.estrategia, o.regreso_desde or o.hub, int(o.precio)) for o in r.opciones] == [
        ("open_jaw", "KIX", 5_200_000),
        ("dos_sencillos", "KIX", 5_300_000),
        ("dos_sencillos", None, 5_500_000),
        ("stopover", "MAD", 5_600_000),
        ("ida_vuelta", None, 6_000_000),
    ]
    assert r.consultas == len(llamadas) == 8 and r.detenido_por is None
    ida_sencilla = [c for c in llamadas if c.fecha_regreso is None and c.origen == "BOG"]
    assert len(ida_sencilla) == 1  # la ida sencilla se comparte entre los dos regresos


def test_ninguna_opcion_con_riesgo_sale_sin_advertencias():
    buscar, _ = fuente()
    for o in ejecutar_estrategias(S, ["KIX"], buscar).opciones:
        if o.estrategia == "stopover":
            assert set(TIQUETES_SEPARADOS) <= set(o.advertencias)
        if o.regreso_desde:
            assert any("NRT" in a and "KIX" in a for a in o.advertencias), o.advertencias
        if o.estrategia == "ida_vuelta":
            assert o.advertencias == []


def test_respeta_el_presupuesto_y_para_ante_un_bloqueo():
    buscar, llamadas = fuente()
    r = ejecutar_estrategias(S.model_copy(update={"max_consultas": 3}), ["KIX"], buscar)
    assert len(llamadas) == 3 and {o.estrategia for o in r.opciones} == {"ida_vuelta", "dos_sencillos"}
    buscar, _ = fuente(bloquear_en=2)
    r = ejecutar_estrategias(S, ["KIX"], buscar)
    assert [o.estrategia for o in r.opciones] == ["ida_vuelta"] and r.detenido_por == "bloqueo"


def test_cambiar_de_aeropuerto_en_la_escala_es_autotransbordo_con_advertencia():
    salida = datetime(2027, 10, 17, 8)
    v = vuelo(["BOG", "LGW"], salida, 5_000_000)
    v = v.model_copy(update={"ida": [*v.ida, *vuelo(["LHR", "NRT"], salida, 0).ida]})
    v = Vuelo.model_validate(v.model_dump())  # como llega de la fuente o de la caché
    assert v.autotransbordo and any("LGW→LHR" in a for a in v.advertencias)
    assert not vuelo(["BOG", "MAD", "NRT"], salida, 1).autotransbordo
    assert v.advertencias[0] in OpcionViaje(estrategia="ida_vuelta", vuelos=[v]).advertencias
