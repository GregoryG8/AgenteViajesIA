import csv
import tomllib
from datetime import date

from viajes.dominio.modelos import Perfil
from viajes.visas.evaluador import RAIZ, Evaluador, aeropuertos_de, cargar_paises


def test_cada_ciudad_agrupa_aeropuertos_de_un_pais_y_tiene_fuente():
    datos = tomllib.loads((RAIZ / "datos" / "ciudades.toml").read_text(encoding="utf-8"))
    assert datos["fuente"].startswith("https://") and isinstance(datos["verificado_en"], date)
    with open(RAIZ / "datos" / "aeropuertos.csv", encoding="utf-8", newline="") as f:
        aeropuertos = {r["iata"]: r["pais"] for r in csv.DictReader(f)}
    for ciudad, lista in datos["ciudades"].items():
        # un código que también es aeropuerto (IST, BKK) sería ambiguo: se busca solo ese aeropuerto
        assert ciudad not in aeropuertos, ciudad
        assert len(lista) >= 2 and len({aeropuertos[a] for a in lista}) == 1, ciudad


def test_una_ciudad_se_expande_y_un_aeropuerto_queda_igual():
    assert aeropuertos_de("TYO") == ["NRT", "HND"]
    assert aeropuertos_de("BOG") == ["BOG"]
    assert cargar_paises()["TYO"] == "JP"


def test_la_ciudad_se_evalua_como_su_pais():
    ev = Evaluador(Perfil(nacionalidad="CO"))
    assert ev.destino("TYO").estado == ev.destino("NRT").estado == "requiere_visa"
    assert ev.hubs("BOG", "TYO") == ev.hubs("BOG", "NRT")
