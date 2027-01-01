"""Huella de una página oficial, para saber si cambió desde que se verificó una regla.

Una petición por página, con un User-Agent honesto; si el sitio bloquea (403, 429) no se insiste.
"""

import hashlib
import re
import urllib.request
from collections.abc import Callable

UA = "viajes-agente/0.1 (uso personal: revisa si cambió una página oficial)"


def bajar_bytes(url: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=30) as r:
        return r.read()


def huella(url: str, bajar: Callable[[str], bytes] = bajar_bytes) -> str:
    """SHA-256 del texto visible (sin scripts, estilos ni espacios de más); de un PDF, del archivo."""
    cuerpo = bajar(url)
    if not cuerpo.lstrip().startswith(b"%PDF"):
        texto = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", cuerpo.decode("utf-8", "replace"))
        cuerpo = " ".join(re.sub(r"<[^>]+>", " ", texto).split()).encode()
    return hashlib.sha256(cuerpo).hexdigest()
