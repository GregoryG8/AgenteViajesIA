import gzip
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from viajes.dominio.errores import FuenteBloqueada
from viajes.dominio.modelos import ConsultaVuelo
from viajes.fuentes.google_flights import GoogleFlights, Respuesta, construir_query, parsear

FIXTURES = Path(__file__).parent.parent / "fixtures" / "google_flights"
URL_OK = "https://www.google.com/travel/flights/search?tfs=abc&hl=es&curr=COP"
AHORA = datetime(2026, 12, 21, 12, 0)

CONSULTA = ConsultaVuelo(
    origen="CLO", destino="NRT", fecha_ida=date(2027, 3, 5), fecha_regreso=date(2027, 3, 17)
)


def html_real() -> str:
    # respuesta real de Google Flights, CLO→NRT 5-mar / 17-mar 2027, guardada el 21-dic-2026
    return gzip.decompress((FIXTURES / "clo_nrt_ida_vuelta.html.gz").read_bytes()).decode("utf-8")


def fuente(status=200, url=URL_OK, html=""):
    return GoogleFlights(descargar=lambda q: Respuesta(status, url, html), ahora=lambda: AHORA)


def test_lee_tambien_el_bloque_de_mejores_vuelos():
    # Google separa "mejores vuelos" (payload[2], 4 aquí) y "otros" (payload[3], 8);
    # fast-flights solo lee el segundo y se perdía el más barato (7.556.860)
    vuelos = fuente(html=html_real()).buscar(CONSULTA)
    assert len(vuelos) == 12
    assert min(v.precio for v in vuelos) == Decimal(7556860)


def test_mapea_respuesta_real_a_vuelos():
    vuelos = fuente(html=html_real()).buscar(CONSULTA)

    v = next(
        x
        for x in vuelos
        if x.precio == Decimal(8115200) and x.ida[1].origen == "MIA" and x.ida[1].destino == "SFO"
    )
    assert v.precio == Decimal(8115200)
    assert v.moneda == "COP"
    assert v.aerolineas == ["American", "JAL"]
    assert [t.origen for t in v.ida] == ["CLO", "MIA", "SFO"]
    assert (v.origen, v.destino) == ("CLO", "NRT")
    assert v.escalas == 2
    # 241 + 105 escala MIA + 398 + 657 escala SFO + 670
    assert v.duracion_min == 2071
    assert v.fecha_ida == date(2027, 3, 5)
    assert v.fecha_regreso == date(2027, 3, 17)
    assert v.fuente == "google_flights"
    assert v.consultado_en == AHORA
    assert "tfs=" in v.url_reserva


@pytest.mark.parametrize(
    "status,url,html,motivo",
    [
        (429, URL_OK, "", "HTTP 429"),
        (200, "https://www.google.com/sorry/index?continue=x", "", "CAPTCHA"),
        (200, "https://consent.google.com/ml?continue=x", "", "consentimiento"),
        (200, URL_OK, "<html><body>nada</body></html>", "respuesta inesperada"),
        # sintético, con el <title> de la página real que llegó el 21-dic-2026
        (200, URL_OK, "<html><head><title>Verifying...</title></head></html>", "verificación anti-bots"),
    ],
)
def test_detecta_bloqueo(status, url, html, motivo):
    with pytest.raises(FuenteBloqueada) as e:
        fuente(status, url, html).buscar(CONSULTA)
    assert motivo in e.value.motivo


def test_sin_resultados_devuelve_lista_vacia():
    # sintético: así marca Google "no hay vuelos" dentro del payload
    html = (
        "<script class=\"ds:1\">AF_initDataCallback({key: 'ds:1', hash: '1', "
        "data: errorHasStatus: true, sideChannel: {}});</script>"
    )
    assert fuente(html=html).buscar(CONSULTA) == []


def test_construir_query_lleva_moneda_y_regreso():
    c = CONSULTA.model_copy(update={"maletas_bodega": 1, "adultos": 2})
    url = construir_query(c).url()
    assert "curr=COP" in url
    assert construir_query(c).params() != construir_query(CONSULTA).params()


def test_guarda_html_inesperado_para_diagnostico(tmp_path):
    f = GoogleFlights(
        descargar=lambda q: Respuesta(200, URL_OK, "<html>raro</html>"),
        ahora=lambda: AHORA,
        carpeta_depuracion=tmp_path,
    )
    with pytest.raises(FuenteBloqueada):
        f.buscar(CONSULTA)
    guardados = list(tmp_path.glob("*.html"))
    assert len(guardados) == 1
    assert guardados[0].read_text(encoding="utf-8") == "<html>raro</html>"


def test_pagina_real_sin_itinerarios_no_es_bloqueo():
    # real: CLO→NRT 20-oct / 5-nov 2027, consultado el 21-dic-2026; página normal con payload[3] = null
    html = gzip.decompress((FIXTURES / "clo_nrt_sin_itinerarios.html.gz").read_bytes()).decode("utf-8")
    assert fuente(html=html).buscar(CONSULTA) == []


def test_construir_query_pasa_conexiones_permitidas_en_ambos_tramos():
    q = construir_query(CONSULTA.model_copy(update={"conexiones": ["MAD", "IST"]}))
    assert [list(t.connecting_airports) for t in q.flight_data] == [["MAD", "IST"], ["MAD", "IST"]]


def test_ignora_itinerarios_sin_precio():
    # respuesta real (CLO→NRT 26-mar/10-abr 2027): un itinerario de "otros" llega con precio []
    html = gzip.decompress((FIXTURES / "itinerario_sin_precio.html.gz").read_bytes()).decode("utf-8")
    vuelos = parsear(html)
    assert len(vuelos) == 5
    assert min(v.price for v in vuelos) == 8_303_160


def test_una_ciudad_de_varios_aeropuertos_no_se_traduce_a_google_directo():
    # la URL lleva un solo aeropuerto por tramo: callar daría precios de solo uno de ellos
    with pytest.raises(ValueError, match="SerpApi"):
        construir_query(ConsultaVuelo(origen="BOG", destino="TYO", fecha_ida=date(2027, 3, 3)))


def test_open_jaw_no_se_traduce_a_google_directo():
    c = ConsultaVuelo(
        origen="BOG",
        destino="NRT",
        fecha_ida=date(2027, 3, 3),
        fecha_regreso=date(2027, 3, 18),
        regreso_desde="KIX",
    )
    with pytest.raises(ValueError, match="SerpApi"):
        construir_query(c)
