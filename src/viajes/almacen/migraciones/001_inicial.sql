-- Fase 1: caché de consultas, historial de precios y estado de fuentes.
CREATE TABLE cache_consultas (
    clave         TEXT PRIMARY KEY,          -- sha256(fuente + consulta normalizada)
    fuente        TEXT NOT NULL,
    consulta_json TEXT NOT NULL,
    vuelos_json   TEXT NOT NULL,
    creado_en     TEXT NOT NULL,             -- ISO 8601, hora local
    expira_en     TEXT NOT NULL
);

CREATE TABLE historial_precios (
    id            INTEGER PRIMARY KEY,
    origen        TEXT NOT NULL,
    destino       TEXT NOT NULL,
    fecha_ida     TEXT NOT NULL,
    fecha_regreso TEXT,
    fuente        TEXT NOT NULL,
    aerolineas    TEXT NOT NULL,
    escalas       INTEGER NOT NULL,
    precio        TEXT NOT NULL,             -- Decimal como texto: sin errores de coma flotante
    moneda        TEXT NOT NULL,
    consultado_en TEXT NOT NULL
);
CREATE INDEX ix_historial_ruta
    ON historial_precios (origen, destino, fecha_ida, fecha_regreso, consultado_en);

CREATE TABLE estado_fuentes (
    fuente          TEXT PRIMARY KEY,
    bloqueada_hasta TEXT,
    ultimo_error    TEXT
);
