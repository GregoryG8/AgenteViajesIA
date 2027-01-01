"""¿Está al día lo que usa un viaje? Reglas viejas, choques con otras fuentes y páginas cambiadas."""

from dataclasses import dataclass
from datetime import date, timedelta

AL_DIA = timedelta(days=90)  # para decidir un viaje, una regla de más de 3 meses se vuelve a mirar
CAMPOS_FUENTE = ("fuente", "transito_fuente", "costo_fuente", "documentos_fuente")


@dataclass
class Revision:
    nombre: str  # país (ISO) o aerolínea del programa de stopover
    rol: str  # destino | stopover | escala | programa
    estado: str  # al_dia | revisar
    motivos: list[str]
    fuentes: list[str]


def fuentes_de(regla: dict) -> list[str]:
    return list(dict.fromkeys(regla[k] for k in CAMPOS_FUENTE if regla.get(k)))


def revisar(
    items: list[tuple[str, str, dict | None]],
    base: dict[str, dict],
    hoy: date,
    paginas: dict[str, str],
    travelbuddy: dict[str, str] | None = None,
) -> list[Revision]:
    """`items`: (nombre, rol, regla curada o None). `paginas`: url → igual | cambio | nueva | no_se_pudo.
    `travelbuddy`: país → entrada según Travel Buddy (segunda opinión no oficial)."""
    revisiones = []
    for nombre, rol, r in items:
        motivos = []
        if r is None:
            if nombre in base:
                motivos.append("sin regla curada: solo Passport Index (no oficial); búscale fuente oficial")
                fuentes = [base[nombre]["fuente"]]
            else:
                motivos.append("sin regla para este país")
                fuentes = []
        else:
            fuentes = fuentes_de(r)
            if hoy - r["verificado_en"] > AL_DIA:
                motivos.append(f"verificada hace {(hoy - r['verificado_en']).days} días")
            # `acepta_base`: diferencia ya verificada a mano (la otra fuente usa otra categoría para lo mismo)
            otras = {
                "Passport Index": base.get(nombre, {}).get("entrada"),
                "Travel Buddy (no oficial)": (travelbuddy or {}).get(nombre),
            }
            for quien, e in otras.items():
                if "entrada" in r and e and e not in (r["entrada"], r.get("acepta_base")):
                    motivos.append(f"{quien} dice entrada «{e}» y la regla curada «{r['entrada']}»")
            for url in fuentes:
                if paginas.get(url) == "cambio":
                    motivos.append(f"la página cambió desde la última revisión: {url}")
                elif paginas.get(url) == "no_se_pudo":
                    motivos.append(f"no se pudo leer sola (ábrela tú): {url}")
        revisiones.append(Revision(nombre, rol, "revisar" if motivos else "al_dia", motivos, fuentes))
    return revisiones
