from datetime import date, datetime
from decimal import Decimal

from viajes.dominio.modelos import Perfil, Tramo, Vuelo
from viajes.visas.evaluador import Evaluador, cargar_reglas

T = datetime(2027, 11, 5, 8, 0)
ESTADOS = {"libre", "tramite", "sin_dato", "requiere_visa"}
SIN_VISAS = Perfil(nacionalidad="CO", visas=[])


def vuelo(*aeropuertos: str) -> Vuelo:
    tramos = [
        Tramo(origen=a, destino=b, salida=T, llegada=T, duracion_min=60)
        for a, b in zip(aeropuertos, aeropuertos[1:], strict=False)
    ]
    return Vuelo(
        aerolineas=["X"],
        precio=Decimal(1),
        moneda="COP",
        ida=tramos,
        escalas=len(tramos) - 1,
        duracion_min=60,
        url_reserva="u",
        fuente="f",
        consultado_en=T,
    )


def test_escala_en_eeuu_sin_visa_requiere_visa():
    m = Evaluador(SIN_VISAS).transito(vuelo("CLO", "MIA", "NRT"))
    assert m.estado == "requiere_visa"
    assert any("US" in n for n in m.notas)


def test_visa_que_exime_libera_la_escala():
    m = Evaluador(Perfil(nacionalidad="CO", visas=["US"])).transito(vuelo("CLO", "MIA", "NRT"))
    assert m.estado == "libre"


def test_pais_sin_regla_queda_sin_dato_y_avisa():
    m = Evaluador(SIN_VISAS, reglas={}).transito(vuelo("CLO", "PTY", "NRT"))
    assert m.estado == "sin_dato"
    assert any("PA" in n for n in m.notas)


def test_peor_escala_manda():
    m = Evaluador(SIN_VISAS).transito(vuelo("CLO", "MEX", "YYZ", "NRT"))
    assert m.estado == "requiere_visa"  # CA pesa más que el trámite de MX


def test_vuelo_directo_y_conexiones_en_pais_origen_o_destino_son_libres():
    ev = Evaluador(SIN_VISAS)
    assert ev.transito(vuelo("CLO", "NRT")).estado == "libre"
    assert ev.transito(vuelo("CLO", "BOG", "HND", "NRT")).estado == "libre"


def test_destino_japon_requiere_visa_para_colombianos():
    assert Evaluador(SIN_VISAS).destino("NRT").estado == "requiere_visa"


def test_toda_regla_tiene_fuente_y_fecha_de_verificacion():
    reglas = cargar_reglas()
    assert reglas, "reglas.toml vacío"
    for nac, paises in reglas.items():
        for pais, r in paises.items():
            assert r["fuente"].startswith("https://"), (nac, pais)
            assert isinstance(r["verificado_en"], date), (nac, pais)
            assert r["transito"] in ESTADOS, (nac, pais)
            assert r["entrada"] in ESTADOS, (nac, pais)


def test_hubs_permitidos_excluyen_paises_que_exigen_visa():
    hubs = Evaluador(SIN_VISAS).hubs("CLO", "NRT")
    assert {"MAD", "IST", "BOG", "HND"} <= set(hubs)
    assert {"PTY", "DOH", "LHR", "PEK"} <= set(hubs)  # libres o sin_dato: se buscan y se marcan
    assert not {"MIA", "JFK", "YYZ"} & set(hubs)


def test_hubs_incluyen_eeuu_si_el_perfil_tiene_visa():
    assert "MIA" in Evaluador(Perfil(nacionalidad="CO", visas=["US"])).hubs("CLO", "NRT")
