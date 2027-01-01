"""Qué trámites pide un viaje (destino, cada escala y cada stopover), cuánto tardan y qué conviene.

Una escala con el mismo tiquete usa `transito` (sin salir del aeropuerto); destino y stopover usan
`entrada`. Nada de esto es oficial: cada requisito lleva su fuente y la fecha en que se verificó.
"""

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from viajes.dominio.modelos import Pasaporte
from viajes.visas.evaluador import Evaluador
from viajes.visas.vigencia import AL_DIA

# días que suele tardar cada tipo si la regla no trae `dias`; la consular no se estima (puede ser meses)
DIAS_POR_TIPO = {"visa_llegada": 0, "autorizacion": 3, "evisa": 7}
VIEJA = AL_DIA  # el mismo umbral que viajes revisar
CUBRE = {"transito": "la escala", "entrada": "la entrada"}
PIDEN = ("tramite", "requiere_visa")
PARA_SALIR = {
    "tramite": "pide un trámite",
    "requiere_visa": "pide visa",
    "sin_dato": "no hay dato confirmado",
}
TRAMITES = {
    "autorizacion": "autorización en línea",
    "evisa": "eVisa en línea",
    "visa_llegada": "visa a la llegada",
    "consular": "visa en consulado",
}


MONTO = re.compile(r"(\d[\d.]*(?:,\d+)?)\s*([A-Z]{3})\b")


def costo_numerico(texto: str | None) -> tuple[Decimal, str] | None:
    """Primer «monto MONEDA» del texto de la regla (10.000,5 KRW); «gratis» sin monto es 0."""
    if not texto:
        return None
    if m := MONTO.search(texto):
        return Decimal(m[1].replace(".", "").replace(",", ".")), m[2]
    return (Decimal(0), "") if texto.lower().startswith("gratis") else None


def en_moneda(costo: tuple[Decimal, str], moneda: str, tasas: dict[str, float] | None) -> Decimal | None:
    """El costo en `moneda` con tasas por USD; None si falta la tasa (no se inventa)."""
    monto, de = costo
    if monto == 0 or de == moneda:
        return monto
    if tasas and de in tasas and moneda in tasas:
        return monto / Decimal(str(tasas[de])) * Decimal(str(tasas[moneda]))
    return None


@dataclass
class Requisito:
    pais: str
    rol: str  # destino | escala (sin salir del aeropuerto) | stopover
    estado: str  # libre | tramite | requiere_visa | sin_dato
    tramite: str | None = None
    dias: int | None = None
    dias_estimado: bool = False
    tiempo: str | None = None
    costo: str | None = None
    nota: str = ""
    fuente: str | None = None
    costo_fuente: str | None = None
    verificado_en: date | None = None
    exime_con: list[str] = field(default_factory=list)
    opciones: list[dict] = field(default_factory=list)
    opcion: str | None = None  # la opción de visa que conviene para este viaje (de `opciones`)
    cubierta_por: str | None = None  # la visa de este país, que el viaje ya exige, te exime aquí
    salir: str | None = None  # en una escala: qué pide `entrada` si sales del aeropuerto
    antes_de: date | None = None  # empieza el trámite a más tardar este día
    alcanza: bool | None = None  # None: no se sabe cuánto tarda
    vieja: bool = False  # la regla lleva más de 90 días sin verificar


def _pais(ev: Evaluador, codigo: str) -> str:
    """ISO del país (2 letras) o IATA de aeropuerto o ciudad (3 letras)."""
    return codigo if len(codigo) == 2 else ev.paises.get(codigo, f"¿{codigo}?")


def analizar(
    ev: Evaluador,
    destino: str,
    escalas: list[str] = (),
    stopovers: list[str] = (),
    salida: date | None = None,
    hoy: date | None = None,
) -> list[Requisito]:
    """Un requisito por país: el destino, luego los stopovers y luego las escalas (sin repetir países)."""
    hoy = hoy or date.today()
    vistos: set[str] = set()
    reqs = []
    for rol, codigos in (("destino", [destino]), ("stopover", stopovers), ("escala", escalas)):
        for codigo in codigos:
            if (pais := _pais(ev, codigo)) in vistos:
                continue
            vistos.add(pais)
            r = ev.reglas.get(pais, {})
            estado = ev._regla(pais, "transito" if rol == "escala" else "entrada").estado
            q = Requisito(
                pais=pais,
                rol=rol,
                estado=estado,
                tiempo=r.get("tiempo"),
                costo=r.get("costo"),
                nota=r.get("nota", f"Sin regla para pasaporte {ev.perfil.nacionalidad}."),
                fuente=r.get("transito_fuente" if rol == "escala" else "fuente", r.get("fuente")),
                costo_fuente=r.get("costo_fuente"),
                verificado_en=r.get("verificado_en"),
                exime_con=ev.exime(r, "transito" if rol == "escala" else "entrada") if r else [],
                opciones=r.get("opciones", []),
            )
            if estado in PIDEN:
                q.tramite = r.get("tramite")
                q.dias = r.get("dias", DIAS_POR_TIPO.get(q.tramite))
                q.dias_estimado = "dias" not in r and q.dias is not None
            if rol == "escala" and (salir := ev._regla(pais, "entrada").estado) != "libre":
                q.salir = salir
            q.vieja = q.verificado_en is not None and hoy - q.verificado_en > VIEJA
            reqs.append(q)
    for q in reqs:  # con todos los países a la vista: la opción de visa puede resolver otro
        if q.estado in PIDEN and (o := _mejor_opcion(q, reqs)):
            q.opcion, q.tiempo = o["nombre"], o.get("tiempo", q.tiempo)
            if "costo" in o:  # `fuente` de la opción: de dónde salen su costo, tiempo y validez
                q.costo, q.costo_fuente = o["costo"], o.get("fuente", q.costo_fuente)
            if "dias" in o:
                q.dias, q.dias_estimado = o["dias"], False
    necesarias = {q.pais: q for q in reqs if q.estado == "requiere_visa"}  # visas que el viaje ya exige
    for q in reqs:
        if q.estado in PIDEN:
            q.cubierta_por = next(
                (
                    v
                    for v in q.exime_con
                    if v != q.pais
                    and v in necesarias
                    and q.pais not in _elegida(necesarias[v]).get("no_exime", [])
                ),
                None,
            )
        if salida and q.estado in PIDEN and not q.cubierta_por and q.dias is not None:
            q.antes_de = salida - timedelta(days=q.dias)
            q.alcanza = hoy <= q.antes_de
    return reqs


def _resuelve(o: dict, q: Requisito, reqs: list[Requisito]) -> list[str]:
    """Otros países del viaje cuyo trámite también se evita con esta opción de visa de `q.pais`."""
    return [
        x.pais
        for x in reqs
        if x is not q and x.estado in PIDEN and q.pais in x.exime_con and x.pais not in o.get("no_exime", [])
    ]


def _elegida(q: Requisito) -> dict:
    return next((o for o in q.opciones if o["nombre"] == q.opcion), {})


def _mejor_opcion(q: Requisito, reqs: list[Requisito]) -> dict | None:
    """De las que cubren lo que pide el viaje: la más barata; a igual costo, la que resuelve más países del
    viaje y luego la que cubre más."""
    necesita = "transito" if q.rol == "escala" else "entrada"

    def orden(o: dict) -> tuple:
        # shortcut: compara montos sin convertir, vale mientras las opciones de un país usen una moneda
        c = costo_numerico(o.get("costo"))
        return c[0] if c else Decimal("Infinity"), -len(_resuelve(o, q, reqs)), -len(o["cubre"])

    return min((o for o in q.opciones if necesita in o["cubre"]), key=orden, default=None)


def _detalle(o: dict) -> str:
    partes = [o.get("costo"), o.get("tiempo"), o.get("validez")]
    return f" ({'; '.join(x for x in partes if x)})" if any(partes) else ""


def recomendaciones(reqs: list[Requisito]) -> list[str]:
    """Qué hacer, país por país, en frases cortas."""
    frases = []
    for q in reqs:
        lugar = {
            "destino": f"{q.pais} (destino)",
            "stopover": f"Stopover en {q.pais}",
            "escala": f"Escala en {q.pais}",
        }[q.rol]
        if q.estado == "sin_dato":
            frases.append(f"{lugar}: sin dato confirmado; verifica con la aerolínea o el consulado.")
        elif q.estado == "libre" and q.salir:
            frases.append(
                f"{lugar}: no salgas del aeropuerto y no necesitas nada; para salir {PARA_SALIR[q.salir]}."
            )
        if q.cubierta_por:
            otra = next(x for x in reqs if x.pais == q.cubierta_por)
            cual = ""
            if otra.opcion and any(q.pais in o.get("no_exime", []) for o in otra.opciones):
                cual = f" si sacas la {otra.opcion}"
            frases.append(
                f"{lugar}: la visa de {q.cubierta_por} que ya necesitas en este viaje te exime aquí{cual}."
            )
        elif q.estado == "requiere_visa" and q.rol == "escala":
            frases.append(
                f"{lugar}: pide visa aunque no salgas del aeropuerto; evita esa escala o saca la visa."
            )
        if q.estado in PIDEN and not q.cubierta_por:
            que = TRAMITES.get(q.tramite, "trámite")
            if q.dias is None:
                frases.append(f"{lugar}: {que} sin tiempo confirmado; pide la cita cuanto antes.")
            elif q.alcanza is False:
                frases.append(f"{lugar}: {que} tarda ~{q.dias} días y no alcanza antes de la salida.")
            elif q.antes_de:
                aprox = " (estimado)" if q.dias_estimado else ""
                frases.append(f"{lugar}: {que}, ~{q.dias} días{aprox}; empieza antes del {q.antes_de}.")
            if otras := [v for v in q.exime_con if v != q.pais]:
                frases.append(f"{lugar}: con visa vigente de {', '.join(otras)} no la necesitarías.")
            if q.opcion and len(q.opciones) > 1:
                mejor = next(o for o in q.opciones if o["nombre"] == q.opcion)
                sirve = _resuelve(mejor, q, reqs)
                frase = f"{lugar}: conviene {mejor['nombre']}{_detalle(mejor)}"
                frase += f", que también te sirve en {', '.join(sirve)}" if sirve else ""
                otras = []
                for o in q.opciones:
                    if o is mejor:
                        continue
                    extra = [CUBRE[c] for c in o["cubre"] if c not in mejor["cubre"]]
                    falta = [p for p in sirve if p in o.get("no_exime", [])]
                    otras.append(
                        o["nombre"]
                        + _detalle(o)
                        + (f" cubre también {' y '.join(extra)}" if extra else "")
                        + (f" no sirve en {', '.join(falta)}" if falta else "")
                    )
                frases.append(f"{frase}; {'la otra' if len(otras) == 1 else 'otras'}: {'; '.join(otras)}.")
        if q.vieja:
            frases.append(f"{q.pais}: regla sin verificar desde el {q.verificado_en}; revísala en la fuente.")
    return frases


SEIS_MESES = timedelta(days=183)
COMPLETA = "(completa)"


def aviso_pasaporte(vencimiento: date, regreso: date) -> str | None:
    """Muchos países y aerolíneas piden el pasaporte vigente 6 meses después del regreso."""
    if vencimiento < regreso:
        return f"Tu pasaporte vence antes del regreso ({vencimiento}): renuévalo antes de pedir visas."
    if vencimiento < regreso + SEIS_MESES:
        return (
            f"Tu pasaporte vence el {vencimiento}, menos de 6 meses después del regreso ({regreso}): "
            "muchos países y aerolíneas lo piden; considera renovarlo antes de tramitar."
        )
    return None


def documentos(ev: Evaluador, destino: str, ida: date, regreso: date, pasaporte: Pasaporte | None) -> dict:
    """Lista de documentos del destino (si está curada) y un borrador con tus datos e itinerario."""
    pais, p = _pais(ev, destino), pasaporte
    r = ev.reglas.get(pais, {})
    dias = (regreso - ida).days
    return {
        "pais": pais,
        "lista": r.get("documentos", []),
        "fuente_lista": r.get("documentos_fuente"),
        "fuente_oficial": r.get("fuente"),
        "pasaporte": aviso_pasaporte(p.vencimiento, regreso) if p else None,
        "borrador": {
            "Apellidos": p.apellidos if p else COMPLETA,
            "Nombres": p.nombres if p else COMPLETA,
            "Nacionalidad": ev.perfil.nacionalidad,
            "Fecha de nacimiento": str(p.nacimiento) if p else COMPLETA,
            "Pasaporte": p.numero if p else COMPLETA,
            "Pasaporte vence": str(p.vencimiento) if p else COMPLETA,
            "Propósito": "Turismo",
            "Fecha de ida": str(ida),
            "Fecha de regreso": str(regreso),
            "Días de viaje": dias,
            "Dónde te alojas": COMPLETA,
        },
        "itinerario": [
            {
                "fecha": str(ida + timedelta(days=i)),
                "plan": "Vuelo de ida" if i == 0 else "Vuelo de regreso" if i == dias else "(ciudad y hotel)",
            }
            for i in range(dias + 1)
        ],
    }
