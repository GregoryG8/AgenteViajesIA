import json
import urllib.parse
from datetime import date, datetime
from pathlib import Path

import pytest

from viajes.dominio.errores import FuenteBloqueada
from viajes.dominio.modelos import ConsultaCalendario, ConsultaVuelo
from viajes.fuentes.serpapi import SerpApi

FIXTURE = Path(__file__).parent.parent / "fixtures" / "serpapi" / "bog_nrt_2027_03_03.json"
CONSULTA = ConsultaVuelo(
    origen="BOG", destino="NRT", fecha_ida=date(2027, 3, 3), fecha_regreso=date(2027, 3, 18)
)
AHORA = datetime(2026, 12, 22, 22, 0)


def fuente(cuerpo, pedidas=None):
    def descargar(url):
        if pedidas is not None:
            pedidas.append(url)
        return cuerpo

    return SerpApi("clave-secreta", descargar=descargar, ahora=lambda: AHORA)


def test_mapea_los_dos_bloques_de_la_respuesta_real():
    # respuesta real de SerpApi (22-dic-2026), pedida excluyendo escalas en EE. UU. y Canadá
    vuelos = fuente(FIXTURE.read_text(encoding="utf-8")).buscar(CONSULTA)
    assert len(vuelos) == 10
    v = min(vuelos, key=lambda x: x.precio)
    assert v.precio == 8_271_840
    assert [t.destino for t in v.ida[:-1]] == ["CTG", "AMS"]
    assert v.aerolineas == ["KLM"]
    assert v.ida[0].salida.date() == date(2027, 3, 3)
    assert v.fecha_regreso == date(2027, 3, 18)
    assert v.url_reserva.startswith("https://www.google.com/travel/flights")
    assert "clave-secreta" not in v.url_reserva
    assert v.fuente == "serpapi"


def test_pide_moneda_fechas_y_excluye_hubs_no_permitidos():
    pedidas = []
    c = CONSULTA.model_copy(update={"conexiones": ["MAD", "AMS"]})
    fuente(json.dumps({"other_flights": []}), pedidas).buscar(c)
    url = pedidas[0]
    assert "engine=google_flights" in url and "currency=COP" in url and "return_date=2027-03-18" in url
    assert "MIA" in url and "MAD" not in url.split("exclude_conns=")[1].split("&")[0]


def test_sin_resultados_es_lista_vacia_y_otros_errores_detienen():
    sin = json.dumps({"error": "Google Flights hasn't returned any results for this query."})
    assert fuente(sin).buscar(CONSULTA) == []
    with pytest.raises(FuenteBloqueada, match="run out of searches"):
        fuente(json.dumps({"error": "Your account has run out of searches."})).buscar(CONSULTA)


def test_disponibles_es_lo_que_queda_esta_hora_o_este_mes():
    # campos reales de https://serpapi.com/account.json (29-dic-2026); esa API no gasta búsquedas
    pedidas = []
    cuenta = {"total_searches_left": 105, "this_hour_searches": 49, "account_rate_limit_per_hour": 250}
    assert fuente(json.dumps(cuenta), pedidas).disponibles() == 1  # 50/h, aunque la cuenta diga 250
    assert pedidas[0].startswith("https://serpapi.com/account.json?")
    cuenta.update(total_searches_left=3, this_hour_searches=0)
    assert fuente(json.dumps(cuenta)).disponibles() == 3


def test_multi_ciudad_pide_los_tres_tramos_y_solo_esa_aerolinea():
    pedidas = []
    c = CONSULTA.model_copy(
        update={"escala_en": "IST", "fecha_escala": date(2027, 3, 6), "aerolineas": ["TK"]}
    )
    fuente(json.dumps({"other_flights": []}), pedidas).buscar(c)
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(pedidas[0]).query)
    assert q["type"] == ["3"] and q["include_airlines"] == ["TK"]
    # SerpApi rechaza type=3 si los aeropuertos también van fuera de multi_city_json (visto el 29-dic-2026)
    assert not {"outbound_date", "return_date", "departure_id", "arrival_id"} & q.keys()
    assert [(t["departure_id"], t["arrival_id"], t["date"]) for t in json.loads(q["multi_city_json"][0])] == [
        ("BOG", "IST", "2027-03-03"),
        ("IST", "NRT", "2027-03-06"),
        ("NRT", "BOG", "2027-03-18"),
    ]


def test_mapea_la_respuesta_real_multi_ciudad():
    # respuesta real de SerpApi (29-dic-2026): BOG→IST 17-oct, IST→NRT 20-oct, NRT→BOG 16-nov, solo Turkish
    multi = Path(__file__).parent.parent / "fixtures" / "serpapi" / "bog_ist_nrt_tk_2027_10_17.json"
    c = ConsultaVuelo(
        origen="BOG",
        destino="NRT",
        fecha_ida=date(2027, 10, 17),
        fecha_regreso=date(2027, 11, 16),
        escala_en="IST",
        fecha_escala=date(2027, 10, 20),
        aerolineas=["TK"],
    )
    v = min(fuente(multi.read_text(encoding="utf-8")).buscar(c), key=lambda x: x.precio)
    assert v.precio == 8_208_460  # total del viaje, no solo el primer tramo
    assert (v.origen, v.destino) == ("BOG", "IST")  # Google solo detalla el primer tramo
    assert [t.destino for t in v.ida[:-1]] == ["PTY"]
    assert v.aerolineas == ["Turkish Airlines"]
    assert v.fecha_regreso == date(2027, 11, 16)


def test_calendario_mapea_la_respuesta_real_y_pide_la_duracion():
    # respuesta real del calendario de SerpApi (29-dic-2026): BOG⇄NRT de 20 días, salidas 1-oct a 4-nov
    cal = Path(__file__).parent.parent / "fixtures" / "serpapi" / "calendario_bog_nrt_20d_2027_10.json"
    c = ConsultaCalendario(
        origen="BOG", destino="NRT", desde=date(2027, 10, 1), hasta=date(2027, 11, 4), dias=20
    )
    pedidas = []
    precios = fuente(cal.read_text(encoding="utf-8"), pedidas).calendario(c)
    assert len(precios) == 35
    assert min(precios, key=precios.get) == date(2027, 10, 3)
    assert precios[date(2027, 10, 3)] == 5_940_550
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(pedidas[0]).query)
    assert q["engine"] == ["google_flights_calendar"] and q["round_trip_days"] == ["20"]
    assert (q["date_range_start"], q["date_range_end"]) == (["2027-10-01"], ["2027-11-04"])
    assert q["currency"] == ["COP"]


def test_calendario_sin_resultados_es_vacio_y_otros_errores_detienen():
    c = ConsultaCalendario(
        origen="BOG", destino="NRT", desde=date(2027, 10, 1), hasta=date(2027, 11, 4), dias=20
    )
    sin = json.dumps({"error": "Google Flights hasn't returned any results for this query."})
    assert fuente(sin).calendario(c) == {}
    with pytest.raises(FuenteBloqueada):
        fuente(json.dumps({"error": "Your account has run out of searches."})).calendario(c)


def test_una_ciudad_va_con_todos_sus_aeropuertos_en_una_sola_busqueda():
    pedidas = []
    s = fuente(json.dumps({"other_flights": []}), pedidas)
    s.buscar(CONSULTA.model_copy(update={"destino": "TYO"}))
    s.buscar(
        CONSULTA.model_copy(update={"destino": "TYO", "escala_en": "IST", "fecha_escala": date(2027, 3, 6)})
    )
    s.calendario(
        ConsultaCalendario(
            origen="LON", destino="TYO", desde=date(2027, 3, 1), hasta=date(2027, 3, 9), dias=15
        )
    )
    q = [urllib.parse.parse_qs(urllib.parse.urlsplit(u).query) for u in pedidas]
    assert (q[0]["departure_id"], q[0]["arrival_id"]) == (["BOG"], ["NRT,HND"])
    assert [(t["departure_id"], t["arrival_id"]) for t in json.loads(q[1]["multi_city_json"][0])] == [
        ("BOG", "IST"),
        ("IST", "NRT,HND"),
        ("NRT,HND", "BOG"),
    ]
    assert (q[2]["departure_id"], q[2]["arrival_id"]) == (["LHR,LGW,STN,LTN,LCY,SEN"], ["NRT,HND"])


def test_open_jaw_pide_dos_tramos_y_el_regreso_sale_de_otra_ciudad():
    pedidas = []
    fuente(json.dumps({"other_flights": []}), pedidas).buscar(
        CONSULTA.model_copy(update={"regreso_desde": "OSA"})
    )
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(pedidas[0]).query)
    assert (
        q["type"] == ["3"] and not {"departure_id", "arrival_id", "outbound_date", "return_date"} & q.keys()
    )
    assert [(t["departure_id"], t["arrival_id"], t["date"]) for t in json.loads(q["multi_city_json"][0])] == [
        ("BOG", "NRT", "2027-03-03"),
        ("KIX,ITM,UKB", "BOG", "2027-03-18"),
    ]
