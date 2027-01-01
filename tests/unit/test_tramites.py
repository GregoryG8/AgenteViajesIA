from datetime import date
from decimal import Decimal

from viajes.dominio.modelos import Pasaporte, Perfil
from viajes.visas.evaluador import Evaluador
from viajes.visas.tramites import (
    analizar,
    aviso_pasaporte,
    costo_numerico,
    documentos,
    en_moneda,
    recomendaciones,
)

# reglas sintéticas (no son las de reglas.toml): cubren cada caso del análisis
BASE = {"exime_con": [], "nota": "n", "fuente": "https://x.test", "verificado_en": date(2026, 12, 1)}
REGLAS = {
    "CO": {
        "JP": {
            **BASE,
            "transito": "sin_dato",
            "entrada": "requiere_visa",
            "tramite": "consular",
            "dias": 14,
            "documentos": ["Formulario firmado", "Foto reciente"],
            "documentos_fuente": "https://docs.test",
        },
        "US": {
            **BASE,
            "transito": "requiere_visa",
            "entrada": "requiere_visa",
            "tramite": "consular",
            "exime_con": ["US"],
            "opciones": [
                {"nombre": "B1/B2", "cubre": ["transito", "entrada"], "validez": "10 años"},
                {"nombre": "C-1", "cubre": ["transito"], "no_exime": ["CR"]},
            ],
        },
        "CA": {
            **BASE,
            "transito": "requiere_visa",
            "entrada": "requiere_visa",
            "tramite": "consular",
            "costo": "100 CAD",
            "opciones": [
                {"nombre": "visitante", "cubre": ["transito", "entrada"], "costo": "100 CAD", "dias": 30},
                {"nombre": "tránsito", "cubre": ["transito"], "costo": "gratis", "dias": 20},
            ],
        },
        "GB": {**BASE, "transito": "libre", "entrada": "requiere_visa", "tramite": "consular"},
        "TR": {**BASE, "transito": "libre", "entrada": "libre"},
        "KH": {**BASE, "transito": "sin_dato", "entrada": "tramite", "tramite": "evisa"},
        "MX": {**BASE, "transito": "tramite", "entrada": "tramite", "tramite": "autorizacion", "dias": 0},
        "CR": {
            **BASE,
            "transito": "libre",
            "entrada": "requiere_visa",
            "tramite": "consular",
            "exime_con": ["US"],
        },
        "PE": {**BASE, "transito": "libre", "entrada": "libre", "verificado_en": date(2026, 1, 1)},
    }
}
PAISES = {
    "NRT": "JP",
    "MIA": "US",
    "LHR": "GB",
    "IST": "TR",
    "PNH": "KH",
    "CUN": "MX",
    "SJO": "CR",
    "LIM": "PE",
    "YYZ": "CA",
}
HOY = date(2027, 1, 1)


def ev(visas=()):
    return Evaluador(Perfil(nacionalidad="CO", visas=list(visas)), reglas=REGLAS, paises=PAISES)


def test_cada_pais_del_viaje_con_su_rol_y_la_fecha_limite_del_tramite():
    reqs = analizar(
        ev(), "NRT", escalas=["MIA", "LHR", "NRT"], stopovers=["IST"], salida=date(2027, 10, 26), hoy=HOY
    )
    assert [(r.pais, r.rol, r.estado) for r in reqs] == [
        ("JP", "destino", "requiere_visa"),
        ("TR", "stopover", "libre"),
        ("US", "escala", "requiere_visa"),
        ("GB", "escala", "libre"),  # sin salir del aeropuerto; el destino no se repite como escala
    ]
    jp = reqs[0]
    assert (jp.dias, jp.dias_estimado, jp.antes_de, jp.alcanza) == (14, False, date(2027, 10, 12), True)
    assert reqs[3].salir == "requiere_visa"  # para salir del aeropuerto en Londres sí pide visa
    assert analizar(ev(), "JP")[0].pais == "JP"  # también con el código ISO del país


def test_sin_dias_en_la_regla_estima_por_tipo_y_la_consular_queda_sin_estimar():
    kh, us = analizar(ev(), "PNH", escalas=["MIA"], salida=date(2027, 1, 5), hoy=HOY)
    assert (kh.dias, kh.dias_estimado, kh.alcanza) == (7, True, False)  # eVisa ~7 días: no alcanza
    assert us.dias is None and us.alcanza is None


def test_recomienda_no_salir_la_visa_que_cubre_mas_y_avisa_lo_que_no_alcanza():
    reqs = analizar(ev(), "PNH", escalas=["MIA", "LHR"], salida=date(2027, 1, 5), hoy=HOY)
    texto = " ".join(recomendaciones(reqs))
    assert "GB" in texto and "no salgas del aeropuerto" in texto
    assert "B1/B2" in texto and "C-1" in texto  # la que cubre escala y entrada con el mismo trámite
    assert "no alcanza" in texto


def test_una_visa_vigente_del_perfil_quita_el_requisito_y_dice_cual_otra_serviria():
    us, cr = analizar(ev(visas=["US"]), "SJO", escalas=["MIA"], hoy=HOY)[::-1]
    assert us.estado == "libre" and cr.estado == "libre"
    cr = analizar(ev(), "SJO", hoy=HOY)[0]
    assert "US" in " ".join(recomendaciones([cr]))  # con visa de EE. UU. no la necesitarías


def test_avisa_las_reglas_con_mas_de_90_dias_sin_verificar():
    pe = analizar(ev(), "LIM", hoy=HOY)[0]
    assert pe.vieja and "2026-01-01" in " ".join(recomendaciones([pe]))
    assert not analizar(ev(), "NRT", hoy=HOY)[0].vieja


def test_el_costo_se_lee_del_texto_de_la_regla_y_se_convierte_con_las_tasas():
    assert costo_numerico("10.000 KRW") == (Decimal(10000), "KRW")
    assert costo_numerico("~52 USD") == (Decimal(52), "USD")
    assert costo_numerico("185 USD (más 250 USD si ya se cobra)") == (Decimal(185), "USD")
    assert costo_numerico("gratis con Saudia; con flynas ~40 SAR + seguro") == (Decimal(40), "SAR")
    assert costo_numerico("gratis para colombianos") == (Decimal(0), "")
    assert costo_numerico("según el consulado") is None and costo_numerico(None) is None
    tasas = {"USD": 1.0, "COP": 4000.0, "KRW": 1250.0}
    assert en_moneda((Decimal(10000), "KRW"), "COP", tasas) == Decimal(32000)
    assert en_moneda((Decimal(0), ""), "COP", None) == 0 and en_moneda((Decimal(5), "COP"), "COP", None) == 5
    assert en_moneda((Decimal(40), "SAR"), "COP", tasas) is None  # sin tasa: no se inventa


def test_si_el_viaje_ya_pide_una_visa_que_exime_a_otro_pais_lo_dice():
    reqs = analizar(ev(), "SJO", escalas=["MIA"], hoy=HOY)  # Costa Rica se exime con la visa de EE. UU.
    assert "la visa de US que ya necesitas" in " ".join(recomendaciones(reqs))
    assert "ya necesitas" not in " ".join(recomendaciones(analizar(ev(), "SJO", hoy=HOY)))


def test_elige_la_opcion_mas_barata_que_cubre_lo_que_pide_el_viaje_y_con_ella_el_costo_y_el_plazo():
    escala = analizar(ev(), "NRT", escalas=["YYZ"], salida=date(2027, 10, 26), hoy=HOY)[1]
    assert (escala.opcion, escala.costo, escala.dias, escala.antes_de) == (
        "tránsito",
        "gratis",
        20,
        date(2027, 10, 6),
    )
    texto = " ".join(recomendaciones([escala]))
    assert "conviene tránsito (gratis)" in texto and "visitante (100 CAD) cubre también la entrada" in texto
    destino = analizar(ev(), "YYZ", salida=date(2027, 10, 26), hoy=HOY)[0]
    assert (destino.opcion, destino.costo, destino.dias) == (
        "visitante",
        "100 CAD",
        30,
    )  # la de tránsito no sirve


def test_a_igual_costo_prefiere_la_opcion_que_tambien_resuelve_otro_pais_del_viaje():
    reqs = analizar(ev(), "SJO", escalas=["MIA"], salida=date(2027, 10, 26), hoy=HOY)
    assert reqs[1].opcion == "B1/B2"  # la C-1 no exime en Costa Rica
    texto = " ".join(recomendaciones(reqs))
    assert "también te sirve en CR" in texto and "C-1" in texto and "no sirve en CR" in texto
    assert "te exime aquí si sacas la B1/B2" in texto


def test_un_pais_que_exime_una_visa_que_el_viaje_ya_pide_no_suma_costo_ni_plazo():
    cr, us = analizar(ev(), "SJO", escalas=["MIA"], salida=date(2027, 10, 26), hoy=HOY)
    assert (cr.cubierta_por, cr.antes_de) == ("US", None) and us.cubierta_por is None
    texto = " ".join(recomendaciones([cr, us]))
    assert "CR (destino): visa en consulado" not in texto  # no se pide la de Costa Rica


PASAPORTE = Pasaporte(  # sintético
    nombres="Ana",
    apellidos="Pérez",
    numero="AB1234567",
    nacimiento=date(1990, 5, 1),
    vencimiento=date(2028, 1, 10),
)


def test_avisa_si_el_pasaporte_no_cubre_6_meses_despues_del_regreso():
    assert aviso_pasaporte(date(2028, 6, 1), date(2027, 11, 15)) is None
    assert "2028-01-10" in aviso_pasaporte(date(2028, 1, 10), date(2027, 11, 15))
    assert "vence antes" in aviso_pasaporte(date(2027, 11, 1), date(2027, 11, 15))


def test_documentos_del_destino_con_borrador_e_itinerario_dia_por_dia():
    d = documentos(ev(), "NRT", date(2027, 10, 26), date(2027, 11, 15), PASAPORTE)
    assert d["pais"] == "JP" and d["lista"] == ["Formulario firmado", "Foto reciente"]
    assert (d["fuente_lista"], d["fuente_oficial"]) == ("https://docs.test", "https://x.test")
    assert d["borrador"]["Pasaporte"] == "AB1234567" and d["borrador"]["Días de viaje"] == 20
    assert len(d["itinerario"]) == 21 and d["itinerario"][0]["fecha"] == "2027-10-26"
    assert "6 meses" in d["pasaporte"]
    sin = documentos(ev(), "LIM", date(2027, 10, 26), date(2027, 11, 15), None)
    assert sin["lista"] == [] and sin["borrador"]["Pasaporte"] == "(completa)" and sin["pasaporte"] is None
