import json
from datetime import date, datetime
from pathlib import Path

import pytest

from viajes.dominio.errores import FuenteBloqueada
from viajes.dominio.modelos import ConsultaVuelo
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
