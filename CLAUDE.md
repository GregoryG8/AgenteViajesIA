# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Agente de viajes personal (Python 3.12, `uv`, Windows). El diseño completo, las fases y las reglas están en `PLAN.md`; síguelo al implementar. Estado: Fase 1 (matriz de fechas con Google Flights) implementada.

## Comandos
- Tests (sin internet; `tests/conftest.py` bloquea sockets): `uv run pytest`
- Un test: `uv run pytest tests/unit/test_matriz.py::test_matriz_refina_alrededor_de_la_fecha_mas_barata -q`
- Lint: `uv run ruff check src tests`
- Perfil (obligatorio antes de buscar): `uv run viajes perfil --nacionalidad CO [--visa US]` → `data/perfil.json`
- Listas de visas del perfil (sin visa / trámite en línea / consulado / escala sin salir del aeropuerto): `uv run viajes visas [--json]` (`Evaluador.listas`). Toda regla con `entrada` = `tramite` o `requiere_visa` lleva `tramite` (autorizacion | evisa | visa_llegada | consular) y, si hay fuente, `tiempo` y `costo`; un test lo exige.
- CLI: `uv run viajes matriz CLO NRT --desde 2027-11-01 --hasta 2028-01-10 --dias 15,20,30 --max-consultas 40 [--json] [--sin-cache] [--bodega 1] [--adultos 2] [--incluir-con-visa]`
- **Lo más barato entre fechas** (lo que se usa normalmente; la salida se agrupa en listas de visa con `Evaluador.categoria`: sin visa, solo escala, eVisa en línea, visa consular): `uv run viajes mejor CLO,BOG NRT --desde 2027-11-01 --hasta 2028-01-10 --dias 15,20,30 [--dias-hub 1-4] [--top-fechas 2] [--max-consultas 60] [--pausa 8]`. `servicios.buscar_mejor`: matriz directa con 40 % del presupuesto y stopovers en los `top_fechas` pares más baratos con el resto, sobre una sola `FuenteProtegida`. Repetirlo dentro de las 6 h de caché retoma sin repetir peticiones.
  - Prefiltro gratis con Travelpayouts (`fuentes/travelpayouts.py`, token `TRAVELPAYOUTS_TOKEN` en el entorno o en `.env`): con token, `mejor` revisa todos los hubs viables de `datos/hubs.txt` con precios orientativos (`motor.escalas.ordenar_hubs`) y Google solo confirma los `--hubs-google` (4) mejores. Si falla o no hay token, sigue solo con Google. Sus precios nunca se muestran como precio final.
  - `mejor` imprime también una rejilla de fechas flexibles por lista (días × semana de salida) y avisa con ★ si un tiquete ya pasa por el hub de una aerolínea con programa de stopover (`datos/programas_stopover.toml`, cada uno con `fuente` y `verificado_en`; un test lo exige). Los pares de fechas para stopover dejan margen: regreso + max(`--dias-hub`) ≤ `--hasta`.
  - `matriz`, `mejor` y `escalas` no gastan consultas fuera de lo que se vende ni de la cuota: `cli._en_venta` recorta `--hasta` a hoy + 330 días (`DIAS_EN_VENTA`) y avisa desde cuándo buscar el resto; con SerpApi, `cli._con_cuota` lee `SerpApi.disponibles()` (API de cuenta, gratis; máx. 50/h) y baja `--max-consultas`, o sale con código 3 si no queda nada.
  - Calendario de SerpApi (`google_flights_calendar`, 1 búsqueda = precio por cada fecha de salida): `motor/matriz.py` lo usa para elegir la rejilla gruesa (alternando duraciones) si no caben todas las fechas y cuesta ≤ 1/3 del presupuesto. Ignora `exclude_conns`, así que `servicios.busqueda._calendario` lo apaga cuando la búsqueda filtra escalas por visa (con un perfil sin visa de EE. UU. dio 10 % peor). `--sin-calendario` lo apaga siempre.
- Grafo de caminos baratos, gratis (solo Travelpayouts, no gasta SerpApi): `uv run viajes grafo BOG NRT --meses 2027-10,2027-11 [--max-hubs 2] [--top 5] [--json]` (`servicios/grafo.py` + `motor/grafo.py`). Caminos origen → 1–2 hubs → destino con tiquetes separados, por lista de visa; «≈» = tramo sin dato del mes, se usó otra fecha. Un tiquete único origen⇄destino va a «sin dato» (no se sabe por dónde conecta). Úsalo para elegir los `--hubs` de `mejor`.
- Stopover de un programa de aerolínea (un solo tiquete multi-ciudad, solo SerpApi): `uv run viajes programa BOG NRT --hub IST --aerolinea TK --ida 2027-10-17 --regreso 2027-11-16 [--dias 2-4] [--json]` (`servicios/programa.py`). Compara el mismo tiquete sin parar con salir del hub k días después de tu salida. `ConsultaVuelo.escala_en/fecha_escala/aerolineas` solo salen en el JSON si tienen valor (la clave de caché de lo demás no cambia); Google directo los rechaza. SerpApi `type=3` solo detalla el primer tramo y `price` es el total; los aeropuertos van solo dentro de `multi_city_json`.
- Stopover con tiquetes separados (origen⇄hub + hub⇄destino, 1–4 días en el hub, compara con el directo): `uv run viajes escalas BOG NRT --ida 2027-03-07 --regreso 2027-03-22 [--dias 1-4] [--hubs MAD,CDG] [--top-hubs 3] [--max-consultas 40] [--json]`. Motor en `motor/escalas.py`; descarta hubs cuya `entrada` exige visa y combinaciones con menos de 12 h reales en el hub a la ida.
  - Código de salida 3 = la fuente se bloqueó (se imprimen resultados parciales).
  - BD en `data/viajes.db` (o `VIAJES_DB`); HTML inesperado se guarda en `data/depuracion/`.

## Arquitectura (hexagonal ligera)
- `dominio/` (modelos pydantic, `FuenteVuelos` Protocol, `FuenteBloqueada`) y `motor/` (lógica pura) no importan infraestructura.
- `fuentes/google_flights.py`: descarga con `primp` propio (para ver HTTP status y URL final → detectar 429, `/sorry/`, consentimiento) y parsea con `fast_flights.parser.parse`. API de fast-flights 3.x (`create_query`/`FlightQuery`), no la 2.x.
- Fuente de vuelos: si hay `SERPAPI_KEY` (entorno o `.env`), la CLI usa `fuentes/serpapi.py` (Google Flights por API: 250 búsquedas/mes gratis, 50/h; `exclude_conns` = hubs de `datos/hubs.txt` no permitidos); si no, la descarga directa de Google, que desde el 21-dic-2026 devuelve «Verifying...» tras pocas consultas. Elección en `cli._fuente_vuelos`.
- `fuentes/base.py` `FuenteProtegida`: caché SQLite (TTL 6 h), pausa aleatoria solo entre peticiones de red, y cortacircuito persistente de 24 h en `estado_fuentes`. Toda fuente nueva debe ir detrás de ella.
- `servicios/` une motor + fuente protegida + repo; la CLI (`cli/main.py`, Typer) y futuras interfaces solo llaman a `servicios/`.
- Migraciones: archivos `almacen/migraciones/NNN_*.sql`, versión en `PRAGMA user_version`.

## Reglas que el código debe respetar
- Ante bloqueo/CAPTCHA se para y no se reintenta; nada de proxies, stealth ni resolvedores de CAPTCHA.
- Nunca pagar, reservar ni enviar formularios. Nunca guardar tarjetas; pasaporte solo cifrado.
- En ida y vuelta, Google solo detalla los tramos de ida; `precio` es el total ida+vuelta y `regreso` queda vacío.
- Fixtures de respuestas reales en `tests/fixtures/` (HTML comprimido `.gz`); los sintéticos se marcan como tales en el test.
- Migración: `visas/evaluador.py` + `visas/reglas.toml` (curado, cada regla con `fuente` y `verificado_en`; un test lo exige) + `datos/aeropuertos.csv` (IATA→país). Tránsito con el mismo tiquete usa `transito`; stopover o tiquetes separados usan `entrada`.
- Google Flights: una página válida sin itinerarios (ambos bloques null) significa "sin resultados", no bloqueo. `parsear()` lee los DOS bloques: payload[2] "mejores" y payload[3] "otros" (fast-flights solo lee el [3]). `connecting_airports` es una lista de PERMITIDOS (verificado). Con perfil y sin `--incluir-con-visa`, la matriz pasa como permitidos los hubs de `datos/hubs.txt` cuyo país no exige visa de tránsito (`Evaluador.hubs`); así las opciones vía EE. UU. no ocupan los ~12 cupos de Google.
