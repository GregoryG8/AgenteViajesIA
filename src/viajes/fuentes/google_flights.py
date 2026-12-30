"""Fuente Google Flights vía fast-flights.

Descargamos nosotros (mismo cliente primp que la librería) para ver el código HTTP
y la URL final, y así detectar bloqueos; el HTML lo parsea fast-flights.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from itertools import pairwise
from pathlib import Path

from fast_flights import FlightQuery, FlightsNotFound, Passengers, Query, create_query
from fast_flights.model import SimpleDatetime
from fast_flights.parser import parse_js
from selectolax.lexbor import LexborHTMLParser

from viajes.dominio.errores import FuenteBloqueada
from viajes.dominio.modelos import ConsultaVuelo, Tramo, Vuelo
from viajes.visas.evaluador import aeropuertos_de

URL = "https://www.google.com/travel/flights"
NOMBRE = "google_flights"


@dataclass
class Respuesta:
    status: int
    url: str
    html: str


def descargar_primp(q: Query) -> Respuesta:
    from primp import Client

    # misma configuración que fast_flights.fetcher; sin proxies (regla del proyecto)
    client = Client(impersonate="chrome_145", impersonate_os="macos", referer=True, cookie_store=True)
    res = client.get(URL, params=q.params())
    return Respuesta(res.status_code, str(res.url), res.text)


def construir_query(c: ConsultaVuelo) -> Query:
    if (
        c.escala_en or c.aerolineas or c.regreso_desde
    ):  # no van en la URL: callar daría precios de otra búsqueda
        raise ValueError("multi-ciudad y filtro de aerolínea solo están en SerpApi")
    if any(aeropuertos_de(x) != [x] for x in (c.origen, c.destino)):
        raise ValueError(
            f"{c.origen}→{c.destino}: una ciudad de varios aeropuertos solo se busca con SerpApi"
        )
    tramos = [
        FlightQuery(
            date=c.fecha_ida.isoformat(),
            from_airport=c.origen,
            to_airport=c.destino,
            connecting_airports=c.conexiones,
        )
    ]
    if c.fecha_regreso:
        tramos.append(
            FlightQuery(
                date=c.fecha_regreso.isoformat(),
                from_airport=c.destino,
                to_airport=c.origen,
                connecting_airports=c.conexiones,
            )
        )
    return create_query(
        flights=tramos,
        trip="round-trip" if c.fecha_regreso else "one-way",
        seat=c.cabina,
        passengers=Passengers(adults=c.adultos),
        language="es",
        currency=c.moneda,
        max_stops=c.max_escalas,
        checked_bags=c.maletas_bodega,
    )


def parsear(html: str) -> list:
    """Lee los dos bloques de itinerarios de Google: "mejores" (payload[2]) y "otros" (payload[3]).

    fast-flights 3.1 solo lee payload[3] (y falla si es null); reutilizamos su parser bloque por bloque.
    Una página válida con ambos bloques vacíos devuelve [] (sin resultados, no es bloqueo).
    Se omiten los itinerarios sin precio.
    """
    script = LexborHTMLParser(html).css_first(r"script.ds\:1")
    if script is None:
        raise ValueError("sin script ds:1")
    data = script.text().split("data:", 1)[1].rsplit(",", 1)[0]
    if data.endswith("errorHasStatus: true"):
        raise FlightsNotFound("Google: sin vuelos")
    payload = json.loads(data)
    resultados = []
    for i in (2, 3):
        # a veces un itinerario llega sin precio (k[1][0] == []) y parse_js revienta con todo el bloque
        con_precio = [k for k in (payload[i] or [None])[0] or [] if k[1] and k[1][0]]
        if con_precio:
            copia = list(payload)
            copia[3] = [con_precio, *payload[i][1:]]
            resultados += parse_js("data:" + json.dumps(copia) + ", sideChannel: {}")
    return resultados


def _dt(s: SimpleDatetime) -> datetime:
    return datetime(*s.date, *s.time)


def detectar_bloqueo(r: Respuesta) -> str | None:
    if r.status == 429:
        return "HTTP 429 (demasiadas peticiones)"
    if "/sorry/" in r.url:
        return "CAPTCHA (google.com/sorry)"
    if "consent.google." in r.url:
        return "página de consentimiento de cookies"
    if r.status >= 400:
        return f"HTTP {r.status}"
    if "<title>Verifying" in r.html[:5000]:
        return "verificación anti-bots (página «Verifying...»)"
    return None


class GoogleFlights:
    nombre = NOMBRE

    def __init__(
        self,
        descargar: Callable[[Query], Respuesta] = descargar_primp,
        ahora: Callable[[], datetime] = datetime.now,
        carpeta_depuracion: Path | None = None,
    ):
        self._descargar = descargar
        self._ahora = ahora
        self._depuracion = carpeta_depuracion

    def buscar(self, c: ConsultaVuelo) -> list[Vuelo]:
        q = construir_query(c)
        r = self._descargar(q)
        if motivo := detectar_bloqueo(r):
            raise FuenteBloqueada(NOMBRE, motivo)
        try:
            resultados = parsear(r.html)
        except FlightsNotFound:
            return []
        except (AttributeError, IndexError, KeyError, TypeError, ValueError) as e:
            # sin el payload esperado: puede ser un muro anti-bots o un cambio de Google; paramos
            # y guardamos el HTML para diagnosticar (y convertirlo en fixture si sirve)
            if self._depuracion:
                self._depuracion.mkdir(parents=True, exist_ok=True)
                nombre = f"inesperado_{self._ahora():%Y%m%d_%H%M%S}_{r.status}.html"
                (self._depuracion / nombre).write_text(r.html, encoding="utf-8")
            raise FuenteBloqueada(NOMBRE, f"respuesta inesperada ({type(e).__name__})") from e

        ahora = self._ahora()
        vuelos = []
        for f in resultados:
            if f.price is None or not f.flights:
                continue
            tramos = [
                Tramo(
                    origen=s.from_airport.code,
                    destino=s.to_airport.code,
                    salida=_dt(s.departure),
                    llegada=_dt(s.arrival),
                    duracion_min=s.duration,
                )
                for s in f.flights
            ]
            # escala = misma ciudad, misma zona horaria: la resta de horas locales es válida
            esperas = sum(int((b.salida - a.llegada).total_seconds() // 60) for a, b in pairwise(tramos))
            vuelos.append(
                Vuelo(
                    aerolineas=list(f.airlines),
                    precio=Decimal(f.price),
                    moneda=c.moneda,
                    ida=tramos,
                    fecha_regreso=c.fecha_regreso,
                    escalas=len(tramos) - 1,
                    duracion_min=sum(t.duracion_min for t in tramos) + esperas,
                    url_reserva=q.url(),
                    fuente=NOMBRE,
                    consultado_en=ahora,
                )
            )
        return vuelos
