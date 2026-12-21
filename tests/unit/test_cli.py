import json
from datetime import datetime
from decimal import Decimal

import pytest
from typer.testing import CliRunner

from viajes.cli import main as cli
from viajes.dominio.errores import FuenteBloqueada
from viajes.dominio.modelos import Tramo, Vuelo

ARGS = ["matriz", "CLO", "NRT", "--desde", "2027-03-01", "--hasta", "2027-03-20",
        "--dias", "10-12", "--max-consultas", "6", "--pausa", "0"]


class FuenteFalsa:
    nombre = "google_flights"
    bloquear_en: int | None = None

    def __init__(self, **_):
        self.n = 0

    def buscar(self, c):
        self.n += 1
        if self.bloquear_en and self.n >= self.bloquear_en:
            raise FuenteBloqueada(self.nombre, "CAPTCHA (google.com/sorry)")
        salida = datetime.combine(c.fecha_ida, datetime.min.time())
        return [Vuelo(aerolineas=["Avianca"], precio=Decimal(5_000_000 + c.fecha_ida.day * 1000),
                      moneda="COP", ida=[Tramo(origen=c.origen, destino=c.destino, salida=salida,
                                               llegada=salida, duracion_min=1500)],
                      escalas=1, duracion_min=1500, url_reserva="https://g.test", fuente=self.nombre,
                      consultado_en=datetime(2026, 12, 21))]


@pytest.fixture
def entorno(tmp_path, monkeypatch):
    monkeypatch.setenv("VIAJES_DB", str(tmp_path / "v.db"))
    FuenteFalsa.bloquear_en = None
    monkeypatch.setattr(cli, "GoogleFlights", FuenteFalsa)
    return CliRunner()


def test_json_devuelve_top_ordenado(entorno):
    r = entorno.invoke(cli.app, [*ARGS, "--json", "--top", "3"])
    assert r.exit_code == 0, r.output
    datos = json.loads(r.output)
    assert len(datos["opciones"]) == 3
    precios = [o["precio"] for o in datos["opciones"]]
    assert precios == sorted(precios)
    assert datos["opciones"][0]["ida"] == "2027-03-01"
    assert datos["consultas_red"] == 6
    assert datos["detenido_por"] is None


def test_repetir_usa_cache_sin_red(entorno):
    entorno.invoke(cli.app, [*ARGS, "--json"])
    datos = json.loads(entorno.invoke(cli.app, [*ARGS, "--json"]).output)
    assert datos["consultas_red"] == 0
    assert datos["desde_cache"] == 6


def test_bloqueo_devuelve_parciales_y_codigo_3(entorno):
    FuenteFalsa.bloquear_en = 3
    r = entorno.invoke(cli.app, [*ARGS, "--json"])
    assert r.exit_code == 3
    datos = json.loads(r.output)
    assert datos["detenido_por"] == "bloqueo"
    assert "CAPTCHA" in datos["motivo"]
    assert len(datos["opciones"]) == 2


def test_tabla_muestra_precio_en_cop(entorno):
    r = entorno.invoke(cli.app, ARGS)
    assert r.exit_code == 0, r.output
    assert "5.001.000" in r.output
    assert "Avianca" in r.output


def test_dias_invalido(entorno):
    r = entorno.invoke(cli.app, [*ARGS[:8], "diez", "--json"])
    assert r.exit_code != 0
