from datetime import date

from viajes.dominio.modelos import Perfil
from viajes.visas.evaluador import Evaluador
from viajes.visas.tramites import analizar, recomendaciones

# reglas sintéticas (no son las de reglas.toml): cubren cada caso del análisis
BASE = {"exime_con": [], "nota": "n", "fuente": "https://x.test", "verificado_en": date(2026, 12, 1)}
REGLAS = {
    "CO": {
        "JP": {**BASE, "transito": "sin_dato", "entrada": "requiere_visa", "tramite": "consular", "dias": 14},
        "US": {
            **BASE,
            "transito": "requiere_visa",
            "entrada": "requiere_visa",
            "tramite": "consular",
            "exime_con": ["US"],
            "opciones": [
                {"nombre": "B1/B2", "cubre": ["transito", "entrada"]},
                {"nombre": "C-1", "cubre": ["transito"]},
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


def test_avisa_las_reglas_con_mas_de_6_meses_sin_verificar():
    pe = analizar(ev(), "LIM", hoy=HOY)[0]
    assert pe.vieja and "2026-01-01" in " ".join(recomendaciones([pe]))
    assert not analizar(ev(), "NRT", hoy=HOY)[0].vieja
