import io
import urllib.error
from datetime import date

from viajes.fuentes.travelbuddy import entrada


def respuesta(color, nombre="Visa required"):
    """Sintética, con la forma de la respuesta real de POST /v2/visa/check (recortada)."""
    return {"data": {"visa_rules": {"primary_rule": {"name": nombre, "color": color}}}, "meta": {}}


def error_http(codigo):
    return urllib.error.HTTPError("https://x.test", codigo, "error", {}, io.BytesIO(b"{}"))


def test_traduce_el_color_a_entrada_y_pregunta_una_vez_al_dia(tmp_path):
    pedidas = []
    colores = {"JP": "red", "TR": "green", "KE": "yellow", "IN": "blue"}

    def pedir(cuerpo, clave):
        pedidas.append(cuerpo["destination"])
        return respuesta(colores[cuerpo["destination"]])

    cache, hoy = tmp_path / "tb.json", date(2027, 1, 1)
    datos, aviso = entrada("CO", list(colores), "k", cache, hoy, pedir)
    assert datos == {"JP": "requiere_visa", "TR": "libre", "KE": "tramite", "IN": "tramite"}
    assert aviso is None
    assert entrada("CO", ["JP"], "k", cache, hoy, pedir)[0] == {"JP": "requiere_visa"}
    assert len(pedidas) == 4  # el mismo día sale de la caché
    entrada("CO", ["JP"], "k", cache, date(2027, 1, 2), pedir)
    assert len(pedidas) == 5  # al día siguiente se vuelve a preguntar: no se muestra lo de ayer como actual


def test_al_primer_bloqueo_deja_de_preguntar_y_dice_por_que(tmp_path):
    pedidas = []

    def pedir(cuerpo, clave):
        pedidas.append(cuerpo["destination"])
        if cuerpo["destination"] == "TR":
            raise error_http(429)
        return respuesta("red")

    datos, aviso = entrada("CO", ["JP", "TR", "KE"], "k", tmp_path / "tb.json", date(2027, 1, 1), pedir)
    assert datos == {"JP": "requiere_visa"} and pedidas == ["JP", "TR"]  # no insiste con KE
    assert "cuota" in aviso


def test_un_error_dentro_de_un_200_salta_ese_pais(tmp_path):
    def pedir(cuerpo, clave):
        if cuerpo["destination"] == "XX":
            return {"error": True, "message": "Unknown destination"}
        return respuesta("green")

    datos, aviso = entrada("CO", ["XX", "TR"], "k", tmp_path / "tb.json", date(2027, 1, 1), pedir)
    assert datos == {"TR": "libre"} and aviso is None
