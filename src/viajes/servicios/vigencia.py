"""Revisa si las páginas oficiales de un viaje cambiaron, con sus huellas guardadas en data/."""

import json
import random
import time
from collections.abc import Callable
from datetime import date
from pathlib import Path

from viajes.fuentes.paginas import huella as huella_pagina


def revisar_paginas(
    verificadas: dict[str, date],
    ruta: Path,
    hoy: date,
    huella: Callable[[str], str] = huella_pagina,
    pausa: tuple[float, float] = (0.0, 0.0),
) -> dict[str, str]:
    """url → nueva | igual | cambio | no_se_pudo. `verificadas`: url → fecha en que se verificó su regla.

    La primera huella, o la de después de volver a verificar la regla, es la referencia; un cambio
    sigue avisando hasta que alguien revisa la página y actualiza `verificado_en`.
    """
    guardadas = json.loads(ruta.read_text(encoding="utf-8")) if ruta.exists() else {}
    estados = {}
    for i, (url, verificada) in enumerate(verificadas.items()):
        if i:
            time.sleep(random.uniform(*pausa))  # bajo volumen: una página a la vez
        try:
            h = huella(url)
        except (OSError, ValueError):  # 403, 429, sin red: no se insiste
            estados[url] = "no_se_pudo"
            continue
        previa = guardadas.get(url)
        if previa is None or date.fromisoformat(previa["fecha"]) <= verificada:
            guardadas[url] = {"huella": h, "fecha": str(hoy)}
            estados[url] = "nueva" if previa is None or previa["huella"] != h else "igual"
        else:
            estados[url] = "igual" if previa["huella"] == h else "cambio"
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(json.dumps(guardadas, indent=1), encoding="utf-8")
    return estados
