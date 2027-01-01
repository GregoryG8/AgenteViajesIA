import json
from datetime import date

from viajes.fuentes.tasas import URL, tasas

# respuesta sintética con el formato de open.er-api.com/v6/latest/USD
RESPUESTA = json.dumps({"result": "success", "base_code": "USD", "rates": {"USD": 1, "COP": 4000.5}})


def test_las_tasas_se_bajan_una_vez_al_dia_y_sin_red_sirve_la_ultima(tmp_path):
    pedidas = []

    def bajar(url):
        pedidas.append(url)
        return RESPUESTA

    cache = tmp_path / "tasas.json"
    assert tasas(cache, date(2027, 1, 1), bajar)["COP"] == 4000.5
    assert tasas(cache, date(2027, 1, 1), bajar)["COP"] == 4000.5
    assert pedidas == [URL]  # el mismo día sale de la caché

    def sin_red(url):
        raise OSError("sin red")

    assert tasas(cache, date(2027, 1, 2), sin_red)["COP"] == 4000.5  # aproximación: la de ayer
    assert tasas(tmp_path / "otra.json", date(2027, 1, 2), sin_red) is None
    assert tasas(tmp_path / "otra.json", date(2027, 1, 2), lambda u: '{"result": "error"}') is None
