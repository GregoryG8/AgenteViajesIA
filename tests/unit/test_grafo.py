from decimal import Decimal as D

from viajes.motor.grafo import caminos

ARISTAS = {
    ("BOG", "NRT"): D(9),
    ("BOG", "MEX"): D(1),
    ("MEX", "NRT"): D(5),
    ("BOG", "GRU"): D(2),
    ("GRU", "MAD"): D(2),
    ("MAD", "NRT"): D(3),
    ("BOG", "MAD"): D(4),
    ("MAD", "BOG"): D(1),  # no debe crear ciclos
}


def test_caminos_por_precio_y_con_empate_gana_el_de_menos_tiquetes():
    r = caminos("BOG", "NRT", ARISTAS, max_hubs=2)
    assert [(c.nodos, c.precio) for c in r] == [
        (("BOG", "MEX", "NRT"), 6),
        (("BOG", "MAD", "NRT"), 7),
        (("BOG", "GRU", "MAD", "NRT"), 7),
        (("BOG", "NRT"), 9),
    ]
    assert r[2].tramos == (("BOG", "GRU", D(2)), ("GRU", "MAD", D(2)), ("MAD", "NRT", D(3)))
    assert r[2].hubs == ("GRU", "MAD")


def test_max_hubs_limita_la_cantidad_de_tiquetes():
    assert ("BOG", "GRU", "MAD", "NRT") not in [c.nodos for c in caminos("BOG", "NRT", ARISTAS, max_hubs=1)]
