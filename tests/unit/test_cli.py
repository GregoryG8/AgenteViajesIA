import json
import os
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from cryptography.fernet import Fernet
from typer.testing import CliRunner

from viajes.cli import main as cli
from viajes.dominio.errores import FuenteBloqueada
from viajes.dominio.modelos import Tramo, Vuelo

ARGS = [
    "matriz",
    "CLO",
    "NRT",
    "--desde",
    "2027-03-01",
    "--hasta",
    "2027-03-20",
    "--dias",
    "10-12",
    "--max-consultas",
    "6",
    "--pausa",
    "0",
]


class FuenteFalsa:
    nombre = "google_flights"
    bloquear_en: int | None = None
    via: str | None = None  # aeropuerto de escala; None = directo
    vias: list = []  # si hay: una opción por escala, cada una 100.000 más cara que la anterior
    aerolineas: list = ["Avianca"]
    por_dia: int = 1000  # cuánto sube el precio por cada día de la fecha de ida
    consultas: list = []
    precio_ruta: dict = {}  # (origen, destino) -> precio base; por defecto 5.000.000

    def __init__(self, **_):
        self.n = 0

    def base(self, c):
        return self.precio_ruta.get((c.origen, c.destino), 5_000_000)

    def buscar(self, c):
        self.n += 1
        FuenteFalsa.consultas.append(c)
        if self.bloquear_en and self.n >= self.bloquear_en:
            raise FuenteBloqueada(self.nombre, "CAPTCHA (google.com/sorry)")
        salida = datetime.combine(c.fecha_ida, datetime.min.time())
        extra = 200_000 if c.escala_en else 0  # parar en el hub cuesta un poco más
        return [
            self._vuelo(c, salida, via, extra + i * 100_000) for i, via in enumerate(self.vias or [self.via])
        ]

    def _vuelo(self, c, salida, via, extra):
        puntos = [c.origen, *([via] if via else []), c.escala_en or c.destino]  # multi: el 1.er tramo
        tramos = [
            Tramo(origen=a, destino=b, salida=salida, llegada=salida, duracion_min=750)
            for a, b in zip(puntos, puntos[1:], strict=False)
        ]
        return Vuelo(
            aerolineas=self.aerolineas,
            precio=Decimal(self.base(c) + c.fecha_ida.day * self.por_dia + extra),
            moneda="COP",
            ida=tramos,
            escalas=len(tramos) - 1,
            duracion_min=1500,
            url_reserva="https://g.test",
            fuente=self.nombre,
            consultado_en=datetime(2026, 12, 21),
        )


@pytest.fixture
def entorno(tmp_path, monkeypatch):
    monkeypatch.setenv("VIAJES_DB", str(tmp_path / "v.db"))
    monkeypatch.setenv("TRAVELPAYOUTS_TOKEN", "")  # sin prefiltro salvo que el test lo active
    monkeypatch.setenv("SERPAPI_KEY", "")  # sin SerpApi: se usa GoogleFlights (FuenteFalsa)
    monkeypatch.setenv("RAPIDAPI_KEY", "")  # sin Travel Buddy salvo que el test lo active
    (tmp_path / "perfil.json").write_text('{"nacionalidad": "CO", "visas": []}', encoding="utf-8")
    FuenteFalsa.bloquear_en = None
    FuenteFalsa.via = None
    FuenteFalsa.vias = []
    FuenteFalsa.aerolineas = ["Avianca"]
    FuenteFalsa.por_dia = 1000
    FuenteFalsa.consultas = []
    FuenteFalsa.calendarios = []
    FuenteFalsa.precio_ruta = {}
    monkeypatch.setattr(cli, "GoogleFlights", FuenteFalsa)
    monkeypatch.setattr(cli, "_hoy", lambda: date(2026, 12, 29))  # se vende hasta el 2027-11-24
    monkeypatch.setattr(cli, "_tasas", lambda: None)  # sin tasas de cambio salvo que el test las ponga
    monkeypatch.setattr(cli, "PAUSA_PAGINAS", (0.0, 0.0))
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


def test_excluye_escalas_que_requieren_visa(entorno):
    FuenteFalsa.via = "MIA"
    datos = json.loads(entorno.invoke(cli.app, [*ARGS, "--json"]).output)
    assert datos["opciones"] == []
    assert datos["descartados_por_visa"] > 0


def test_incluir_con_visa_las_muestra_marcadas(entorno):
    FuenteFalsa.via = "MIA"
    datos = json.loads(entorno.invoke(cli.app, [*ARGS, "--json", "--incluir-con-visa"]).output)
    assert datos["opciones"][0]["migracion"] == "requiere_visa"
    assert any("US" in n for n in datos["opciones"][0]["notas_migracion"])


def test_informa_requisito_del_destino(entorno):
    datos = json.loads(entorno.invoke(cli.app, [*ARGS, "--json"]).output)
    assert datos["destinos"]["NRT"]["estado"] == "requiere_visa"


def test_dias_como_lista(entorno):
    args = [
        "matriz",
        "CLO",
        "NRT",
        "--desde",
        "2027-03-01",
        "--hasta",
        "2027-05-10",
        "--dias",
        "15,20,30",
        "--max-consultas",
        "200",
        "--pausa",
        "0",
        "--json",
        "--top",
        "50",
    ]
    datos = json.loads(entorno.invoke(cli.app, args).output)
    duraciones = {
        (date.fromisoformat(o["regreso"]) - date.fromisoformat(o["ida"])).days for o in datos["opciones"]
    }
    assert duraciones == {15, 20, 30}


def test_sin_perfil_pide_configurarlo(entorno, tmp_path):
    (tmp_path / "perfil.json").unlink()
    r = entorno.invoke(cli.app, [*ARGS, "--json"])
    assert r.exit_code == 2
    assert "viajes perfil" in r.output


def test_perfil_guarda_nacionalidad_y_visas(entorno, tmp_path):
    r = entorno.invoke(cli.app, ["perfil", "--nacionalidad", "co", "--visa", "us"])
    assert r.exit_code == 0, r.output
    assert json.loads((tmp_path / "perfil.json").read_text(encoding="utf-8")) == {
        "nacionalidad": "CO",
        "visas": ["US"],
    }


def test_desbloquear_levanta_el_cortacircuito(entorno):
    FuenteFalsa.bloquear_en = 1
    assert entorno.invoke(cli.app, [*ARGS, "--json", "--sin-cache"]).exit_code == 3
    FuenteFalsa.bloquear_en = None
    assert entorno.invoke(cli.app, [*ARGS, "--json", "--sin-cache"]).exit_code == 3  # sigue bloqueada

    r = entorno.invoke(cli.app, ["desbloquear", "google_flights"])
    assert r.exit_code == 0, r.output
    assert entorno.invoke(cli.app, [*ARGS, "--json", "--sin-cache"]).exit_code == 0


def test_pide_solo_escalas_viables_para_el_pasaporte(entorno):
    entorno.invoke(cli.app, [*ARGS, "--json"])
    conexiones = FuenteFalsa.consultas[0].conexiones
    assert "MAD" in conexiones and "MIA" not in conexiones


def test_incluir_con_visa_no_restringe_escalas(entorno):
    entorno.invoke(cli.app, [*ARGS, "--json", "--incluir-con-visa"])
    assert FuenteFalsa.consultas[0].conexiones is None


ESCALAS = [
    "escalas",
    "BOG",
    "NRT",
    "--ida",
    "2027-03-07",
    "--regreso",
    "2027-03-22",
    "--dias",
    "1-3",
    "--hubs",
    "MAD,JFK",
    "--pausa",
    "0",
    "--json",
]


def test_escalas_compara_con_el_directo_y_omite_hubs_con_visa_de_entrada(entorno):
    r = entorno.invoke(cli.app, ESCALAS)
    assert r.exit_code == 0, r.output
    datos = json.loads(r.output)
    assert [c["hub"] for c in datos["combinaciones"]] == ["MAD"]
    assert datos["hubs_con_visa"] == ["JFK"]
    assert not any("JFK" in (c.origen, c.destino) for c in FuenteFalsa.consultas)
    c = datos["combinaciones"][0]
    assert c["precio"] == c["tiquete1"]["precio"] + c["tiquete2"]["precio"]
    assert datos["directo"]["precio"] == 5_007_000


MEJOR = [
    "mejor",
    "BOG",
    "NRT",
    "--desde",
    "2027-03-01",
    "--hasta",
    "2027-03-31",
    "--dias",
    "15",
    "--dias-hub",
    "1-2",
    "--hubs",
    "MAD,JFK",
    "--max-consultas",
    "30",
    "--pausa",
    "0",
    "--json",
]


def test_mejor_mezcla_directos_y_stopovers_ordenados_por_precio(entorno):
    FuenteFalsa.precio_ruta = {("BOG", "MAD"): 1_000_000, ("MAD", "NRT"): 1_500_000}
    r = entorno.invoke(cli.app, MEJOR)
    assert r.exit_code == 0, r.output
    datos = json.loads(r.output)
    opciones = datos["opciones"]
    precios = [o["precio"] for o in opciones]
    assert precios == sorted(precios)
    assert opciones[0]["tipo"] == "stopover" and opciones[0]["hub"] == "MAD"
    assert any(o["tipo"] == "directo" for o in opciones)
    # el stopover se prueba en la fecha más barata de la matriz (la primera ida)
    assert opciones[0]["tiquete1"]["ida"] == "2027-03-01"
    assert datos["hubs_con_visa"] == ["JFK"]
    assert datos["consultas_red"] <= 30


class PreciosFalsos:
    def __init__(self, token, **_):
        assert token == "tok"

    def minimo(self, origen, destino, mes):
        return {"IST": Decimal(1_000_000)}.get(origen if destino == "NRT" else destino, Decimal(9_000_000))


def test_mejor_con_prefiltro_solo_confirma_en_google_los_hubs_mas_baratos(entorno, monkeypatch):
    monkeypatch.setenv("TRAVELPAYOUTS_TOKEN", "tok")
    monkeypatch.setattr(cli, "Travelpayouts", PreciosFalsos)
    r = entorno.invoke(cli.app, [*MEJOR[:-1], "--hubs", "MAD,CDG,IST", "--hubs-google", "1", "--json"])
    assert r.exit_code == 0, r.output
    hubs_en_google = {x for c in FuenteFalsa.consultas for x in (c.origen, c.destino)} - {"BOG", "NRT"}
    assert hubs_en_google == {"IST"}
    assert any("IST" in linea for linea in json.loads(r.output)["prefiltro"])


class SerpApiFalsa(FuenteFalsa):
    nombre = "serpapi"
    libres = 250

    def disponibles(self):
        return self.libres

    def calendario(self, c):  # todo a 6 M salvo el 9 de marzo
        FuenteFalsa.calendarios.append(c)
        idas = [c.desde + timedelta(days=i) for i in range((c.hasta - c.desde).days + 1)]
        return {ida: Decimal(5_000_000 if ida == date(2027, 3, 9) else 6_000_000) for ida in idas}

    def __init__(self, key, **_):
        super().__init__()
        assert key == "k"


def test_con_key_de_serpapi_busca_por_serpapi(entorno, monkeypatch):
    monkeypatch.setenv("SERPAPI_KEY", "k")
    monkeypatch.setattr(cli, "SerpApi", SerpApiFalsa)
    monkeypatch.setattr(cli, "GoogleFlights", None)  # si se usara, fallaría
    r = entorno.invoke(cli.app, [*ARGS, "--json"])
    assert r.exit_code == 0, r.output
    assert json.loads(r.output)["opciones"][0]["fuente"] == "serpapi"


def test_mejor_muestra_columna_y_avisos_de_visa(entorno):
    FuenteFalsa.via = "ADD"  # Etiopía: tránsito sin dato
    r = entorno.invoke(cli.app, [*MEJOR[:-1]])
    assert r.exit_code == 0, r.output
    assert "Visa" in r.output
    assert "ET:" in r.output


def test_comando_visas_lista_por_categorias(entorno):
    r = entorno.invoke(cli.app, ["visas", "--json"])
    assert r.exit_code == 0, r.output
    listas = json.loads(r.output)
    assert "ES" in [x["pais"] for x in listas["sin_visa"]]
    assert "JP" in [x["pais"] for x in listas["con_visa"]]
    assert {"pais": "CN", "transito": "libre"} in [
        {k: x[k] for k in ("pais", "transito")} for x in listas["escala"]
    ]


def test_mejor_agrupa_opciones_por_lista_de_visa(entorno):
    FuenteFalsa.via = "PEK"  # Pekín: conexión sin salir hasta 24 h, entrar exige visa
    r = entorno.invoke(cli.app, MEJOR)
    assert r.exit_code == 0, r.output
    listas = {o["lista"] for o in json.loads(r.output)["opciones"]}
    assert "escala" in listas
    r = entorno.invoke(cli.app, MEJOR[:-1])
    assert "Solo escala sin salir del aeropuerto" in r.output


def test_mejor_con_visa_no_tapa_la_opcion_sin_visa_de_las_mismas_fechas(entorno):
    FuenteFalsa.vias = ["MIA", "MAD"]  # la más barata pasa por EE. UU.
    r = entorno.invoke(cli.app, [*MEJOR, "--incluir-con-visa"])
    assert r.exit_code == 0, r.output
    listas = {o["lista"] for o in json.loads(r.output)["opciones"] if o["tipo"] == "directo"}
    assert {"con_visa", "sin_visa"} <= listas


class GrafoFalso:
    """Precios orientativos sintéticos: BOG→MEX solo tiene dato en otra fecha (mes=None)."""

    PRECIOS = {
        ("BOG", "NRT"): 3_000_000,  # tiquete único: sus conexiones no se conocen
        ("BOG", "MAD"): 4_000_000,
        ("MAD", "NRT"): 3_000_000,
        ("MEX", "NRT"): 4_000_000,
        ("BOG", "IST"): 5_000_000,
        ("IST", "NRT"): 3_500_000,
        ("BOG", "LHR"): 2_000_000,
        ("LHR", "NRT"): 2_000_000,
    }

    def __init__(self, token, **_):
        assert token == "tok"

    def minimo(self, origen, destino, mes):
        if (origen, destino) == ("BOG", "MEX"):
            return Decimal(1_000_000) if mes is None else None
        p = self.PRECIOS.get((origen, destino))
        return Decimal(p) if p else None


def test_grafo_agrupa_caminos_por_lista_de_visa_y_marca_aproximados(entorno, monkeypatch):
    monkeypatch.setenv("TRAVELPAYOUTS_TOKEN", "tok")
    monkeypatch.setattr(cli, "Travelpayouts", GrafoFalso)
    args = ["grafo", "BOG", "NRT", "--meses", "2027-10", "--hubs", "MAD,MEX,IST,LHR"]
    r = entorno.invoke(cli.app, [*args, "--json"])
    assert r.exit_code == 0, r.output
    por_camino = {tuple(c["nodos"]): c for c in json.loads(r.output)["meses"]["2027-10"]["caminos"]}
    assert por_camino["BOG", "MAD", "NRT"]["lista"] == "sin_visa"
    assert por_camino["BOG", "NRT"]["lista"] == "sin_dato"  # puede conectar por EE. UU.
    assert por_camino["BOG", "MEX", "NRT"]["lista"] == "en_linea"  # prerregistro de México
    assert por_camino["BOG", "MEX", "NRT"]["aproximado"] is True
    assert por_camino["BOG", "LHR", "NRT"]["lista"] == "con_visa"  # stopover = entrar al Reino Unido
    assert [p["aerolinea"] for p in por_camino["BOG", "IST", "NRT"]["programas"]] == ["Turkish Airlines"]
    r = entorno.invoke(cli.app, args)
    assert r.exit_code == 0, r.output
    assert "BOG → MEX → NRT" in r.output and "Turkish Airlines" in r.output
    assert "--hubs MEX,MAD,IST" in r.output  # sugerencia por precio, sin hubs con visa consular


def test_grafo_sin_token_explica_que_falta(entorno):
    r = entorno.invoke(cli.app, ["grafo", "BOG", "NRT", "--meses", "2027-10"])
    assert r.exit_code == 2
    assert "TRAVELPAYOUTS_TOKEN" in r.output


def test_mejor_resume_fechas_flexibles_por_lista(entorno):
    r = entorno.invoke(cli.app, MEJOR)
    assert r.exit_code == 0, r.output
    datos = json.loads(r.output)
    flex = datos["flexibles"]["sin_visa"]
    claves = [(f["duracion"], f["semana"]) for f in flex]
    assert len(flex) >= 2 and len(claves) == len(set(claves))
    for f in flex:
        assert date.fromisoformat(f["semana"]).weekday() == 0  # semanas de lunes a domingo
        assert f["duracion"] == 15
        en_su_semana = [
            o["precio"]
            for o in datos["opciones"]
            if o["lista"] == "sin_visa"
            and o["tipo"] == "directo"
            and 0 <= (date.fromisoformat(o["ida"]) - date.fromisoformat(f["semana"])).days < 7
        ]
        assert all(f["precio"] <= p for p in en_su_semana)
    r = entorno.invoke(cli.app, MEJOR[:-1])
    assert "Fechas flexibles" in r.output


def test_mejor_avisa_programa_de_stopover_de_la_aerolinea_del_tiquete(entorno):
    FuenteFalsa.via, FuenteFalsa.aerolineas = "IST", ["Turkish Airlines"]
    r = entorno.invoke(cli.app, MEJOR)
    assert r.exit_code == 0, r.output
    assert json.loads(r.output)["opciones"][0]["programas"] == ["Turkish Airlines"]
    r = entorno.invoke(cli.app, MEJOR[:-1])
    assert "★ Turkish Airlines" in r.output


def test_stopovers_no_regresan_despues_de_hasta(entorno):
    FuenteFalsa.por_dia = -1000  # lo más barato queda al final del rango, pegado a --hasta
    r = entorno.invoke(cli.app, MEJOR)
    assert r.exit_code == 0, r.output
    a_hubs = [c for c in FuenteFalsa.consultas if c.destino != "NRT" or c.origen != "BOG"]
    assert a_hubs, "debió probar stopovers"
    assert all(c.fecha_regreso <= date(2027, 3, 31) for c in a_hubs)


def test_mejor_no_gasta_consultas_en_fechas_que_aun_no_se_venden(entorno):
    args = [*MEJOR]
    args[args.index("--desde") + 1], args[args.index("--hasta") + 1] = "2027-11-01", "2027-12-20"
    r = entorno.invoke(cli.app, args)
    assert r.exit_code == 0, r.output
    assert FuenteFalsa.consultas
    assert all(c.fecha_regreso <= date(2027, 11, 24) for c in FuenteFalsa.consultas)
    assert "2027-11-24" in r.stderr and "2027-01-24" in r.stderr  # hasta dónde y cuándo buscar el resto
    json.loads(r.stdout)


def test_matriz_rechaza_un_rango_que_aun_no_se_vende(entorno):
    args = [*ARGS]
    args[args.index("--desde") + 1], args[args.index("--hasta") + 1] = "2027-12-01", "2027-12-20"
    r = entorno.invoke(cli.app, args)
    assert r.exit_code == 2
    assert "2027-01-05" in r.output  # el 1-dic sale a la venta 330 días antes
    assert not FuenteFalsa.consultas


def test_con_serpapi_no_pide_mas_de_lo_que_queda_de_cuota(entorno, monkeypatch):
    monkeypatch.setenv("SERPAPI_KEY", "k")
    monkeypatch.setattr(cli, "SerpApi", SerpApiFalsa)
    monkeypatch.setattr(SerpApiFalsa, "libres", 4)
    r = entorno.invoke(cli.app, MEJOR)
    assert r.exit_code == 0, r.output
    assert 0 < len(FuenteFalsa.consultas) <= 4
    assert "quedan 4" in r.stderr


def test_con_serpapi_sin_cuota_no_busca(entorno, monkeypatch):
    monkeypatch.setenv("SERPAPI_KEY", "k")
    monkeypatch.setattr(cli, "SerpApi", SerpApiFalsa)
    monkeypatch.setattr(SerpApiFalsa, "libres", 0)
    r = entorno.invoke(cli.app, MEJOR)
    assert r.exit_code == 3
    assert not FuenteFalsa.consultas


PROGRAMA = [
    "programa",
    "BOG",
    "NRT",
    "--hub",
    "IST",
    "--aerolinea",
    "TK",
    "--ida",
    "2027-03-01",
    "--regreso",
    "2027-03-16",
    "--dias",
    "2,3",
    "--json",
]


def test_programa_compara_parar_en_el_hub_con_el_mismo_tiquete_sin_parar(entorno, monkeypatch):
    monkeypatch.setenv("SERPAPI_KEY", "k")
    monkeypatch.setattr(cli, "SerpApi", SerpApiFalsa)
    FuenteFalsa.via, FuenteFalsa.aerolineas = "PTY", ["Turkish Airlines"]
    r = entorno.invoke(cli.app, PROGRAMA)
    assert r.exit_code == 0, r.output
    d = json.loads(r.stdout)
    assert [(c.escala_en, c.fecha_escala) for c in FuenteFalsa.consultas] == [
        (None, None),
        ("IST", date(2027, 3, 3)),
        ("IST", date(2027, 3, 4)),
    ]
    assert all(c.aerolineas == ["TK"] for c in FuenteFalsa.consultas)
    assert [o["dias"] for o in d["opciones"]] == [2, 3]
    assert d["opciones"][0]["diferencia"] == 200_000
    assert d["opciones"][0]["sale_del_hub"] == "2027-03-03"
    assert d["opciones"][0]["lista"] == "sin_visa"  # Panamá y Turquía no piden visa a colombianos
    assert d["programas"][0]["aerolinea"] == "Turkish Airlines"


def test_programa_necesita_serpapi(entorno):
    r = entorno.invoke(cli.app, PROGRAMA)
    assert r.exit_code == 2
    assert "SERPAPI_KEY" in r.output
    assert not FuenteFalsa.consultas


def test_mejor_ordena_fechas_con_el_calendario_solo_si_no_filtra_escalas(entorno, monkeypatch):
    # sin la pausa real de SerpApi entre consultas (haría el test lento)
    monkeypatch.setattr(cli, "_fuente_vuelos", lambda ruta, pausa, *_: (SerpApiFalsa("k"), (0.0, 0.0)))
    args = [*MEJOR, "--sin-cache"]
    args[args.index("--max-consultas") + 1] = "20"

    def correr(*extra):
        FuenteFalsa.consultas, FuenteFalsa.calendarios = [], []
        r = entorno.invoke(cli.app, [*args, *extra])
        assert r.exit_code == 0, r.output
        directos = [c.fecha_ida for c in FuenteFalsa.consultas if (c.origen, c.destino) == ("BOG", "NRT")]
        return len(FuenteFalsa.calendarios), directos[0]

    # el calendario de SerpApi ignora exclude_conns (verificado el 29-dic-2026): con escalas filtradas
    # por visa ordenaría las fechas por rutas que no puedes tomar
    assert correr() == (0, date(2027, 3, 1))
    assert correr("--incluir-con-visa") == (1, date(2027, 3, 9))
    assert correr("--incluir-con-visa", "--sin-calendario") == (0, date(2027, 3, 1))


def test_ciudad_de_varios_aeropuertos_pide_serpapi(entorno, monkeypatch):
    args = [*ARGS]
    args[args.index("NRT")] = "TYO"
    r = entorno.invoke(cli.app, args)
    assert r.exit_code == 2 and "SerpApi" in r.output
    assert FuenteFalsa.consultas == []
    monkeypatch.setenv("SERPAPI_KEY", "k")
    monkeypatch.setattr(cli, "SerpApi", SerpApiFalsa)
    r = entorno.invoke(cli.app, [*args, "--json"])
    assert r.exit_code == 0, r.output
    assert {c.destino for c in FuenteFalsa.consultas} == {"TYO"}  # una sola búsqueda por fecha


def test_historial_muestra_minimo_maximo_y_ultimo_de_lo_buscado(entorno):
    assert entorno.invoke(cli.app, ARGS).exit_code == 0
    r = entorno.invoke(cli.app, ["historial", "CLO", "NRT", "--json"])
    assert r.exit_code == 0, r.output
    h = json.loads(r.output)
    assert len(h["serie"]) == 6  # una fila por consulta de la matriz
    assert h["min"]["precio"] == min(f["precio"] for f in h["serie"]) == 5_001_000
    assert h["max"]["precio"] == max(f["precio"] for f in h["serie"])
    assert h["ultimo"] == h["serie"][-1]
    r = entorno.invoke(cli.app, ["historial", "CLO", "NRT", "--ida", "2027-03-01", "--json"])
    assert {f["fecha_ida"] for f in json.loads(r.output)["serie"]} == {"2027-03-01"}
    r = entorno.invoke(cli.app, ["historial", "CLO", "NRT"])
    assert r.exit_code == 0 and "5.001.000" in r.output
    r = entorno.invoke(cli.app, ["historial", "BOG", "MAD", "--json"])
    assert json.loads(r.output) == {"min": None, "max": None, "ultimo": None, "serie": []}


ESTRATEGIAS = [
    "estrategias",
    "BOG",
    "NRT",
    "--ida",
    "2027-10-17",
    "--regreso",
    "2027-11-16",
    "--hubs",
    "MAD",
    "--dias",
    "2",
    "--pausa",
    "0",
]


def test_estrategias_compara_todo_contra_la_ida_y_vuelta_con_advertencias(entorno, monkeypatch):
    r = entorno.invoke(cli.app, [*ESTRATEGIAS, "--regreso-desde", "KIX"])
    assert r.exit_code == 2 and "SerpApi" in r.output  # el open-jaw de un tiquete es multi-ciudad
    monkeypatch.setattr(cli, "_fuente_vuelos", lambda ruta, pausa, *_: (SerpApiFalsa("k"), (0.0, 0.0)))
    monkeypatch.setenv("SERPAPI_KEY", "k")
    r = entorno.invoke(cli.app, [*ESTRATEGIAS, "--regreso-desde", "KIX", "--json"])
    assert r.exit_code == 0, r.output
    d = json.loads(r.output)
    por = {(o["estrategia"], o["regreso_desde"] or o["hub"]): o for o in d["opciones"]}
    assert set(por) == {
        ("ida_vuelta", None),
        ("dos_sencillos", None),
        ("dos_sencillos", "KIX"),
        ("open_jaw", "KIX"),
        ("stopover", "MAD"),
    }
    base = por[("ida_vuelta", None)]["precio"]
    assert d["base"] == base
    assert all(o["diferencia"] == o["precio"] - base for o in d["opciones"])
    assert por[("stopover", "MAD")]["advertencias"] and por[("open_jaw", "KIX")]["advertencias"]
    assert [t["origen"] for t in por[("stopover", "MAD")]["tiquetes"]] == ["BOG", "MAD"]
    assert {o["lista"] for o in d["opciones"]} == {"sin_visa"}
    assert all(o["tramites"][0]["pais"] == "JP" for o in d["opciones"]) and d["vale_la_pena"] == []
    r = entorno.invoke(cli.app, ESTRATEGIAS)  # sin open-jaw, también la tabla
    assert r.exit_code == 0, r.output
    assert "Stopover en MAD" in r.output and "⚠" in r.output


def test_la_matriz_advierte_el_autotransbordo(entorno, monkeypatch):
    FuenteFalsa.vias = ["LGW"]
    original = FuenteFalsa._vuelo

    def con_cambio(self, c, salida, via, extra):  # llega a LGW y sale de LHR
        v = original(self, c, salida, via, extra)
        v.ida[1] = v.ida[1].model_copy(update={"origen": "LHR"})
        return Vuelo.model_validate(v.model_dump())

    monkeypatch.setattr(FuenteFalsa, "_vuelo", con_cambio)
    r = entorno.invoke(cli.app, [*ARGS, "--json", "--incluir-con-visa"])
    o = json.loads(r.output)["opciones"][0]
    assert o["autotransbordo"] and "LGW→LHR" in o["advertencias"][0]
    assert "Autotransbordo" in entorno.invoke(cli.app, [*ARGS, "--incluir-con-visa"]).output


def test_la_base_de_passport_index_se_renueva_sola_si_tiene_mas_de_7_dias(entorno, monkeypatch, tmp_path):
    bajadas = []

    def bajar(ruta):  # sintético, formato de passport-index-tidy-iso2.csv
        bajadas.append(ruta)
        filas = ["Passport,Destination,Requirement", "CO,KE,eta", "CO,MA,90", "US,KE,eta"]
        ruta.write_text("\n".join(filas) + "\n", encoding="utf-8")
        return 3

    monkeypatch.setattr(cli, "descargar_base", bajar)
    r = entorno.invoke(cli.app, ["visas", "--json"])  # no hay base: la baja sola
    d = json.loads(r.stdout)
    assert "KE" in {x["pais"] for x in d["en_linea"]} and "MA" in {x["pais"] for x in d["sin_visa"]}
    assert "JP" in {x["pais"] for x in d["con_visa"]}  # las curadas siguen
    entorno.invoke(cli.app, ["visas", "--json"])
    assert len(bajadas) == 1  # al día: no la vuelve a bajar
    hace_10 = datetime.combine(cli._hoy() - timedelta(days=10), datetime.min.time()).timestamp()
    os.utime(tmp_path / "passport_index.csv", (hace_10, hace_10))
    r = entorno.invoke(cli.app, ["visas", "--json"])
    assert len(bajadas) == 2 and "tenía 10 días" in r.stderr
    os.utime(tmp_path / "passport_index.csv", (hace_10, hace_10))

    def sin_red(ruta):
        raise OSError("sin red")

    monkeypatch.setattr(cli, "descargar_base", sin_red)
    r = entorno.invoke(cli.app, ["visas", "--json"])
    assert r.exit_code == 0 and "KE" in r.stdout and "No pude actualizar" in r.stderr  # usa la vieja
    monkeypatch.setattr(cli, "descargar_base", bajar)
    assert entorno.invoke(cli.app, ["visas", "--actualizar", "--json"]).exit_code == 0 and len(bajadas) == 3


def test_visa_dice_que_pide_el_destino_y_cada_escala_y_que_conviene(entorno):
    args = ["visa", "NRT", "--escalas", "MEX,PEK,LHR", "--stopover", "IST", "--salida", "2027-10-26"]
    r = entorno.invoke(cli.app, [*args, "--json"])
    assert r.exit_code == 0, r.output
    d = json.loads(r.output)
    por = {q["pais"]: q for q in d["requisitos"]}
    assert [q["pais"] for q in d["requisitos"]] == ["JP", "TR", "MX", "CN", "GB"]
    assert (por["JP"]["rol"], por["JP"]["estado"], por["JP"]["antes_de"]) == (
        "destino",
        "requiere_visa",
        "2027-10-12",
    )
    assert (por["CN"]["estado"], por["CN"]["salir"]) == ("libre", "requiere_visa")
    assert por["GB"]["estado"] == "requiere_visa"  # Reino Unido: visa aun sin salir del aeropuerto
    assert por["JP"]["costo"] == "gratis para colombianos" and "emb-japan" in por["JP"]["costo_fuente"]
    assert any("con visa vigente de US" in f for f in d["recomendaciones"])  # la de EE. UU. la exime
    assert por["MX"]["estado"] == "tramite" and por["TR"]["estado"] == "libre"
    assert any("no salgas del aeropuerto" in f for f in d["recomendaciones"]) and "oficial" in d["aviso"]
    r = entorno.invoke(cli.app, args)
    assert r.exit_code == 0 and "2027-10-12" in r.output and "no oficial" in r.output
    assert d["costo_total"] is None and "MX" in d["costo_sin_dato"]  # total solo si se conoce todo


def test_visa_suma_el_costo_de_todos_los_tramites_en_la_moneda_pedida(entorno, monkeypatch):
    monkeypatch.setattr(cli, "_tasas", lambda: {"USD": 1.0, "COP": 4000.0, "KRW": 1250.0})  # sintéticas
    args = ["visa", "NRT", "--stopover", "ICN", "--moneda", "COP"]
    d = json.loads(entorno.invoke(cli.app, [*args, "--json"]).output)
    assert (d["costo_total"], d["moneda"]) == (32_000, "COP")  # K-ETA 10.000 KRW; Japón gratis
    assert "32.000 COP" in entorno.invoke(cli.app, args).output


def test_mejor_dice_los_tramites_de_cada_opcion_y_si_vale_la_pena_la_visa(entorno, monkeypatch):
    FuenteFalsa.vias = ["MIA", "MAD", "PEK"]  # EE. UU. es la más barata (100.000 menos que Madrid)
    r = entorno.invoke(cli.app, [*MEJOR, "--incluir-con-visa"])
    assert "costo sin dato" in " ".join(json.loads(r.output)["vale_la_pena"])  # sin tasas no se suma
    monkeypatch.setattr(cli, "_tasas", lambda: {"USD": 1.0, "COP": 4000.0})  # sintéticas
    r = entorno.invoke(cli.app, [*MEJOR, "--incluir-con-visa"])
    assert r.exit_code == 0, r.output
    d = json.loads(r.output)
    por_lista = {o["lista"]: o for o in d["opciones"] if o["tipo"] == "directo"}
    paises = {t["pais"]: t for t in por_lista["con_visa"]["tramites"]}
    assert paises["JP"]["rol"] == "destino" and paises["JP"]["antes_de"]  # el destino va en todas
    assert (paises["US"]["rol"], paises["US"]["estado"]) == ("escala", "requiere_visa")
    assert [t["pais"] for t in por_lista["sin_visa"]["tramites"]] == ["JP"]
    assert por_lista["escala"]["tramites"][1]["salir"] == "requiere_visa"  # Pekín: no salir
    vale = " ".join(d["vale_la_pena"])
    assert "ahorras 100.000 COP" in vale and "US" in vale
    assert "740.000 COP" in vale and "no vale la pena" in vale  # visa de EE. UU.: 185 USD x 4000
    assert por_lista["con_visa"]["costo_tramites"] == 740_000  # Japón no cobra a colombianos
    assert "no salgas del aeropuerto" in vale  # la de Pekín cuesta más, pero se dice qué pide
    r = entorno.invoke(cli.app, [*MEJOR[:-1], "--incluir-con-visa"])
    assert "¿Vale la pena?" in r.output and "Trámites:" in r.output


def test_pasaporte_se_guarda_cifrado_y_llena_el_borrador_de_documentos(entorno, monkeypatch, tmp_path):
    clave = Fernet.generate_key()
    monkeypatch.setattr(cli, "_clave", lambda: clave)  # sin tocar el llavero real
    datos = "Ana\nPérez\nAB1234567\n1990-05-01\n2028-01-10\n"  # sintéticos
    r = entorno.invoke(cli.app, ["pasaporte"], input=datos)
    assert r.exit_code == 0, r.output
    archivo = tmp_path / "pasaporte.enc"
    assert archivo.exists() and b"AB1234567" not in archivo.read_bytes()
    r = entorno.invoke(cli.app, ["pasaporte", "--ver"])
    assert "***567" in r.output and "AB1234567" not in r.output and "2028-01-10" in r.output
    args = ["documentos", "NRT", "--ida", "2027-10-26", "--regreso", "2027-11-15"]
    d = json.loads(entorno.invoke(cli.app, [*args, "--json"]).output)
    assert d["borrador"]["Pasaporte"] == "AB1234567" and d["lista"] and "6 meses" in d["pasaporte"]
    r = entorno.invoke(cli.app, args)
    assert r.exit_code == 0 and "[ ]" in r.output and "no envía formularios" in r.output
    r = entorno.invoke(cli.app, ["visa", "NRT", "--salida", "2027-10-26", "--regreso", "2027-11-15"])
    assert "6 meses" in r.output
    assert entorno.invoke(cli.app, ["pasaporte", "--borrar"]).exit_code == 0 and not archivo.exists()


def test_revisar_dice_si_las_reglas_y_paginas_del_viaje_estan_al_dia(entorno, monkeypatch):
    paginas = {}
    monkeypatch.setattr(cli, "huella_pagina", lambda url: paginas.setdefault(url, "v1"))  # sin red
    args = ["revisar", "NRT", "--escalas", "PEK", "--stopover", "IST"]
    d = json.loads(entorno.invoke(cli.app, [*args, "--json"]).output)
    por = {x["nombre"]: x for x in d["revisiones"]}
    assert [x["rol"] for x in d["revisiones"]][:3] == ["destino", "stopover", "escala"]
    assert por["JP"]["estado"] == "al_dia" and por["Turkish Airlines"]["rol"] == "programa"
    assert d["al_dia"] is True
    for url in por["JP"]["fuentes"]:
        paginas[url] = "v2"  # la página oficial de Japón cambió
    d = json.loads(entorno.invoke(cli.app, [*args, "--json"]).output)
    assert d["al_dia"] is False and "cambió" in " ".join(d["revisiones"][0]["motivos"])
    monkeypatch.setattr(cli, "_hoy", lambda: date(2027, 6, 1))  # cinco meses después
    r = entorno.invoke(cli.app, [*args, "--sin-red"])
    assert r.exit_code == 0 and "verificada hace" in r.output and "actualizar-viaje" in r.output


def test_revisar_pide_segunda_opinion_a_travel_buddy_si_hay_clave(entorno, monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "huella_pagina", lambda url: "v1")  # sin red
    preguntados = []

    def pedir(cuerpo, clave):
        preguntados.append(cuerpo["destination"])
        return {"data": {"visa_rules": {"primary_rule": {"name": "Visa-free", "color": "green"}}}}

    monkeypatch.setattr(cli, "pedir_travelbuddy", pedir)
    args = ["revisar", "NRT", "--stopover", "IST", "--json"]
    d = json.loads(entorno.invoke(cli.app, args).output)
    assert preguntados == [] and d["travelbuddy"] == {}  # sin RAPIDAPI_KEY no pregunta
    monkeypatch.setenv("RAPIDAPI_KEY", "k")
    d = json.loads(entorno.invoke(cli.app, args).output)
    assert preguntados == ["JP", "TR"] and d["travelbuddy"]["JP"] == "libre"  # los programas no son países
    assert "Travel Buddy (no oficial)" in " ".join(d["revisiones"][0]["motivos"])
    assert (tmp_path / "travelbuddy.json").exists()
