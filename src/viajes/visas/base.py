"""Entrada a todos los países para un pasaporte, de Passport Index (vía imorte/passport-index-data).

No es oficial y no cubre tránsito: `reglas.toml` (curado, con fuente) manda sobre esta base. El CSV no
va al repo (los datos son de passportindex.org; la licencia MIT del repo cubre solo su código): se
baja a data/ con `viajes visas --actualizar`, gratis y sin cuenta.
"""

import csv
from collections.abc import Callable
from datetime import date
from pathlib import Path

from viajes.fuentes.serpapi import descargar_urllib

URL = "https://raw.githubusercontent.com/imorte/passport-index-data/main/passport-index-tidy-iso2.csv"
FUENTE = "https://www.passportindex.org/"
# valor del dataset → (entrada, tramite, cómo se dice)
TIPOS = {
    "eta": ("tramite", "autorizacion", "autorización electrónica (ETA) en línea"),
    "e-visa": ("tramite", "evisa", "eVisa en línea"),
    "visa on arrival": ("tramite", "visa_llegada", "visa a la llegada"),
    "visa required": ("requiere_visa", "consular", "visa en consulado"),
    "no admission": ("requiere_visa", "consular", "no admite este pasaporte"),
}


def descargar(destino: Path, bajar: Callable[[str], str] = descargar_urllib) -> int:
    """Baja el CSV completo (todas las nacionalidades); devuelve cuántas filas trae."""
    texto = bajar(URL)
    if not texto.startswith("Passport,Destination,Requirement"):
        raise RuntimeError("Passport Index: la respuesta no es el CSV esperado")
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(texto, encoding="utf-8")
    return texto.count("\n") - 1


def leer(ruta: Path, nacionalidad: str) -> dict[str, dict]:
    """Reglas con el mismo formato de `reglas.toml` para cada destino; {} si no se ha bajado."""
    if not ruta.exists():
        return {}
    descargado = date.fromtimestamp(ruta.stat().st_mtime)
    reglas = {}
    with open(ruta, encoding="utf-8", newline="") as f:
        for fila in csv.DictReader(f):
            req = fila["Requirement"].strip().lower()
            if fila["Passport"] != nacionalidad or req == "-1":  # -1: su propio país
                continue
            if req.isdigit() or req == "visa free":
                dias = f" hasta {req} días" if req.isdigit() else ""
                # si entras sin visa, una escala sin salir del aeropuerto tampoco la pide
                r = {"transito": "libre", "entrada": "libre", "nota": f"Sin visa{dias}"}
            else:
                entrada, tramite, texto = TIPOS.get(req, ("sin_dato", None, f"«{req}»"))
                r = {"transito": "sin_dato", "entrada": entrada, "nota": texto.capitalize()}
                if tramite:
                    r["tramite"] = tramite
            r["nota"] += " (Passport Index, no oficial; tránsito sin confirmar)."
            reglas[fila["Destination"]] = {
                **r,
                "exime_con": [],
                "fuente": FUENTE,
                "verificado_en": descargado,
                "base": True,
            }
    return reglas
