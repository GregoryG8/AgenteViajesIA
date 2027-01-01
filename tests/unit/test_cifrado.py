import pytest
from cryptography.fernet import Fernet

from viajes.almacen.cifrado import guardar, leer, obtener_clave

DATOS = {"numero": "AB1234567", "nombres": "Ana"}  # sintéticos


def test_el_pasaporte_se_guarda_cifrado_y_solo_se_abre_con_su_clave(tmp_path):
    ruta, clave = tmp_path / "pasaporte.enc", Fernet.generate_key()
    assert leer(ruta, clave) is None
    guardar(ruta, DATOS, clave)
    assert b"AB1234567" not in ruta.read_bytes() and b"Ana" not in ruta.read_bytes()
    assert leer(ruta, clave) == DATOS
    with pytest.raises(ValueError, match="clave"):
        leer(ruta, Fernet.generate_key())


class LlaveroFalso:
    def __init__(self):
        self.guardado = {}

    def get_password(self, servicio, usuario):
        return self.guardado.get((servicio, usuario))

    def set_password(self, servicio, usuario, clave):
        self.guardado[servicio, usuario] = clave


def test_la_clave_se_crea_una_vez_en_el_llavero_del_sistema():
    llavero = LlaveroFalso()
    clave = obtener_clave(llavero)
    assert Fernet(clave) and obtener_clave(llavero) == clave and len(llavero.guardado) == 1
