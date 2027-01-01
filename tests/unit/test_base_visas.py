from viajes.dominio.modelos import Perfil
from viajes.visas.base import leer
from viajes.visas.evaluador import Evaluador

# sintético: mismo formato que passport-index-tidy-iso2.csv (Passport, Destination, Requirement)
CSV = """Passport,Destination,Requirement
CO,TH,e-visa
CO,MA,90
CO,JP,visa required
CO,QA,visa on arrival
CO,KE,eta
CO,CO,-1
CO,XK,no admission
US,TH,30
"""


def test_la_base_traduce_passport_index_al_vocabulario_de_las_reglas(tmp_path):
    ruta = tmp_path / "passport_index.csv"
    ruta.write_text(CSV, encoding="utf-8")
    base = leer(ruta, "CO")
    assert set(base) == {"TH", "MA", "JP", "QA", "KE", "XK"}
    resumen = {p: (r["entrada"], r.get("tramite"), r["transito"]) for p, r in base.items()}
    assert resumen["TH"] == ("tramite", "evisa", "sin_dato")
    assert resumen["KE"] == ("tramite", "autorizacion", "sin_dato")
    assert resumen["QA"] == ("tramite", "visa_llegada", "sin_dato")
    assert resumen["JP"] == ("requiere_visa", "consular", "sin_dato")
    assert resumen["XK"][0] == "requiere_visa"
    assert resumen["MA"] == ("libre", None, "libre")  # si entras sin visa, la escala también es libre
    assert "90 días" in base["MA"]["nota"] and base["MA"]["fuente"].startswith("https://")
    assert leer(tmp_path / "no_existe.csv", "CO") == {}


def test_las_reglas_curadas_mandan_sobre_la_base(tmp_path):
    ruta = tmp_path / "passport_index.csv"
    ruta.write_text(CSV, encoding="utf-8")
    ev = Evaluador(Perfil(nacionalidad="CO"), base=leer(ruta, "CO"))
    assert ev.destino("NBO").estado == "tramite"  # Kenia (ETA) solo está en la base
    assert ev.destino("RAK").estado == "libre"  # Marrakech (MA), solo en la base
    assert "emb-japan" in ev.reglas["JP"]["fuente"]  # Japón curado, no el de la base
    assert Evaluador(Perfil(nacionalidad="CO")).destino("RAK").estado == "sin_dato"
