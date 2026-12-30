"""Une resultados de varias consultas o fuentes: el mismo itinerario queda una vez, con el precio menor."""

from viajes.dominio.modelos import Vuelo


def clave(v: Vuelo) -> tuple:
    """Mismo itinerario = mismas aerolíneas, mismos tramos a la misma hora y mismo regreso."""
    return (
        tuple(sorted(v.aerolineas)),
        tuple((t.origen, t.destino, t.salida, t.llegada) for t in v.ida),
        v.fecha_regreso,
    )


def unir(vuelos: list[Vuelo]) -> list[Vuelo]:
    """Ordenados por precio; en empate, por duración y escalas. Se anotan todas las fuentes que lo dieron."""
    unicos: dict[tuple, Vuelo] = {}
    for v in sorted(vuelos, key=lambda v: (v.precio, v.duracion_min, v.escalas)):
        if (k := clave(v)) not in unicos:
            unicos[k] = v.model_copy()
        elif v.fuente not in (u := unicos[k]).fuente.split("+"):
            u.fuente = f"{u.fuente}+{v.fuente}"
    return list(unicos.values())
