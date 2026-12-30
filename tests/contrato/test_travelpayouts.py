import json
from decimal import Decimal
from pathlib import Path

import pytest

from viajes.fuentes.travelpayouts import Travelpayouts

FIXTURE = Path(__file__).parent.parent / "fixtures" / "travelpayouts" / "mad_nrt_2027_03.json"


def test_minimo_lee_el_precio_y_manda_el_token_en_cabecera():
    pedidas = []

    def descargar(url, cabeceras):
        pedidas.append((url, cabeceras))
        return FIXTURE.read_text(encoding="utf-8")  # respuesta real, 22-dic-2026

    precio = Travelpayouts("tok", descargar=descargar).minimo("MAD", "NRT", "2027-03")
    assert precio == Decimal(2_744_230)
    url, cabeceras = pedidas[0]
    assert cabeceras == {"X-Access-Token": "tok"}
    assert "tok" not in url
    assert "origin=MAD" in url and "departure_at=2027-03" in url and "currency=cop" in url


def test_sin_datos_devuelve_none_y_error_de_api_falla():
    vacia = Travelpayouts("t", descargar=lambda u, c: json.dumps({"success": True, "data": []}))
    assert vacia.minimo("CLO", "NRT", "2027-03") is None
    mala = Travelpayouts("t", descargar=lambda u, c: json.dumps({"success": False, "error": "x"}))
    with pytest.raises(RuntimeError):
        mala.minimo("CLO", "NRT", "2027-03")


def test_sin_mes_pide_cualquier_fecha():
    pedidas = []

    def descargar(url, cabeceras):
        pedidas.append(url)
        return FIXTURE.read_text(encoding="utf-8")

    Travelpayouts("tok", descargar=descargar).minimo("BOG", "MEX", None)
    assert "departure_at" not in pedidas[0]
