from datetime import date

from viajes.programas import cargar_programas, programas_en
from viajes.visas.evaluador import cargar_paises


def test_cada_programa_tiene_hubs_conocidos_beneficio_y_fuente():
    paises = cargar_paises()
    for p in cargar_programas():
        assert p["aerolinea"] and p["beneficio"] and p["condiciones"], p
        assert p["hubs"] and all(h in paises for h in p["hubs"]), p
        assert p["fuente"].startswith("https://"), p
        assert isinstance(p["verificado_en"], date), p


def test_programas_en_un_camino_por_hub_y_aerolinea():
    assert [p["aerolinea"] for p in programas_en(["IST"])] == ["Turkish Airlines"]
    assert programas_en(["IST"], aerolineas=["Avianca"]) == []
    assert programas_en(["MAD"]) == []
