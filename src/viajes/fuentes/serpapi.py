"""SerpApi (Google Flights por API, con permiso). Plan gratis: 250 búsquedas/mes, 50/hora.

Cada `buscar` gasta 1 búsqueda (la caché de `FuenteProtegida` evita repetirlas). Como Google,
en ida y vuelta solo detalla la ida y `price` es el total.
"""

import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal

from viajes.dominio.errores import FuenteBloqueada
from viajes.dominio.modelos import ConsultaCalendario, ConsultaVuelo, Tramo, Vuelo
from viajes.visas.evaluador import aeropuertos_de, cargar_hubs

NOMBRE = "serpapi"
URL = "https://serpapi.com/search.json"
CUENTA = "https://serpapi.com/account.json"  # no gasta búsquedas
POR_HORA = 50  # la doc del plan gratis dice 50/h aunque la cuenta reporte 250: pasarse bloquea 24 h
SIN_RESULTADOS = "hasn't returned any results"
CLASES = {"economy": 1, "premium-economy": 2, "business": 3, "first": 4}


def descargar_urllib(url: str) -> str:
    try:
        with urllib.request.urlopen(url, timeout=90) as r:
            return r.read().decode("utf-8")
    except urllib.error.HTTPError as e:  # SerpApi explica el error en el cuerpo JSON
        return e.read().decode("utf-8")


def _ids(codigo: str) -> str:
    """Una ciudad va con todos sus aeropuertos en la misma búsqueda (TYO → "NRT,HND")."""
    return ",".join(aeropuertos_de(codigo))


def _dt(texto: str) -> datetime:
    return datetime.strptime(texto, "%Y-%m-%d %H:%M")


class SerpApi:
    nombre = NOMBRE

    def __init__(
        self,
        key: str,
        descargar: Callable[[str], str] = descargar_urllib,
        ahora: Callable[[], datetime] = datetime.now,
    ):
        self._key, self._descargar, self._ahora = key, descargar, ahora

    def disponibles(self) -> int:
        """Búsquedas que se pueden gastar ya sin pasarse del límite de esta hora ni del mes."""
        d = json.loads(self._descargar(f"{CUENTA}?{urllib.parse.urlencode({'api_key': self._key})}"))
        if error := d.get("error"):
            raise RuntimeError(f"SerpApi: {error}")
        return min(d["total_searches_left"], POR_HORA - d["this_hour_searches"])

    def _pedir(self, q: dict) -> dict | None:
        """Respuesta JSON; None si Google no tiene resultados. Cualquier otro error detiene la fuente."""
        q = {**q, "api_key": self._key}  # la URL con la key nunca se guarda ni se muestra
        datos = json.loads(self._descargar(f"{URL}?{urllib.parse.urlencode(q)}"))
        if error := datos.get("error"):
            if SIN_RESULTADOS in error:
                return None
            raise FuenteBloqueada(NOMBRE, error)
        return datos

    def calendario(self, c: ConsultaCalendario) -> dict[date, Decimal]:
        """Precio por fecha de salida (1 búsqueda para todo el rango). Por cualquier ruta: solo ordena."""
        q = {
            "engine": "google_flights_calendar",
            "departure_id": _ids(c.origen),
            "arrival_id": _ids(c.destino),
            "type": 1,
            "date_range_start": c.desde.isoformat(),
            "date_range_end": c.hasta.isoformat(),
            "round_trip_days": c.dias,
            "adults": c.adultos,
            "currency": c.moneda,
            "hl": "es",
            "gl": "co",
            "travel_class": CLASES.get(c.cabina, 1),
        }
        datos = self._pedir(q) or {}
        return {
            date.fromisoformat(p["outbound_date"]): Decimal(p["price"])
            for p in datos.get("prices", [])
            if p.get("price")
        }

    def buscar(self, c: ConsultaVuelo) -> list[Vuelo]:
        q = {
            "engine": "google_flights",
            "departure_id": _ids(c.origen),
            "arrival_id": _ids(c.destino),
            "outbound_date": c.fecha_ida.isoformat(),
            "type": 1 if c.fecha_regreso else 2,
            "adults": c.adultos,
            "currency": c.moneda,
            "hl": "es",
            "gl": "co",
            "travel_class": CLASES.get(c.cabina, 1),
        }
        if c.fecha_regreso:
            q["return_date"] = c.fecha_regreso.isoformat()
        if c.escala_en or c.regreso_desde:  # un solo tiquete multi-ciudad; los resultados son el 1.er tramo
            del q["departure_id"], q["arrival_id"], q["outbound_date"], q["return_date"]
            q["type"] = 3
            tramos = (
                [(c.origen, c.escala_en, c.fecha_ida), (c.escala_en, c.destino, c.fecha_escala)]
                if c.escala_en
                else [(c.origen, c.destino, c.fecha_ida)]
            )
            tramos.append((c.regreso_desde or c.destino, c.origen, c.fecha_regreso))
            q["multi_city_json"] = json.dumps(
                [
                    {"departure_id": _ids(a), "arrival_id": _ids(b), "date": f.isoformat()}
                    for a, b, f in tramos
                ]
            )
        if c.aerolineas:
            q["include_airlines"] = ",".join(c.aerolineas)
        if c.max_escalas is not None:
            q["stops"] = c.max_escalas + 1
        if c.conexiones is not None:
            # SerpApi solo admite lista de EXCLUIDOS: excluimos los hubs conocidos que no están permitidos;
            # una escala no listada en hubs.txt la sigue atrapando el evaluador de migración
            q["exclude_conns"] = ",".join(h for h in cargar_hubs() if h not in c.conexiones)
        # shortcut: SerpApi no filtra maletas de bodega (`bags` es equipaje de mano); se ignora maletas_bodega
        if (datos := self._pedir(q)) is None:
            return []

        url = datos.get("search_metadata", {}).get(
            "google_flights_url", "https://www.google.com/travel/flights"
        )
        ahora = self._ahora()
        vuelos = []
        for f in datos.get("best_flights", []) + datos.get("other_flights", []):
            if not f.get("price") or not f.get("flights"):
                continue
            tramos = [
                Tramo(
                    origen=s["departure_airport"]["id"],
                    destino=s["arrival_airport"]["id"],
                    salida=_dt(s["departure_airport"]["time"]),
                    llegada=_dt(s["arrival_airport"]["time"]),
                    aerolinea=s.get("airline"),
                    numero_vuelo=s.get("flight_number"),
                    duracion_min=s.get("duration", 0),
                )
                for s in f["flights"]
            ]
            vuelos.append(
                Vuelo(
                    aerolineas=list(dict.fromkeys(t.aerolinea for t in tramos if t.aerolinea)),
                    precio=Decimal(f["price"]),
                    moneda=c.moneda,
                    ida=tramos,
                    fecha_regreso=c.fecha_regreso,
                    escalas=len(tramos) - 1,
                    duracion_min=f.get("total_duration", 0),
                    url_reserva=url,
                    fuente=NOMBRE,
                    consultado_en=ahora,
                )
            )
        return vuelos
