from datetime import date, datetime
from decimal import Decimal

from viajes.dominio.modelos import Perfil, Tramo, Vuelo
from viajes.visas.evaluador import Evaluador, cargar_hubs, cargar_paises, cargar_reglas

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
    assert {"PTY", "DOH", "PEK"} <= set(hubs)  # libres o sin_dato: se buscan y se marcan
    assert not {"MIA", "JFK", "YYZ", "LHR"} & set(hubs)  # el Reino Unido pide visa aun sin salir


def test_hubs_incluyen_eeuu_si_el_perfil_tiene_visa():
    assert "MIA" in Evaluador(Perfil(nacionalidad="CO", visas=["US"])).hubs("CLO", "NRT")


def test_una_visa_que_solo_exime_el_transito_no_abre_la_entrada():
    con_us = Evaluador(Perfil(nacionalidad="CO", visas=["US"]))
    assert con_us._regla("GB", "transito").estado == "libre"  # con visa de EE. UU. la escala no pide DATV
    assert con_us._regla("GB", "entrada").estado == "requiere_visa"
    assert "LHR" in con_us.hubs("CLO", "NRT")
    assert Evaluador(SIN_VISAS)._regla("GB", "transito").estado == "requiere_visa"


TRAMITES = {"autorizacion", "evisa", "visa_llegada", "consular"}


def test_toda_regla_con_tramite_o_visa_dice_que_tipo_de_tramite_es():
    for nac, paises in cargar_reglas().items():
        for pais, r in paises.items():
            if r["entrada"] in ("tramite", "requiere_visa"):
                assert r.get("tramite") in TRAMITES, (nac, pais)


def test_listas_separan_sin_visa_en_linea_escala_y_consulado():
    reglas = {
        "CO": {
            "ES": {"transito": "libre", "entrada": "libre", "exime_con": [], "nota": "n", "fuente": "f"},
            "KR": {
                "transito": "libre",
                "entrada": "tramite",
                "tramite": "autorizacion",
                "tiempo": "72 h",
                "exime_con": [],
                "nota": "n",
                "fuente": "f",
            },
            "GB": {
                "transito": "libre",
                "entrada": "requiere_visa",
                "tramite": "consular",
                "exime_con": [],
                "nota": "n",
                "fuente": "f",
            },
            "CA": {
                "transito": "requiere_visa",
                "entrada": "requiere_visa",
                "tramite": "consular",
                "exime_con": ["CA"],
                "nota": "n",
                "fuente": "f",
            },
        }
    }
    listas = Evaluador(SIN_VISAS, reglas=reglas, paises={}).listas()
    assert [p for p, _ in listas["sin_visa"]] == ["ES"]
    assert [p for p, _ in listas["en_linea"]] == ["KR"]
    assert [p for p, _ in listas["con_visa"]] == ["CA", "GB"]
    assert dict(listas["escala"]) == {"CA": "requiere_visa", "GB": "libre", "KR": "libre"}
    con_visa_ca = Evaluador(Perfil(nacionalidad="CO", visas=["CA"]), reglas=reglas, paises={}).listas()
    assert "CA" in [p for p, _ in con_visa_ca["sin_visa"]]


def test_categoria_de_una_opcion_segun_escalas_y_stopover():
    r = {"transito": "libre", "exime_con": [], "nota": "n", "fuente": "f"}
    reglas = {
        "CO": {
            "ES": {**r, "entrada": "libre"},
            "KR": {**r, "entrada": "tramite", "tramite": "autorizacion"},
            "GB": {**r, "entrada": "requiere_visa", "tramite": "consular"},
            "US": {**r, "transito": "requiere_visa", "entrada": "requiere_visa", "tramite": "consular"},
        }
    }
    paises = {"BOG": "CO", "NRT": "JP", "MAD": "ES", "ICN": "KR", "LHR": "GB", "MIA": "US"}
    ev = Evaluador(SIN_VISAS, reglas=reglas, paises=paises)
    assert ev.categoria("BOG", "NRT", ["MAD"]) == "sin_visa"
    assert ev.categoria("BOG", "NRT", ["MAD", "LHR"]) == "escala"  # Londres solo sin salir
    assert ev.categoria("BOG", "NRT", ["ICN"]) == "escala"  # conexión en Seúl sin K-ETA
    assert ev.categoria("BOG", "NRT", ["MAD"], stopover="ICN") == "en_linea"
    assert ev.categoria("BOG", "NRT", ["MIA"]) == "con_visa"
    assert ev.categoria("BOG", "NRT", [], stopover="LHR") == "con_visa"
    assert ev.categoria("BOG", "NRT", ["DOH"]) == "sin_dato"


CAMPOS_OPCION = {"nombre", "cubre", "costo", "tiempo", "dias", "validez", "fuente", "no_exime"}


def test_dias_y_opciones_de_las_reglas_tienen_el_formato_que_usa_el_analisis():
    for nacionalidad, paises in cargar_reglas().items():
        for pais, r in paises.items():
            assert isinstance(r.get("dias", 0), int) and r.get("dias", 0) >= 0, (nacionalidad, pais)
            for o in r.get("opciones", []):
                assert o["nombre"] and set(o["cubre"]) <= {"transito", "entrada"}, (nacionalidad, pais, o)
                assert set(o) <= CAMPOS_OPCION and isinstance(o.get("dias", 0), int), (nacionalidad, pais, o)
                assert o.get("fuente", "https://").startswith("https://"), (nacionalidad, pais, o)
                assert all(len(x) == 2 for x in o.get("no_exime", [])), (nacionalidad, pais, o)


def test_la_lista_de_escalas_aplica_las_exenciones_de_transito():
    escala = dict(Evaluador(Perfil(nacionalidad="CO", visas=["US"])).listas()["escala"])
    assert escala["GB"] == "libre" and dict(Evaluador(SIN_VISAS).listas()["escala"])["GB"] == "requiere_visa"


def test_todo_pais_con_hub_tiene_regla_curada_de_transito():
    paises = cargar_paises()
    hubs = {paises[h] for h in cargar_hubs()}
    for nacionalidad, reglas in cargar_reglas().items():
        faltan = sorted(p for p in hubs - {nacionalidad} if "transito" not in reglas.get(p, {}))
        assert not faltan, (nacionalidad, faltan)


def test_las_fuentes_extra_de_costo_y_transito_son_enlaces():
    for nacionalidad, paises in cargar_reglas().items():
        for pais, r in paises.items():
            for k in ("costo_fuente", "transito_fuente"):
                assert r.get(k, "https://").startswith("https://"), (nacionalidad, pais, k)


def test_toda_lista_de_documentos_dice_de_donde_sale():
    for nacionalidad, paises in cargar_reglas().items():
        for pais, r in paises.items():
            if "documentos" in r:
                assert r["documentos"] and r["documentos_fuente"].startswith("https://"), (nacionalidad, pais)


def test_acepta_base_usa_el_vocabulario_de_entrada():
    for nacionalidad, paises in cargar_reglas().items():
        for pais, r in paises.items():
            assert r.get("acepta_base", "libre") in ESTADOS, (nacionalidad, pais)
