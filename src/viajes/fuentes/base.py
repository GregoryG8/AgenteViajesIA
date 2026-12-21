"""Envoltorio común de toda fuente: caché, pausa entre peticiones y cortacircuito.

Regla del proyecto: ante un bloqueo se para y se recuerda durante `bloqueo`;
nunca se reintenta ni se intenta evadir.
"""

import hashlib
import random
import time
from collections.abc import Callable
from datetime import datetime, timedelta

from viajes.almacen.sqlite_repo import RepoSQLite
from viajes.dominio.errores import FuenteBloqueada
from viajes.dominio.modelos import ConsultaVuelo, Vuelo
from viajes.dominio.puertos import FuenteVuelos


class FuenteProtegida:
    def __init__(self, fuente: FuenteVuelos, repo: RepoSQLite, *,
                 ttl: timedelta = timedelta(hours=6),
                 pausa: tuple[float, float] = (2.0, 4.0),
                 bloqueo: timedelta = timedelta(hours=24),
                 usar_cache: bool = True,
                 ahora: Callable[[], datetime] = datetime.now,
                 dormir: Callable[[float], None] = time.sleep,
                 aleatorio: Callable[[float, float], float] = random.uniform):
        self.fuente, self.repo = fuente, repo
        self.nombre = fuente.nombre
        self.ttl, self.pausa, self.bloqueo, self.usar_cache = ttl, pausa, bloqueo, usar_cache
        self._ahora, self._dormir, self._aleatorio = ahora, dormir, aleatorio
        self.consultas_red = 0
        self.desde_cache = 0

    def buscar(self, c: ConsultaVuelo) -> list[Vuelo]:
        consulta_json = c.model_dump_json()
        clave = hashlib.sha256(f"{self.nombre}|{consulta_json}".encode()).hexdigest()
        ahora = self._ahora()

        if self.usar_cache and (vuelos := self.repo.obtener_cache(clave, ahora)) is not None:
            self.desde_cache += 1
            return vuelos

        if motivo := self.repo.bloqueo(self.nombre, ahora):
            raise FuenteBloqueada(self.nombre, f"sigue bloqueada: {motivo}")

        if self.consultas_red:
            self._dormir(self._aleatorio(*self.pausa))
        self.consultas_red += 1
        try:
            vuelos = self.fuente.buscar(c)
        except FuenteBloqueada as e:
            self.repo.bloquear(self.nombre, self._ahora() + self.bloqueo, e.motivo)
            raise

        ahora = self._ahora()
        self.repo.guardar_cache(clave, self.nombre, consulta_json, vuelos, ahora, ahora + self.ttl)
        self.repo.registrar_minimo(c, self.nombre, vuelos, ahora)
        return vuelos
