from datetime import date

from viajes.fuentes.paginas import huella
from viajes.servicios.vigencia import revisar_paginas
from viajes.visas.vigencia import revisar

HOY = date(2027, 1, 1)
# reglas sintéticas con el formato de reglas.toml
JP = {
    "entrada": "requiere_visa",
    "fuente": "https://jp.test",
    "costo_fuente": "https://jp.test/faq",
    "verificado_en": date(2026, 12, 20),
}
GB = {"entrada": "requiere_visa", "fuente": "https://gb.test", "verificado_en": date(2026, 6, 1)}
TR = {"entrada": "libre", "fuente": "https://tr.test", "verificado_en": date(2026, 12, 20)}
BASE = {
    "TR": {"entrada": "tramite", "fuente": "https://pi.test"},
    "KE": {"entrada": "tramite", "fuente": "https://pi.test"},
}


def test_marca_para_revisar_lo_viejo_lo_que_choca_con_passport_index_y_lo_que_cambio():
    items = [
        ("JP", "destino", JP),
        ("GB", "escala", GB),
        ("TR", "stopover", TR),
        ("KE", "escala", None),
        ("XX", "escala", None),
    ]
    paginas = {"https://jp.test": "igual", "https://jp.test/faq": "no_se_pudo", "https://gb.test": "cambio"}
    r = {x.nombre: x for x in revisar(items, BASE, HOY, paginas)}
    assert r["JP"].estado == "revisar" and "ábrela tú" in r["JP"].motivos[0]  # no se pudo confirmar sola
    assert r["JP"].fuentes == ["https://jp.test", "https://jp.test/faq"]
    gb = " ".join(r["GB"].motivos)
    assert "hace 214 días" in gb and "cambió" in gb
    assert "Passport Index" in r["TR"].motivos[0]  # la base dice otra cosa que la curada
    assert "solo Passport Index" in r["KE"].motivos[0] and r["XX"].motivos == ["sin regla para este país"]
    assert (
        revisar(
            [("JP", "destino", JP)], BASE, HOY, {"https://jp.test": "igual", "https://jp.test/faq": "nueva"}
        )[0].estado
        == "al_dia"
    )


def test_la_huella_de_una_pagina_avisa_cambios_hasta_que_la_regla_se_vuelve_a_verificar(tmp_path):
    ruta, contenido = tmp_path / "huellas.json", {"https://x.test": "v1"}
    leer = lambda url: contenido[url]  # noqa: E731
    verificada = {"https://x.test": date(2026, 12, 20)}
    assert revisar_paginas(verificada, ruta, HOY, leer) == {"https://x.test": "nueva"}
    assert revisar_paginas(verificada, ruta, HOY, leer) == {"https://x.test": "igual"}
    contenido["https://x.test"] = "v2"
    assert revisar_paginas(verificada, ruta, HOY, leer) == {"https://x.test": "cambio"}
    assert revisar_paginas(verificada, ruta, HOY, leer) == {"https://x.test": "cambio"}  # sigue avisando
    reverificada = {"https://x.test": date(2027, 1, 2)}  # alguien la revisó y actualizó la regla
    assert revisar_paginas(reverificada, ruta, date(2027, 1, 2), leer) == {"https://x.test": "nueva"}
    assert revisar_paginas(reverificada, ruta, date(2027, 1, 3), leer) == {"https://x.test": "igual"}

    def bloqueada(url):
        raise OSError("HTTP 403")

    assert revisar_paginas(verificada, ruta, HOY, bloqueada) == {"https://x.test": "no_se_pudo"}


def test_la_huella_ignora_scripts_estilos_y_espacios_y_toma_el_pdf_entero():
    def pagina(html):
        return lambda url: html.encode()

    a = huella("u", pagina("<html><script>var t=1</script><p>Visa  requerida</p></html>"))
    b = huella("u", pagina("<html><script>var t=2</script><style>p{}</style><p>Visa requerida</p>\n</html>"))
    assert a == b != huella("u", pagina("<p>Sin visa</p>"))
    assert huella("u", lambda url: b"%PDF-1.7 a") != huella("u", lambda url: b"%PDF-1.7 b")


def test_travel_buddy_es_una_segunda_opinion_que_tambien_respeta_acepta_base():
    items = [("JP", "destino", JP), ("TR", "stopover", {**TR, "acepta_base": "tramite"})]
    otra = {"JP": "tramite", "TR": "tramite"}
    r = {x.nombre: x for x in revisar(items, {}, HOY, {}, otra)}
    assert r["JP"].motivos == [
        "Travel Buddy (no oficial) dice entrada «tramite» y la regla curada «requiere_visa»"
    ]
    assert r["TR"].estado == "al_dia"  # diferencia ya verificada a mano


def test_una_diferencia_con_passport_index_ya_verificada_no_vuelve_a_alertar():
    qa = {**TR, "acepta_base": "tramite"}  # ya se revisó: Passport Index llama así a la exención al llegar
    assert revisar([("TR", "escala", qa)], BASE, HOY, {"https://tr.test": "igual"})[0].estado == "al_dia"
    otra = {"TR": {"entrada": "requiere_visa", "fuente": "https://pi.test"}}  # si la base cambia, alerta
    assert revisar([("TR", "escala", qa)], otra, HOY, {"https://tr.test": "igual"})[0].estado == "revisar"
