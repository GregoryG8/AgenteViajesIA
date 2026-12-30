from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from viajes.almacen.sqlite_repo import RepoSQLite
from viajes.dominio.errores import FuenteBloqueada
from viajes.dominio.modelos import ConsultaCalendario, ConsultaVuelo, Tramo, Vuelo
from viajes.fuentes.base import FuenteProtegida

T0 = datetime(2026, 12, 21, 12, 0)
C1 = ConsultaVuelo(origen="CLO", destino="NRT", fecha_ida=date(2027, 3, 5), fecha_regreso=date(2027, 3, 17))
C2 = C1.model_copy(update={"fecha_ida": date(2027, 3, 6)})


def vuelo(precio: int) -> Vuelo:
    return Vuelo(
        aerolineas=["X"],
        precio=Decimal(precio),
        moneda="COP",
        ida=[Tramo(origen="CLO", destino="NRT", salida=T0, llegada=T0, duracion_min=60)],
        escalas=0,
        duracion_min=60,
        url_reserva="u",
        fuente="falsa",
        consultado_en=T0,
    )


class Reloj:
    def __init__(self):
        self.t = T0

    def __call__(self):
        return self.t


class FuenteFalsa:
    nombre = "falsa"

    def __init__(self, precios=(1000, 900), error=None):
        self.llamadas = 0
        self.precios = precios
        self.error = error

    def buscar(self, c):
        self.llamadas += 1
        if self.error:
            raise self.error
        return [vuelo(p) for p in self.precios]


@pytest.fixture
def repo():
    return RepoSQLite(":memory:")


def protegida(fuente, repo, reloj, dormidas=None, **kw):
    return FuenteProtegida(
        fuente,
        repo,
        ahora=reloj,
        dormir=(dormidas.append if dormidas is not None else lambda s: None),
        aleatorio=lambda a, b: 3.0,
        **kw,
    )


def test_segunda_busqueda_igual_sale_de_cache_sin_red(repo):
    f, reloj = FuenteFalsa(), Reloj()
    p = protegida(f, repo, reloj)
    primera = p.buscar(C1)
    segunda = p.buscar(C1)
    assert f.llamadas == 1
    assert [v.precio for v in segunda] == [v.precio for v in primera]
    assert (p.consultas_red, p.desde_cache) == (1, 1)


def test_cache_expira_tras_ttl(repo):
    f, reloj = FuenteFalsa(), Reloj()
    p = protegida(f, repo, reloj, ttl=timedelta(hours=6))
    p.buscar(C1)
    reloj.t = T0 + timedelta(hours=7)
    p.buscar(C1)
    assert f.llamadas == 2


def test_sin_cache_ignora_lectura(repo):
    f = FuenteFalsa()
    p = protegida(f, repo, Reloj(), usar_cache=False)
    p.buscar(C1)
    p.buscar(C1)
    assert f.llamadas == 2


def test_pausa_solo_entre_peticiones_de_red(repo):
    dormidas = []
    p = protegida(FuenteFalsa(), repo, Reloj(), dormidas)
    p.buscar(C1)  # red, primera: sin pausa
    p.buscar(C1)  # caché: sin pausa
    p.buscar(C2)  # red: pausa
    assert dormidas == [3.0]


def test_bloqueo_se_recuerda_y_no_vuelve_a_llamar(repo):
    reloj = Reloj()
    mala = FuenteFalsa(error=FuenteBloqueada("falsa", "CAPTCHA"))
    with pytest.raises(FuenteBloqueada):
        protegida(mala, repo, reloj).buscar(C1)

    buena = FuenteFalsa()  # misma fuente (mismo nombre), nueva ejecución
    with pytest.raises(FuenteBloqueada) as e:
        protegida(buena, repo, reloj).buscar(C2)
    assert buena.llamadas == 0
    assert "CAPTCHA" in e.value.motivo

    reloj.t = T0 + timedelta(hours=25)  # pasó el bloqueo de 24 h
    protegida(buena, repo, reloj).buscar(C2)
    assert buena.llamadas == 1


def test_historial_guarda_el_minimo_de_cada_consulta(repo):
    p = protegida(FuenteFalsa(precios=(1000, 900, 950)), repo, Reloj())
    p.buscar(C1)
    p.buscar(C1)  # de caché: no duplica historial
    filas = repo.historial("CLO", "NRT")
    assert len(filas) == 1
    assert filas[0]["precio"] == "900"
    assert filas[0]["fecha_ida"] == "2027-03-05"


def test_historial_no_mezcla_tiquetes_multi_ciudad_ni_filtrados_por_aerolinea(repo):
    p = protegida(FuenteFalsa(precios=(700,)), repo, Reloj())
    regreso = C1.model_copy(update={"fecha_regreso": C1.fecha_ida + timedelta(days=15)})
    hub = {"escala_en": "IST", "fecha_escala": C1.fecha_ida + timedelta(days=3)}
    p.buscar(regreso.model_copy(update=hub))
    p.buscar(regreso.model_copy(update={"aerolineas": ["TK"]}))
    assert repo.historial("CLO", "NRT") == []  # no son el precio de la ruta en esas fechas


def test_migracion_es_idempotente(tmp_path):
    db = tmp_path / "v.db"
    RepoSQLite(db).guardar_cache("k", "falsa", "{}", [vuelo(1)], T0, T0 + timedelta(hours=1))
    assert RepoSQLite(db).obtener_cache("k", T0) is not None


def test_multi_ciudad_no_cambia_la_clave_de_cache_de_las_consultas_normales():
    c = ConsultaVuelo(
        origen="BOG", destino="NRT", fecha_ida=date(2027, 3, 3), fecha_regreso=date(2027, 3, 18)
    )
    texto = c.model_dump_json()
    assert "escala_en" not in texto and "fecha_escala" not in texto and "aerolineas" not in texto
    assert "regreso_desde" not in texto
    with pytest.raises(ValueError):  # open-jaw sin fecha de regreso
        ConsultaVuelo(origen="BOG", destino="NRT", fecha_ida=date(2027, 3, 3), regreso_desde="KIX")


def test_stopover_de_un_tiquete_pide_salir_del_hub_entre_la_ida_y_el_regreso():
    datos = dict(origen="BOG", destino="NRT", fecha_ida=date(2027, 3, 3), fecha_regreso=date(2027, 3, 18))
    ok = ConsultaVuelo(**datos, escala_en="IST", fecha_escala=date(2027, 3, 6))
    assert '"escala_en":"IST"' in ok.model_dump_json()
    with pytest.raises(ValueError):
        ConsultaVuelo(**datos, escala_en="IST", fecha_escala=date(2027, 3, 18))
    with pytest.raises(ValueError):
        ConsultaVuelo(**datos, escala_en="IST")


class CalendarioFalso(FuenteFalsa):
    def calendario(self, c):
        self.llamadas += 1
        if self.error:
            raise self.error
        return {date(2027, 3, 3): Decimal(900)}


def test_calendario_va_detras_de_la_cache_y_del_mismo_cortacircuito(repo):
    cal = ConsultaCalendario(
        origen="CLO", destino="NRT", desde=date(2027, 3, 1), hasta=date(2027, 3, 20), dias=10
    )
    f, reloj = CalendarioFalso(), Reloj()
    assert protegida(f, repo, reloj).calendario(cal) == {date(2027, 3, 3): Decimal(900)}
    otra = protegida(f, repo, reloj)
    assert otra.calendario(cal) == {date(2027, 3, 3): Decimal(900)}
    assert f.llamadas == 1 and otra.desde_cache == 1
    malo = CalendarioFalso(error=FuenteBloqueada("falsa", "CAPTCHA"))
    with pytest.raises(FuenteBloqueada):
        protegida(malo, repo, reloj).calendario(cal.model_copy(update={"dias": 11}))
    with pytest.raises(FuenteBloqueada, match="sigue bloqueada"):
        protegida(FuenteFalsa(), repo, reloj).buscar(C1)  # el bloqueo vale para toda la fuente
