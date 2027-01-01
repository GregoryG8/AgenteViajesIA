"""Evalúa si un itinerario es viable para el perfil del viajero (visas de tránsito y destino).

Usa `reglas.toml` (curado a mano, no oficial) y `datos/aeropuertos.csv` (OurAirports).
"""

import csv
import tomllib
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from viajes.dominio.modelos import Perfil, Vuelo

RAIZ = Path(__file__).parent.parent
GRAVEDAD = {"libre": 0, "tramite": 1, "sin_dato": 2, "requiere_visa": 3}
# listas de opciones de viaje, de la mejor a la peor
ORDEN_LISTAS = ["sin_visa", "escala", "en_linea", "sin_dato", "con_visa"]


@dataclass
class Migracion:
    estado: str
    notas: list[str] = field(default_factory=list)


@cache
def cargar_reglas() -> dict:
    return tomllib.loads((Path(__file__).parent / "reglas.toml").read_text(encoding="utf-8"))


@cache
def cargar_ciudades() -> dict[str, list[str]]:
    """Código de ciudad IATA → sus aeropuertos (datos/ciudades.toml)."""
    return tomllib.loads((RAIZ / "datos" / "ciudades.toml").read_text(encoding="utf-8"))["ciudades"]


def aeropuertos_de(codigo: str) -> list[str]:
    """Los aeropuertos de un código de ciudad (TYO → NRT, HND); un aeropuerto queda igual."""
    return cargar_ciudades().get(codigo, [codigo])


@cache
def cargar_paises() -> dict[str, str]:
    """IATA → país, de aeropuertos y de ciudades (una ciudad está en el país de sus aeropuertos)."""
    with open(RAIZ / "datos" / "aeropuertos.csv", encoding="utf-8", newline="") as f:
        paises = {r["iata"]: r["pais"] for r in csv.DictReader(f)}
    for ciudad, aeropuertos in cargar_ciudades().items():
        paises.setdefault(ciudad, paises[aeropuertos[0]])
    return paises


@cache
def cargar_hubs() -> list[str]:
    texto = (RAIZ / "datos" / "hubs.txt").read_text(encoding="utf-8")
    return [c for linea in texto.splitlines() if not linea.startswith("#") for c in linea.split()]


class Evaluador:
    def __init__(
        self,
        perfil: Perfil,
        reglas: dict | None = None,
        paises: dict[str, str] | None = None,
        base: dict[str, dict] | None = None,
    ):
        """`base`: entrada a todos los países (visas/base.py, no oficial); las reglas curadas mandan."""
        self.perfil = perfil
        curadas = (cargar_reglas() if reglas is None else reglas).get(perfil.nacionalidad, {})
        self.reglas = {**(base or {}), **curadas}
        self.paises = cargar_paises() if paises is None else paises

    def _regla(self, pais: str, tipo: str) -> Migracion:
        r = self.reglas.get(pais)
        if r is None:
            return Migracion(
                "sin_dato", [f"{pais}: sin regla para pasaporte {self.perfil.nacionalidad}; verifica."]
            )
        if set(self.exime(r, tipo)) & set(self.perfil.visas):
            return Migracion("libre")
        estado = r[tipo]
        return Migracion(estado, [] if estado == "libre" else [f"{pais}: {r['nota']} ({r['fuente']})"])

    @staticmethod
    def exime(regla: dict, tipo: str) -> list[str]:
        """Visas que eximen de esta regla; `exime_transito_con` solo sirve para la escala sin salir."""
        return regla["exime_con"] + (regla.get("exime_transito_con", []) if tipo == "transito" else [])

    def transito(self, v: Vuelo) -> Migracion:
        extremos = {self.paises.get(v.origen), self.paises.get(v.destino)}
        escalas = []
        for t in v.ida[:-1]:
            pais = self.paises.get(t.destino, f"¿{t.destino}?")
            if pais not in extremos and pais not in escalas:
                escalas.append(pais)
        resultado = Migracion("libre")
        for pais in escalas:
            m = self._regla(pais, "transito")
            resultado.notas += m.notas
            if GRAVEDAD[m.estado] > GRAVEDAD[resultado.estado]:
                resultado.estado = m.estado
        return resultado

    def hubs(self, origen: str, destino: str) -> list[str]:
        """Escalas que se pueden pedir a la fuente: las de países sin `requiere_visa` en tránsito."""
        extremos = {self.paises.get(origen), self.paises.get(destino)}
        return [
            h
            for h in cargar_hubs()
            if self.paises.get(h) in extremos
            or self._regla(self.paises.get(h, "?"), "transito").estado != "requiere_visa"
        ]

    def categoria(self, origen: str, destino: str, conexiones: list[str], stopover: str | None = None) -> str:
        """Lista a la que va una opción: sin_visa, escala (conexión sin salir en un país que pide visa),
        en_linea (stopover con eVisa o autorización), con_visa o sin_dato. Manda la peor."""
        extremos = {self.paises.get(origen), self.paises.get(destino), self.paises.get(stopover)}
        orden = ORDEN_LISTAS
        peor = "sin_visa"
        for iata in conexiones:
            pais = self.paises.get(iata, f"¿{iata}?")
            if pais in extremos:
                continue
            transito = self._regla(pais, "transito").estado
            if transito == "libre":
                c = "sin_visa" if self._regla(pais, "entrada").estado == "libre" else "escala"
            else:
                c = {"tramite": "en_linea", "requiere_visa": "con_visa"}.get(transito, "sin_dato")
            peor = max(peor, c, key=orden.index)
        if stopover:
            pais = self.paises.get(stopover, f"¿{stopover}?")
            entrada = self._regla(pais, "entrada").estado
            en_linea = self.reglas.get(pais, {}).get("tramite") in ("autorizacion", "evisa", "visa_llegada")
            c = {"libre": "sin_visa", "sin_dato": "sin_dato"}.get(
                entrada, "en_linea" if entrada == "tramite" and en_linea else "con_visa"
            )
            peor = max(peor, c, key=orden.index)
        return peor

    def destino(self, iata: str) -> Migracion:
        return self._regla(self.paises.get(iata, f"¿{iata}?"), "entrada")

    def listas(self) -> dict[str, list]:
        """Países con regla, agrupados para decidir: sin visa, trámite en línea, visa consular,
        y para los que piden algo para entrar, qué pasa en una escala sin salir del aeropuerto."""
        listas: dict[str, list] = {
            "sin_visa": [],
            "en_linea": [],
            "con_visa": [],
            "escala": [],
            "sin_dato": [],
        }
        for pais, r in sorted(self.reglas.items()):
            exento = bool(set(r["exime_con"]) & set(self.perfil.visas))
            entrada = "libre" if exento else r["entrada"]
            if entrada == "libre":
                listas["sin_visa"].append((pais, r))
            elif entrada == "tramite" and r.get("tramite") in ("autorizacion", "evisa", "visa_llegada"):
                listas["en_linea"].append((pais, r))
                listas["escala"].append((pais, self._regla(pais, "transito").estado))
            elif entrada in ("tramite", "requiere_visa"):
                listas["con_visa"].append((pais, r))
                listas["escala"].append((pais, self._regla(pais, "transito").estado))
            else:
                listas["sin_dato"].append((pais, r))
        return listas
