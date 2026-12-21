import socket

import pytest


@pytest.fixture(autouse=True)
def sin_red(monkeypatch):
    """Los tests nunca salen a internet: cualquier conexión falla."""

    def bloqueado(*args, **kwargs):
        raise RuntimeError("Test intentó abrir una conexión de red")

    monkeypatch.setattr(socket.socket, "connect", bloqueado)
    monkeypatch.setattr(socket, "create_connection", bloqueado)
