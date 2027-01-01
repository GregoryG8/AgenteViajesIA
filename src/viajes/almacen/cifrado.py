"""Datos del pasaporte cifrados con Fernet; la clave vive en el llavero del sistema, nunca en data/.

En Windows el llavero es el Administrador de credenciales. Sin la clave, el archivo no se puede leer.
"""

import json
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

SERVICIO, USUARIO = "viajes-agente", "clave-pasaporte"


def obtener_clave(llavero=None) -> bytes:
    """La clave Fernet del llavero; la crea la primera vez."""
    if llavero is None:
        import keyring as llavero  # solo al usarla: los tests y el resto de comandos no tocan el llavero
    clave = llavero.get_password(SERVICIO, USUARIO)
    if clave is None:
        clave = Fernet.generate_key().decode()
        llavero.set_password(SERVICIO, USUARIO, clave)
    return clave.encode()


def guardar(ruta: Path, datos: dict, clave: bytes) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_bytes(Fernet(clave).encrypt(json.dumps(datos, ensure_ascii=False).encode()))


def leer(ruta: Path, clave: bytes) -> dict | None:
    """None si no se ha guardado nada."""
    if not ruta.exists():
        return None
    try:
        return json.loads(Fernet(clave).decrypt(ruta.read_bytes()))
    except InvalidToken:
        raise ValueError(f"No se pudo descifrar {ruta}: la clave del llavero no es la que lo cifró") from None
