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


@dataclass
class Migracion:
    estado: str
    notas: list[str] = field(default_factory=list)


@cache
def cargar_reglas() -> dict:
    return tomllib.loads((Path(__file__).parent / "reglas.toml").read_text(encoding="utf-8"))


@cache
def cargar_paises() -> dict[str, str]:
    with open(RAIZ / "datos" / "aeropuertos.csv", encoding="utf-8", newline="") as f:
        return {r["iata"]: r["pais"] for r in csv.DictReader(f)}


@cache
def cargar_hubs() -> list[str]:
    texto = (RAIZ / "datos" / "hubs.txt").read_text(encoding="utf-8")
    return [c for linea in texto.splitlines() if not linea.startswith("#") for c in linea.split()]


class Evaluador:
    def __init__(self, perfil: Perfil, reglas: dict | None = None, paises: dict[str, str] | None = None):
        self.perfil = perfil
        self.reglas = (cargar_reglas() if reglas is None else reglas).get(perfil.nacionalidad, {})
        self.paises = cargar_paises() if paises is None else paises

    def _regla(self, pais: str, tipo: str) -> Migracion:
        r = self.reglas.get(pais)
        if r is None:
            return Migracion(
                "sin_dato", [f"{pais}: sin regla para pasaporte {self.perfil.nacionalidad}; verifica."]
            )
        if set(r["exime_con"]) & set(self.perfil.visas):
            return Migracion("libre")
        estado = r[tipo]
        return Migracion(estado, [] if estado == "libre" else [f"{pais}: {r['nota']} ({r['fuente']})"])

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
                listas["escala"].append((pais, r["transito"]))
            elif entrada in ("tramite", "requiere_visa"):
                listas["con_visa"].append((pais, r))
                listas["escala"].append((pais, r["transito"]))
            else:
                listas["sin_dato"].append((pais, r))
        return listas
