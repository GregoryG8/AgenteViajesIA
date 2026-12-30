from datetime import date, datetime
from decimal import Decimal

from viajes.dominio.modelos import Tramo, Vuelo
from viajes.motor.comparador import unir

SALE = datetime(2027, 3, 3, 10, 0)


def vuelo(precio, fuente, llega="NRT", duracion=900, aerolinea="Iberia") -> Vuelo:
    return Vuelo(
        aerolineas=[aerolinea],
        precio=Decimal(precio),
        moneda="COP",
        ida=[Tramo(origen="BOG", destino=llega, salida=SALE, llegada=SALE, duracion_min=900)],
        fecha_regreso=date(2027, 3, 18),
        escalas=0,
        duracion_min=duracion,
        url_reserva="https://x.test",
        fuente=fuente,
        consultado_en=SALE,
    )


def test_el_mismo_itinerario_de_dos_fuentes_queda_una_vez_con_el_precio_menor_y_ambas_fuentes():
    unidos = unir(
        [vuelo(6_000_000, "serpapi"), vuelo(5_900_000, "google_flights"), vuelo(7_000_000, "serpapi", "HND")]
    )
    assert [(int(v.precio), v.fuente) for v in unidos] == [
        (5_900_000, "google_flights+serpapi"),
        (7_000_000, "serpapi"),
    ]


def test_en_empate_de_precio_gana_el_mas_corto():
    largo, corto = vuelo(5_000_000, "serpapi", "NRT", 1500), vuelo(5_000_000, "serpapi", "HND", 900)
    assert unir([largo, corto]) == [corto, largo]
