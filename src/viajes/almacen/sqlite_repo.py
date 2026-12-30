import json
import sqlite3
from datetime import datetime
from pathlib import Path

from pydantic import TypeAdapter

from viajes.dominio.modelos import ConsultaVuelo, Vuelo

MIGRACIONES = Path(__file__).parent / "migraciones"
_VUELOS = TypeAdapter(list[Vuelo])


class RepoSQLite:
    def __init__(self, ruta: str | Path):
        if ruta != ":memory:":
            Path(ruta).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(ruta)
        self.db.row_factory = sqlite3.Row
        self._migrar()

    def _migrar(self) -> None:
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        for archivo in sorted(MIGRACIONES.glob("*.sql")):
            n = int(archivo.name.split("_")[0])
            if n > version:
                with self.db:
                    self.db.executescript(archivo.read_text(encoding="utf-8"))
                    self.db.execute(f"PRAGMA user_version = {n}")

    # --- caché ---
    def obtener_cache(self, clave: str, ahora: datetime) -> list[Vuelo] | None:
        texto = self.obtener_cache_texto(clave, ahora)
        return _VUELOS.validate_json(texto) if texto is not None else None

    def guardar_cache(
        self,
        clave: str,
        fuente: str,
        consulta_json: str,
        vuelos: list[Vuelo],
        ahora: datetime,
        expira: datetime,
    ) -> None:
        self.guardar_cache_texto(
            clave, fuente, consulta_json, _VUELOS.dump_json(vuelos).decode(), ahora, expira
        )

    # la columna se llama vuelos_json, pero guarda cualquier respuesta en JSON (p. ej. un calendario)
    def obtener_cache_texto(self, clave: str, ahora: datetime) -> str | None:
        fila = self.db.execute(
            "SELECT vuelos_json FROM cache_consultas WHERE clave = ? AND expira_en > ?",
            (clave, ahora.isoformat()),
        ).fetchone()
        return fila[0] if fila else None

    def guardar_cache_texto(
        self, clave: str, fuente: str, consulta_json: str, texto: str, ahora: datetime, expira: datetime
    ) -> None:
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO cache_consultas VALUES (?, ?, ?, ?, ?, ?)",
                (clave, fuente, consulta_json, texto, ahora.isoformat(), expira.isoformat()),
            )

    # --- historial ---
    def registrar_minimo(self, c: ConsultaVuelo, fuente: str, vuelos: list[Vuelo], ahora: datetime) -> None:
        # un tiquete multi-ciudad o de una sola aerolínea no es el precio de la ruta en esas fechas
        if not vuelos or c.escala_en or c.aerolineas:
            return
        v = min(vuelos, key=lambda x: x.precio)
        with self.db:
            self.db.execute(
                "INSERT INTO historial_precios (origen, destino, fecha_ida, fecha_regreso, fuente,"
                " aerolineas, escalas, precio, moneda, consultado_en) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    c.origen,
                    c.destino,
                    c.fecha_ida.isoformat(),
                    c.fecha_regreso.isoformat() if c.fecha_regreso else None,
                    fuente,
                    json.dumps(v.aerolineas),
                    v.escalas,
                    str(v.precio),
                    v.moneda,
                    ahora.isoformat(),
                ),
            )

    def historial(self, origen: str, destino: str) -> list[dict]:
        filas = self.db.execute(
            "SELECT * FROM historial_precios WHERE origen = ? AND destino = ? ORDER BY consultado_en",
            (origen, destino),
        ).fetchall()
        return [dict(f) for f in filas]

    # --- estado de fuentes (cortacircuito) ---
    def bloqueo(self, fuente: str, ahora: datetime) -> str | None:
        """Motivo del bloqueo si sigue vigente; None si la fuente está libre."""
        fila = self.db.execute(
            "SELECT ultimo_error FROM estado_fuentes WHERE fuente = ? AND bloqueada_hasta > ?",
            (fuente, ahora.isoformat()),
        ).fetchone()
        return fila[0] if fila else None

    def desbloquear(self, fuente: str) -> bool:
        with self.db:
            return self.db.execute("DELETE FROM estado_fuentes WHERE fuente = ?", (fuente,)).rowcount > 0

    def bloquear(self, fuente: str, hasta: datetime, motivo: str) -> None:
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO estado_fuentes VALUES (?, ?, ?)", (fuente, hasta.isoformat(), motivo)
            )
