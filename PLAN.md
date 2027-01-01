# PLAN: Agente de viajes personal (AgenteViajesIA)

Herramienta personal, local y gratuita. El agente **nunca** paga, emite tiquetes ni envía formularios oficiales: prepara todo y el usuario confirma.

## 0. Verificación de la documentación (dic-2026): qué cambió

| Pieza | Lo que asumías | Lo que dice la documentación actual | Impacto en el plan |
|---|---|---|---|
| `fast-flights` | Librería de Google Flights | **v3.1.0** (ago-2026, Python ≥3.10). La API cambió frente a 2.x: ahora es `create_query(flights=[FlightQuery(date, from_airport, to_airport)], trip, seat, passengers=Passengers(adults=…), currency="COP", max_stops, checked_bags, carry_on_bags, hide_separate_and_self_transfer)` → `get_flights(query)` → `ResultList` de `Flights` (`price: int\|None`, `airlines`, `flights[]` con `from_airport.code`, `departure`, `duration` en min). Lanza `FlightsNotFound`. `query.url()` da el enlace a Google Flights. | Los tutoriales con `FlightData`/`fetch_mode` están obsoletos. **No devuelve la franquicia de equipaje**: `checked_bags=1` suma al precio la tarifa *estimada* de la maleta. **No hay URL de reserva directa**: se usa `query.url()`. |
| `fast-flights`: cómo descarga | Petición normal | El fetcher por defecto usa `primp`, que **imita la huella TLS de un navegador**. Acepta `proxy=`. | ✅ **Aceptado por el usuario.** Sin proxies, con pausas, y se detiene si hay bloqueo. Respaldo: Playwright con tu propio navegador (sección 1b). |
| SerpApi | 250 búsquedas/mes gratis | Confirmado: **250/mes y máximo 50/hora**. Solo cuentan las búsquedas exitosas. El engine `google_flights` existe (`departure_id`/`arrival_id` aceptan varios códigos separados por comas, `outbound_date`, `return_date`, `type=1/2`, `currency`, `adults`, `travel_class`). | Respaldo y presupuesto: contador de cuota en SQLite. Como acepta varios aeropuertos por consulta, abarata la Fase 2. |
| Travel Buddy | API gratuita de visas | **API v2 vía RapidAPI** (`X-RapidAPI-Key`). `POST /v2/visa/check` con body `{"passport":"CO","destination":"JP"}` (ISO alfa-2). El plan gratuito da **120 peticiones/mes** (según travel-buddy.ai; la página de precios de RapidAPI no cargó). Campos: `data.visa_rules.primary_rule{name,duration,color}`, `exception_rules[]`, `destination.passport_validity`, `mandatory_registration`. Los errores de pareja llegan como HTTP 200 con `"error": true`. Los datos son **"unofficial"**. | **No cubre visas de tránsito**: hace falta una tabla local curada de reglas de tránsito (con fuente y fecha). Caché de 30 días. Siempre se muestra un aviso con enlace a la fuente oficial. |
| Ollama | Modelo local con tool calling | La librería `ollama` 0.6.5 funciona como lo describes: `chat(model, messages, tools=[func])`. Acepta funciones Python con docstring estilo Google o un esquema JSON. Lees `response.message.tool_calls` y devuelves `{'role':'tool','content':…,'tool_name':…}`. **Ollama no está instalado** en tu PC. | Con tu hardware (CPU de 4 núcleos, iGPU Vega 8 que probablemente Ollama no acelera, ~10 GB de RAM) solo es realista un modelo de **≤4B parámetros en CPU**: lento (varios segundos por turno) y menos fiable eligiendo herramientas. Ver riesgos y Fase 5. |
| Python | — | Tienes Python 3.14.5 y uv 0.13.7. | Fijar **Python 3.12** en `uv` (`.python-version`) hasta confirmar que `primp`/`protobuf` tienen wheels para 3.14 en Windows. |

## 1. Arquitectura

Hexagonal ligera: `dominio` y `motor` no importan nada de infraestructura (ni SQLite, ni HTTP, ni Ollama). Las fuentes, el almacenamiento y el LLM son adaptadores detrás de `Protocol`s.

```mermaid
flowchart LR
  subgraph Interfaces
    CLI[CLI Typer + Rich]
    ST[Streamlit - Fase 8]
    AG[Agente LLM]
    TS[Programador de tareas de Windows] --> CLIA[viajes alertas revisar]
  end
  AG -->|tool calls| TOOLS[agente/herramientas.py]
  CLI --> SVC
  TOOLS --> SVC
  CLIA --> SVC
  subgraph Núcleo["Núcleo (Python puro, sin I/O)"]
    SVC[servicios: casos de uso] --> MAT[motor/matriz]
    SVC --> CMP[motor/comparador]
    SVC --> EST[motor/estrategias]
    SVC --> VIS[visas/evaluador]
    DOM[(dominio: modelos + puertos)]
  end
  MAT --> PF{{Puerto FuenteVuelos}}
  PF --> GF[fuentes/google_flights]
  PF --> SA[fuentes/serpapi]
  PF --> AV[fuentes/avianca... Playwright - futuro]
  SVC --> PR{{Puerto Repositorio}}
  PR --> SQL[(almacen/sqlite)]
  VIS --> TB[visas/travelbuddy] & TR[visas/transito.yaml]
  AG --> PL{{Puerto ProveedorLLM}}
  PL --> OL[llm/ollama] & CL[llm/claude]
  GF & SA --> GUARD[fuentes/base: limitador, caché, cortacircuito]
```

## 1b. Fuentes de datos

Verificado en dic-2026. "Sin confirmar" quiere decir que no se pudo comprobar en la fuente oficial.

| Fuente | Estado | Uso en el plan |
|---|---|---|
| `fast-flights` 3.1 (`primp`) | Desde el 21-dic-2026 Google responde «Verifying...» tras pocas consultas: cortacircuito activo, **no se evade**. Su parser sigue en uso. | Solo si no hay `SERPAPI_KEY` |
| Playwright + `FetchIntegration` propio | Chromium real, visible, con perfil persistente: abre `query.url()` y devuelve `page.content()` al parser de fast-flights. Si Google pide consentimiento, lo aceptas tú una vez a mano. | Respaldo de `primp` (Fase 2) |
| ❌ Playwright: calendario de precios de Google Flights | Descartado: Google directo bloquea y no se evade. Lo reemplaza el calendario de SerpApi. | — |
| ✅ Travelpayouts / Aviasales Data API (`/aviasales/v3/prices_for_dates`) | Integrada (token en `.env`). Precios en caché de búsquedas de otros usuarios. Cobertura desde BOG para oct–nov 2027: escasa por mes (4 de 58 hubs), mejor sin mes (32 de 58). Máximo 30 días entre el mes de salida y el de regreso. | Ordena hubs en `mejor` y arma `viajes grafo`; nunca precio final |
| ✅ SerpApi `google_flights` | Fuente principal desde el 22-dic-2026. 250/mes; la doc del plan gratis dice 50/h (la cuenta reporta 250): se respeta 50/h leyendo `account.json`, que no gasta búsquedas. Admite multi-ciudad (`type=3`) e `include_airlines`. | Principal |
| ✅ SerpApi `google_flights_calendar` | 1 búsqueda = precio de cada fecha de salida de un rango (35 fechas en la prueba). **Ignora `exclude_conns`** (verificado el 29-dic-2026): es el mínimo por cualquier ruta. | Ordena fechas en la matriz solo si la búsqueda no filtra escalas (Fase 2b) |
| Aerolíneas directas (Avianca, LATAM, Wingo, JetSMART, Copa, Arajet) con Playwright y `page.on("response")` | Varias tienen protección antibots. Sus términos suelen prohibir el scraping. | Fase 9, una por una y con diagnóstico previo |
| ❌ Amadeus Self-Service | Cerrado el 17-jul-2026; solo queda Enterprise. | — |
| ❌ Skyscanner API | Solo para socios con reservas. | — |
| ⏸ Kiwi Tequila | Estado de los registros sin confirmar. | Revisar a mano |
| ❌ Duffel / SearchApi.io | Duffel es para vender (cobra por orden). SearchApi.io solo da 100 búsquedas de prueba y luego cuesta $40/mes. | — |
| ❌ Kayak / Skyscanner web | Antibots fuerte y términos que lo prohíben. | — |

**Orden de uso (29-dic-2026):** `cache → travelpayouts (ordena hubs) → serpapi_calendario (ordena fechas, solo sin filtro de escalas) → serpapi → google_flights (primp, bloqueado)`. Los prefiltros solo **ordenan candidatos**; el precio que se muestra siempre sale de una `FuenteVuelos`.

**Nota legal:** los términos de Google (30-jul-2026) prohíben el acceso automatizado contra robots.txt y el scraping. fast-flights y Playwright sobre Google Flights caen ahí. Es un riesgo aceptado por el usuario: uso personal y de bajo volumen.

### Estructura de carpetas
```
AgenteViajesIA/
  pyproject.toml  .python-version  .env.example  PLAN.md  CLAUDE.md
  src/viajes/
    dominio/      modelos.py (pydantic)  puertos.py (Protocols)  errores.py
    motor/        matriz.py  comparador.py  estrategias.py  aeropuertos.py
    servicios/    busqueda.py  alertas.py  itinerario.py  visas.py   # casos de uso; el único lugar que une núcleo y puertos
    fuentes/      base.py (FuenteProtegida: pausa, caché, detección de bloqueo)  google_flights.py  google_navegador.py  google_calendario.py  travelpayouts.py  serpapi.py  aerolineas/ (Fase 9)
    visas/        travelbuddy.py  transito.yaml  evaluador.py
    almacen/      sqlite_repo.py  migraciones/001_inicial.sql ...  cifrado.py
    exportar/     markdown.py  ics.py
    agente/       herramientas.py  bucle.py  llm/ollama.py  llm/claude.py
    cli/          main.py
    config.py     # pydantic-settings: .env + valores por defecto
    datos/        aeropuertos.csv (subconjunto de OurAirports + grupos de ciudad)
  tests/  unit/  contrato/  fixtures/{google_flights,serpapi,travelbuddy}/
  data/   (gitignored) viajes.db, salidas/
```

Dependencias: `fast-flights`, `httpx`, `pydantic`, `pydantic-settings`, `typer`, `rich`, `cryptography`, `keyring`, `ollama`, `pyyaml`. Desarrollo: `pytest`, `ruff`. Más adelante: `streamlit`, `anthropic`, `playwright`, `fpdf2`. El `.ics` se escribe a mano: el formato es corto y no necesita librería.

## 2. Modelo de datos

### Pydantic (`dominio/modelos.py`)
```python
class Tramo(BaseModel):            # un segmento volado
    origen: str; destino: str            # IATA
    salida: datetime; llegada: datetime  # hora local del aeropuerto
    aerolinea: str; numero_vuelo: str | None; duracion_min: int

class Equipaje(BaseModel):
    mano_incluida: bool | None; bodega_incluidas: int | None; tarifa_bodega_estimada: Decimal | None

class Vuelo(BaseModel):            # una opción cotizada (sencillo o ida y vuelta)
    aerolineas: list[str]; precio: Decimal; moneda: str  # ISO 4217
    ida: list[Tramo]; regreso: list[Tramo] = []
    escalas: int; duracion_min: int; equipaje: Equipaje | None
    url_reserva: str; fuente: str; consultado_en: datetime
    autotransbordo: bool = False        # Google lo marca "self-transfer"
    def clave_dedupe(self) -> tuple: ... # (aerolíneas, salidas/llegadas de cada tramo)

class ConsultaVuelo(BaseModel):     # una petición a una fuente; su hash es la clave de caché
    origen: str; destino: str; fecha_ida: date; fecha_regreso: date | None
    adultos: int = 1; cabina: Literal["economy", ...] = "economy"
    maletas_bodega: int = 0; moneda: str = "COP"; max_escalas: int | None = None

class SolicitudMatriz(BaseModel):
    origenes: list[str]; destinos: list[str]
    fecha_desde: date; fecha_hasta: date; dias_min: int; dias_max: int
    max_consultas: int = 60; pausa_seg: tuple[float, float] = (2, 4); top: int = 5
    base: ConsultaVuelo                  # pasajeros, cabina, maletas, moneda

class PrecioIndicativo(BaseModel):  # de calendario o Travelpayouts; solo ordena candidatos, nunca es precio final
    origen: str; destino: str; fecha_ida: date; fecha_regreso: date | None
    precio: Decimal; moneda: str; fuente: str; visto_en: datetime

class OpcionViaje(BaseModel):       # resultado de una estrategia: 1..n Vuelos
    id: str; estrategia: Literal["ida_vuelta","dos_sencillos","open_jaw","autotransbordo","stopover"]
    vuelos: list[Vuelo]; precio_total_cop: Decimal; advertencias: list[str]

class RequisitoVisa(BaseModel):
    pais: str; rol: Literal["destino","transito"]; regla: str; duracion: str | None
    color: str | None; enlace_oficial: str | None; fuente: str; consultado_en: datetime; aviso: str
```

### Puertos (`dominio/puertos.py`)
- `FuenteVuelos`: `nombre: str`, `buscar(c: ConsultaVuelo) -> list[Vuelo]`. Puede lanzar `FuenteBloqueada`, `SinResultados` o `CuotaAgotada`.
- `FuenteCalendario`: `precios(origen, destino, desde, hasta, dias_min, dias_max) -> list[PrecioIndicativo]`. Usa la misma caché, con TTL de 12 h.
- `RepoCache`: `obtener(clave)`, `guardar(clave, vuelos, ttl)`.
- `RepoHistorial`, `RepoRutas`, `RepoPerfil`.
- `ProveedorLLM`: `chat(mensajes, herramientas) -> RespuestaLLM(texto, llamadas)`.
- `Reloj`: `ahora()`, para que los tests sean deterministas.

### Tablas SQLite (`almacen/migraciones/001_inicial.sql`, versión en `PRAGMA user_version`)
| Tabla | Columnas clave | Para qué |
|---|---|---|
| `cache_consultas` | `clave TEXT PK` (sha256 de la ConsultaVuelo + fuente), `fuente`, `consulta_json`, `vuelos_json`, `creado_en`, `expira_en` | No repetir la búsqueda en X horas (por defecto 6 h). |
| `historial_precios` | `id`, `origen`, `destino`, `fecha_ida`, `fecha_regreso`, `fuente`, `aerolineas`, `escalas`, `precio`, `moneda`, `consultado_en`; índice (`origen`,`destino`,`fecha_ida`,`fecha_regreso`,`consultado_en`) | Tendencias y alertas. Se guarda el **mínimo** de cada consulta, no todos los resultados. |
| `estado_fuentes` | `fuente PK`, `bloqueada_hasta`, `ultimo_error`, `consultas_mes`, `mes` | Cortacircuito y cuota (SerpApi 250/mes, Travel Buddy 120/mes). |
| `rutas_guardadas` | `id`, `solicitud_json` (SolicitudMatriz), `umbral_precio`, `moneda`, `activa`, `ultima_revision` | Alertas. |
| `alertas_enviadas` | `id`, `ruta_id`, `precio`, `enviado_en` | No avisar dos veces el mismo precio. |
| `cache_visas` | (`pasaporte`,`destino`) PK, `respuesta_json`, `consultado_en` | TTL de 30 días. |
| `perfil` | `id`, `nombre`, `nacionalidad`, `pasaporte_cifrado BLOB`, `visas_vigentes_json` | Pasaporte cifrado con Fernet. La clave va en el Administrador de credenciales de Windows (`keyring`), nunca en la BD ni en `.env`. Sin tarjetas, ni siquiera una tabla para ellas. |
| `itinerarios` | `id`, `nombre`, `opcion_json`, `creado_en` | Para exportar. |

Moneda: se guarda la moneda original. La conversión USD↔COP usa una tasa en `config` (actualizable a mano o con una API gratuita después) y se muestra como "≈".

## 3. Herramientas (tools) del LLM
Reglas: el LLM **nunca ve el número de pasaporte**. Las herramientas devuelven JSON **compacto** con `opcion_id`s; el detalle queda en memoria de la sesión, para que un modelo pequeño no tenga que copiar datos largos. Ninguna herramienta paga, reserva ni envía formularios. `crear_itinerario` solo genera archivos.

| Tool | Parámetros | Devuelve |
|---|---|---|
| `buscar_matriz_fechas` | `origenes[]`, `destinos[]`, `fecha_desde`, `fecha_hasta`, `dias_min`, `dias_max`, `adultos=1`, `maletas_bodega=0`, `max_consultas=60`, `top=5` | `{opciones:[{opcion_id, ida, regreso, precio, moneda, aerolineas, escalas, duracion}], consultas_red, desde_cache, detenido_por:"bloqueo"\|"limite"\|null, tiempo_estimado_seg}` |
| `buscar_vuelos` | `origen`, `destino`, `fecha_ida`, `fecha_regreso?`, `adultos`, `maletas_bodega`, `max_escalas?` | Lista corta (top N) igual a la anterior. |
| `aeropuertos_alternativos` | `ciudad_o_codigo`, `radio_km=300` | `[{iata, ciudad, distancia_km}]` desde el CSV local. |
| `comparar_estrategias` | `origen`, `destino`, `fecha_ida`, `fecha_regreso`, `estrategias[]`, `hubs_stopover[]?`, `dias_stopover?` | `[{opcion_id, estrategia, precio_total_cop, ahorro_vs_ida_vuelta, advertencias[]}]` |
| `consultar_visa` | `destino`, `escalas[]` (IATA o país) | `[RequisitoVisa]` + `aviso_no_oficial` |
| `historial_precios` | `origen`, `destino`, `fecha_ida?`, `fecha_regreso?` | `{min, max, ultimo, serie:[{fecha, precio}]}` |
| `guardar_alerta` | `opcion_id` o la SolicitudMatriz, `umbral_precio` | `{ruta_id}` |
| `listar_alertas` / `desactivar_alerta` | — / `ruta_id` | lista / ok |
| `crear_itinerario` | `opcion_ids[]`, `nombre`, `formatos=["md","ics"]` | `{archivos:[ruta]}` |

Las mismas funciones se exponen como subcomandos de la CLI: el LLM es una capa opcional, nunca la única vía.

## 4–5. Fases (cada una con tareas, criterio de terminado y cómo probarla)

**Estado al 1-ene-2027:** hechas la 1, 1b, 2, 2b y 3 (en la 2 queda en pausa el navegador con Playwright, que con SerpApi no hace falta); la 4 completa (queda «sin dato», a propósito, el costo y tiempo de la visa de Costa Rica, que no está en ningún viaje planeado); la 5 en curso (skill de OpenClaw instalada; falta la política de ejecución y probar desde Telegram); de la 6 en adelante, pendientes. Todo funciona con cualquier origen y destino: nada está atado a Tokio.

### Fase 1 (hecha): matriz de fechas + Google Flights + caché + tabla en terminal (sin LLM)
- [x] `uv init`, Python 3.12, `pyproject` con script `viajes`, ruff y pytest.
- [x] `dominio/modelos.py` (Tramo, Vuelo, ConsultaVuelo, SolicitudMatriz) y `puertos.py`.
- [x] `fuentes/google_flights.py`: ConsultaVuelo → `create_query(trip="round-trip", currency="COP", checked_bags=…)` → mapear `ResultList` → `list[Vuelo]`, con `url_reserva = query.url()`.
- [x] `fuentes/base.py`: pausa aleatoria entre peticiones, máximo de consultas, caché y **detección de bloqueo**. Una respuesta 429, una página de consentimiento o un CAPTCHA (o un HTML sin el payload esperado) lanzan `FuenteBloqueada`: se para toda la matriz, se guarda `bloqueada_hasta` y se devuelven los resultados parciales.
- [x] `motor/matriz.py`: genera los pares (ida, regreso) con `dias_min..dias_max`. Si superan `max_consultas`: primero una rejilla gruesa (cada k días) y luego refina ±1–2 días alrededor de las 3 más baratas. Calcula el tiempo estimado antes de empezar.
- [x] `almacen/sqlite_repo.py`: `cache_consultas` y `historial_precios`, con migración 001.
- [x] Bandera global `--json` (salida estable para OpenClaw y Lambda).
- [x] `cli/main.py`: `viajes matriz CLO NRT --desde 2027-11-01 --hasta 2028-01-10 --dias 15,20,30 [--adultos 2] [--bodega 1] [--max-consultas 40] [--sin-cache]`. Muestra una barra de progreso Rich y una tabla con el top 5 (fechas, precio COP, aerolíneas, escalas, duración y enlace).
- [x] Fixtures: guardar 3–4 HTML reales de Google Flights (resultados normales, sin resultados, página de consentimiento).

**Terminado cuando:** (1) el comando real imprime el top 5 y avisa el tiempo estimado; (2) repetirlo dentro del TTL hace **0 peticiones de red** (la CLI lo indica); (3) un bloqueo simulado para limpio, con mensaje y resultados parciales; (4) `uv run pytest` pasa **sin internet**.
**Cómo probarlo:** `uv run pytest`. Una ejecución real pequeña (`--max-consultas 6`) seguida de una segunda ejecución inmediata para ver el caché. Para el bloqueo, un test con un fixture de consentimiento.

### Fase 1b (hecha): viabilidad migratoria según tu pasaporte
Caso real: pasaporte colombiano sin visas de EE. UU. ni de Canadá. La primera prueba real (CLO→NRT) devolvió sobre todo rutas vía MIA, ORD, DFW o SFO, imposibles sin visa: EE. UU. no tiene tránsito sin visa.
- [x] `viajes perfil --nacionalidad CO [--visa US ...]` → `data/perfil.json` (sin número de pasaporte; ignorado por git). La CLI no busca sin perfil.
- [x] `visas/reglas.toml`: reglas curadas por nacionalidad → país, con `transito`, `entrada`, `exime_con`, `fuente` y `verificado_en`. No son oficiales. Por ahora: US, CA, JP, MX, TR y países Schengen hub.
- [x] `datos/aeropuertos.csv` (OurAirports, dominio público): IATA → país.
- [x] `visas/evaluador.py`: el peor estado de las escalas manda (`requiere_visa` > `sin_dato` > `tramite` > `libre`). Se ignoran las conexiones en el país de origen o de destino.
- [x] La matriz **descarta** las opciones con `requiere_visa` antes de rankear (`--incluir-con-visa` las muestra marcadas) y avisa del requisito del destino (Japón: visa de turismo).
- [x] `--dias 15,20,30` (duraciones sueltas o rangos).
- Pendiente: las escalas del **regreso** no se conocen (Google solo detalla la ida). Ampliar las reglas: PA, GB, AE, QA, KR, CN, BR, PE, SV, DO.

### Fase 2 (hecha): aeropuertos alternativos + comparador multifuente + SerpApi
- [x] `datos/aeropuertos.csv` (subconjunto de OurAirports) y grupos de ciudad en `datos/ciudades.toml` (TYO = NRT, HND; OSA = KIX, ITM, UKB; LON, PAR, NYC, SEL… 22 ciudades, con fuente). Solo códigos que no son también un aeropuerto (IST, BKK, MEX quedan como aeropuerto).
- [x] Expansión de aeropuertos (`visas/evaluador.aeropuertos_de`). Cambio: SerpApi acepta varios aeropuertos en una consulta (`NRT,HND`), así que una ciudad **cuesta una sola búsqueda** y no hace falta la pasada barata. Google directo no lo admite: la CLI pide SerpApi o los aeropuertos sueltos. La matriz sigue aceptando varios orígenes y destinos (`CLO,BOG`).
- [x] `fuentes/serpapi.py` (`engine=google_flights`). Cambio: es la fuente **principal** (Google directo bloquea). La cuota se lee de `account.json` (`SerpApi.disponibles`) y `--max-consultas` se baja a lo que queda.
- [x] `motor/comparador.py` (`unir`): une resultados, deduplica por `clave` (aerolíneas, tramos y horas, regreso; queda el más barato y se anotan las fuentes) y ordena por precio; en empate, por duración y escalas. Lo usa la matriz.
- [x] `viajes historial BOG NRT [--ida] [--regreso] [--json]`: mínimo, máximo, último y serie de lo ya buscado (no gasta consultas). No guarda multi-ciudad ni búsquedas de una sola aerolínea.

**Terminado cuando:** `viajes matriz CLO,BOG,MDE TYO,OSA …` respeta `max_consultas` y la tabla muestra el aeropuerto de cada opción. Con Google Flights "bloqueada" (simulado) usa SerpApi y lo indica.
- [x] **Pedirle a Google que evite escalas imposibles.** *Hecho: `Evaluador.hubs` y `exclude_conns` en SerpApi.* Verificado el 21-dic-2026: `FlightQuery.connecting_airports` es una **lista de permitidos**. Con `[BOG, MAD, DOH, CCS, IST, PTY]`, CLO→NRT devolvió solo rutas vía esos hubs (Qatar vía CCS y DOH, Turkish vía PTY e IST, Iberia vía MAD), ninguna por EE. UU. Tarea: derivar la lista de hubs permitidos de `reglas.toml` (estados libre o trámite) más los aeropuertos del país de origen, y pasarla en cada consulta.
- [x] **Ventana de venta:** *Hecho: `cli._en_venta` recorta `--hasta` a hoy + 330 días y dice desde cuándo buscar el resto. Las alertas (Fase 6) siguen pendientes.* el 21-dic-2026, Google devolvió páginas válidas pero sin itinerarios para CLO→NRT en sep, oct y nov de 2027, y resultados normales para marzo de 2027. Los precios de nov–dic 2027 todavía no existen. La matriz debe avisar "fuera de la ventana de venta" y las alertas (Fase 6) deben empezar a revisar cuando se abra.
- [ ] ⏸ En pausa (con SerpApi no hace falta). `fuentes/google_navegador.py`: `FetchIntegration` con Playwright, en modo visible y con perfil persistente en `data/navegador/`. Va detrás de `FuenteProtegida` y se detiene si ve un CAPTCHA o una URL `/sorry/`. Un solo navegador, que se cierra al terminar.
- [x] `fuentes/travelpayouts.py` (`FuentePrecios.minimo`). Cambio: ordena **hubs** (no fechas) en `mejor` y arma el grafo de `viajes grafo`; las fechas las ordena el calendario de SerpApi (Fase 2b).

**Terminado cuando** (además): la misma consulta da resultados equivalentes por `primp` y por navegador, con un fixture HTML compartido.
**Cómo probarlo:** tests del comparador con vuelos duplicados de dos fuentes, y tests de SerpApi y Travelpayouts con fixtures JSON.

### Fase 2b (hecha): calendario de precios con SerpApi `google_flights_calendar`
En vez de Playwright sobre Google (bloqueado; no se evade).
- [x] Fixture real: `tests/fixtures/serpapi/calendario_bog_nrt_20d_2027_10.json` (BOG⇄NRT de 20 días, 35 fechas de salida en 1 búsqueda).
- [x] `ConsultaCalendario` y puerto `FuenteCalendario`; `SerpApi.calendario` → `{fecha_ida: precio}`. Va detrás de `FuenteProtegida.calendario`: misma caché, pausa, presupuesto y cortacircuito que `buscar`.
- [x] `motor/matriz.py`: con calendario, la rejilla gruesa son las fechas más baratas, alternando ruta y duración. Cuesta 1 consulta por ruta × duración y solo se usa si no caben todas las fechas y cuesta ≤ 1/3 del presupuesto.
- [x] `--sin-calendario` en `matriz` y `mejor`.

**Salvedad (29-dic-2026):** el calendario **ignora `exclude_conns`**: da el mínimo por cualquier ruta. Para un perfil sin visa de EE. UU., BOG→NRT con calendario dio 7,07 M frente a 6,43 M sin él (10 % peor, no cumple el ±5 %): ordenó las fechas por rutas vía EE. UU. Por eso solo se usa cuando la búsqueda no filtra escalas (`--incluir-con-visa`, o un perfil para el que ningún hub está excluido).
**Verificado (30-dic-2026):** sin filtro de escalas (`--incluir-con-visa`), BOG⇄NRT de 20 días: las 6 fechas que confirmó la matriz quedaron entre +0,0 % y +0,2 % del precio del calendario (cumple el ±5 %), con 8 consultas.

### Fase 3 (hecha): estrategias para abaratar
- [x] `motor/estrategias.py`: ida y vuelta vs. dos sencillos, open-jaw de un tiquete (`ConsultaVuelo.regreso_desde`, multi-ciudad en SerpApi) y en dos sencillos, y stopover (reusa `motor/escalas.py`). Resultado: `OpcionViaje` (estrategia, tiquetes, precio, advertencias).
- [x] **Stopover de hasta 3 días** (preferencia del usuario; hecho con 1–4 días en `viajes escalas` y `viajes mejor`): dos o tres tramos sencillos con estancia de 1–3 días en el hub. Un stopover o tiquetes separados = **entrar al país**, así que se evalúa con `entrada` de `reglas.toml`, no con `transito`. Por ejemplo, Turquía pide e-Visa, México prerregistro, Schengen nada (¿ETIAS en 2027?) y EE. UU. o Canadá están descartados.
- [x] Autotransbordo: tiquetes separados por un hub (CLO→MEX, MEX→NRT). La conexión mínima es configurable (por defecto 4 h, 6 h si hay que recoger la maleta). **Cada opción lleva advertencias fijas**: si pierdes la conexión la otra aerolínea no responde; debes recoger y volver a facturar la maleta; pueden pedirte visa del país del hub (enlaza con la Fase 4).
- [x] Se marcan las opciones `autotransbordo=True` que vienen de Google. Cambio: la búsqueda no lo dice (SerpApi solo en `booking_options`, 1 búsqueda más por opción); se marca cuando el itinerario **cambia de aeropuerto** en una escala (visto real: ICN→GMP en Aeroméxico + JAL a HND), con advertencia fija en matriz, escalas, mejor y estrategias.
- [x] `viajes estrategias BOG TYO --ida 2027-10-26 --regreso 2027-11-15 [--regreso-desde OSA] [--hubs MAD,IST] [--json]`. Probado real el 30-dic-2026 (5 búsquedas): ida y vuelta 6,89 M vía HND; open-jaw por Osaka +1,58 M; dos sencillos +1,88 M.
- [x] Extra: `viajes mejor` agrupa en 4 listas de visa y muestra una rejilla de fechas flexibles; `viajes grafo` arma caminos con 1–2 hubs (gratis, Travelpayouts).
- [x] Extra: programas de stopover de aerolíneas (`datos/programas_stopover.toml`, aviso ★ en `mejor`) y `viajes programa` (un solo tiquete multi-ciudad por el hub, p. ej. Turkish por IST).

**Terminado cuando:** la tabla compara las estrategias contra la ida y vuelta, con el ahorro y las advertencias visibles. Ninguna opción de autotransbordo sale sin advertencias.
**Cómo probarlo:** tests unitarios con fuentes falsas de precios fijos, incluido un test que falla si falta una advertencia.

### Fase 4: visas y requisitos para cualquier destino y cada escala
Para **cualquier destino** y **cada país de escala o stopover**: qué pide, qué formas hay de cumplirlo y cuál conviene (visa normal, visa de tránsito, eVisa o autorización en línea que sale el mismo día o en una semana, visa a la llegada), con tiempo, costo y si alcanza antes de la salida. El agente **prepara**; tú revisas y envías.

Hecho antes (Fase 1b): `visas/reglas.toml` (40 países para pasaporte CO, con `transito`, `entrada`, `tramite`, `tiempo`, `costo`, `exime_con`, `fuente`, `verificado_en`), `visas/evaluador.py` (`categoria`, `listas`, `viajes visas`) y el filtro de escalas en las búsquedas.

- [x] **Entrada a todos los países:** base automática de Passport Index vía `imorte/passport-index-data` (actualizado el 23-dic-2026; `ilyankou/passport-index-dataset` quedó archivado) para la nacionalidad del perfil: sin visa (días), ETA, eVisa, visa a la llegada, visa. `reglas.toml` curado manda sobre la base. `viajes visas --actualizar` la baja gratis a `data/passport_index.csv` (no va al repo: la licencia MIT cubre el código, no los datos); la fecha del archivo es su `verificado_en`. Sin tránsito: cuenta como «sin dato».
- [x] **Tránsito en cada hub:** test de cobertura hecho. China: 24 h sin visa sin salir de la zona del puerto (nia.gov.cn; Colombia no está en la de 240 h). Reino Unido: **pide visa de tránsito (DATV) aun sin salir**, salvo visa de EE. UU., Canadá, Australia o Nueva Zelanda (`exime_transito_con`; lista para aerolíneas del 3-ago-2026; la noticia de 2014 ya no aplica). Japón: escala sin pasar migración sin visa. Etiopía y Camboya: tránsito sin salir de la zona internacional sin visa; Arabia Saudita: pide visa aun sin salir (verificado por el usuario el 1-ene-2027), así que sus hubs salen de la búsqueda salvo `--incluir-con-visa`. no hay dataset abierto; se curan a mano los países de `datos/hubs.txt` (y la lista de la UE de visa de tránsito aeroportuario). Un test exige que todo país con hub tenga regla de tránsito para la nacionalidad del perfil.
- [x] **Opciones por país:** `dias` (para la fecha límite; si falta se estima por tipo: llegada 0, autorización 3, eVisa 7, consular sin estimar) y `opciones = [{nombre, cubre, costo, tiempo, dias, validez, fuente, no_exime}]` en EE. UU. (B1/B2 o C-1, que no exime en Costa Rica), Canadá (visitante o tránsito gratis) y Reino Unido (DATV o visitante). `analizar` elige la opción más barata que cubre lo que pide el viaje (a igual costo, la que además resuelve otro país del viaje) y con ella calcula costo y plazo; un país que exime una visa que el viaje ya exige queda `cubierta_por` y no suma costo ni plazo. `viajes visa --moneda` suma el total. Costos y tiempos con fuente (1-ene-2027) para EE. UU. (espera de la cita en Bogotá), Canadá, Reino Unido, China, India y Malasia. Taiwán: eVisa solo con visa Schengen o de EE. UU. de más de 180 días (BOCA). Corea: sin K-ETA para colombianos, solo la tarjeta de llegada electrónica (verificado por el usuario en k-eta.go.kr, 1-ene-2027). México: el prerregistro sigue vigente (verificado por el usuario; `acepta_base` silencia el choque con Passport Index y Travel Buddy, que no lo cuentan).
- [x] **Análisis por ruta:** (`visas/tramites.py`). Si el viaje ya obliga a una visa que exime a otro país (EE. UU. → escala en Londres), lo dice. `viajes visa DESTINO [--escalas MEX,IST] [--stopover IST] [--salida 2027-10-26] [--json]`. Para el destino y cada escala: qué pide (mismo tiquete → `transito`; stopover o tiquetes separados → `entrada`), las opciones y la recomendada (la más rápida y barata que cubre todo; una sola visa que cubre varios países gana), "tramítalo antes del X", si no alcanza el tiempo, costo total, enlace oficial y el aviso "información no oficial, verifica en la embajada".
- [x] **Sumar los trámites al precio:** cada opción de `mejor` y `estrategias` lleva `tramites` (qué, costo, antes de cuándo, si no alcanza) y `costo_tramites` en la moneda del tiquete para todos los viajeros (tasas gratis de open.er-api.com, un día en caché; sin tasa no se inventa). «¿Vale la pena?»: ahorro frente a lo más barato sin visa menos el costo de los trámites extra. en `mejor` y `estrategias`, cada opción muestra precio + trámites (costo y días) y se marca si el trámite no alcanza antes de la salida. Comparación "¿vale la pena sacar la visa X?": lo mejor de la lista que exige esa visa + su costo frente a lo mejor sin ella.
- [x] **Documentos del destino:** `viajes documentos DESTINO --ida --regreso [--json]`: checklist curada (`documentos` + `documentos_fuente` en la regla; Japón orientativa porque los sitios de la embajada bloquean lectores automáticos), enlace a la lista oficial, aviso si el pasaporte no cubre 6 meses después del regreso, borrador del formulario con los datos del pasaporte e itinerario día por día. Solo imprime: no envía nada.
- [x] `almacen/cifrado.py` (Fernet; clave en el llavero del sistema con `keyring`, en Windows el Administrador de credenciales) y `viajes pasaporte [--ver] [--borrar]` (pide los datos y guarda `data/pasaporte.enc`). Las visas vigentes siguen en `viajes perfil --visa`.
- [x] Opcional: `fuentes/travelbuddy.py` (RapidAPI, plan BASIC gratis: 120/mes y al pasarse responde 429, no cobra; pide cuenta y `RAPIDAPI_KEY` en `.env`): `POST https://visa-requirement.p.rapidapi.com/v2/visa/check` con `{passport, destination}` confirma un par nacionalidad–país con enlace oficial y excepciones (p. ej. «con visa de EE. UU.»); segunda opinión en `viajes revisar` (hecho: marca cuando no coincide con la regla curada; `acepta_base` también lo silencia). Caché de 1 día como máximo (sus términos no dejan presentar datos viejos como actuales) y aviso «no oficial» en cada resultado. Ojo: `error: true` puede venir con HTTP 200. No trae tránsito ni tiempos de trámite (verificado el 1-ene-2027 en travel-buddy.ai/api/agents.md).
- [x] `viajes visa` avisa cuando una regla tiene más de 90 días sin verificar.
- [x] **Al día en cada viaje:** lo automático se renueva solo (Passport Index cada 7 días, tasas cada día, precios en vivo con caché de 6 h); `viajes revisar` marca, para los países y programas del viaje, reglas de más de 90 días, choques con Passport Index y páginas oficiales que cambiaron (huella del texto; si el sitio bloquea, lo dice y no insiste); la skill `actualizar-viaje` le dice a Claude cómo reinvestigar lo marcado, actualizar `reglas.toml` con fuente y fecha, probar y hacer commit. La revisión programada quedó para la Fase 6 (pospuesta por el usuario el 1-ene-2027).

**Terminado cuando:** `viajes visa` responde para cualquier destino y cualquier lista de escalas con la opción recomendada, el tiempo y el costo; todo hub tiene regla de tránsito; `mejor` y `estrategias` muestran precio + trámites.
**Cómo probarlo:** tests del evaluador con reglas y opciones sintéticas (marcadas), test de cobertura de hubs, fixture del CSV de Passport Index y, si se usa, fixtures JSON de Travel Buddy (normal, error de pareja, 429).

### Fase 5: agente conversacional (Ollama, intercambiable por Claude)
- [x] **Skill de OpenClaw** (la alternativa recomendada de la sección 9, elegida el 1-ene-2027 frente a OpenJarvis y OpenUltron, que no limitan la ejecución a un comando): plantilla `integraciones/openclaw/viajes/SKILL.md` (sin rutas personales: `{{REPO}}`), instalada con `uv run python -m integraciones.openclaw.instalar` en `~/.openclaw/workspace/skills/viajes/`. Llama solo a `.venv\Scripts\viajes.exe … --json`; nunca `pasaporte`, `documentos`, `perfil` ni `desbloquear`; pide confirmación antes de gastar SerpApi. Un test exige que cada comando citado exista y tenga `--json`. Modelo: el que OpenClaw ya tiene (Gemini 3.1 Flash-Lite).
- [ ] Política de ejecución de OpenClaw: hoy `security=full` (corre cualquier comando sin preguntar). La lista de permitidos compara solo el ejecutable, así que se permite `viajes.exe` (no `uv`, que dejaría correr cualquier cosa) y `tools.exec.mode` pasa a `ask` o `allowlist`, con confirmación del usuario.
- [ ] Evaluación desde Telegram: 15 frases → comando esperado; ≥80 % correctas.
- [ ] El bucle propio de abajo (Ollama/Claude) queda solo si Streamlit o AWS lo necesitan.
- [ ] Instalar Ollama y probar 2–3 modelos con tools de ≤4B (qwen3:4b u otros pequeños que la página de Ollama marque con "tools" en ese momento). El modelo se define en `config`.
- [ ] `agente/herramientas.py`: esquemas JSON explícitos, no la conversión automática desde docstrings, para controlar descripciones cortas. Validación con pydantic de los argumentos que propone el LLM y reintento con el error si son inválidos.
- [ ] `agente/bucle.py`: un bucle de tool calling independiente del proveedor, con un máximo de 5 llamadas por turno. Las fechas relativas ("en marzo") se resuelven en Python, con la fecha de hoy en el prompt de sistema.
- [ ] `llm/ollama.py` y `llm/claude.py` implementan `ProveedorLLM`. El cambio es una línea en `.env`.
- [ ] `viajes chat`.
- [ ] Evaluación: 15 frases de prueba → herramienta y argumentos esperados (`tests/eval_agente.py`, se corre a mano).

**Terminado cuando:** ≥80 % de las frases de evaluación eligen la herramienta correcta con el modelo local, y el mismo bucle funciona con Claude cambiando solo la configuración.
**Cómo probarlo:** tests del bucle con un `ProveedorLLM` falso que devuelve tool calls guionizadas, más la evaluación manual.

### Fase 6: alertas de precio
- [ ] `viajes alertas agregar|listar|desactivar|revisar`. `revisar` vuelve a ejecutar cada ruta con su presupuesto de consultas y avisa si `precio < umbral` o si baja más de X % frente al mínimo histórico.
- [ ] Aviso: notificación de Windows (toast, p. ej. `win11toast`) y registro en un archivo.
- [ ] `viajes alertas programar` imprime y ejecuta (con tu confirmación) el `schtasks /Create` para correrlo 1–2 veces al día, en horario aleatorio.
- [ ] **Revisión programada de reglas** (pospuesta por el usuario el 1-ene-2027; recordársela al empezar esta fase): `viajes vigilar DESTINO --escalas ... --stopover ... --salida ...` guarda los viajes a vigilar (`listar`/`quitar`); la misma tarea programada corre `viajes revisar` para cada uno, una vez por semana, sin gastar SerpApi (solo unas páginas oficiales, con pausa), y avisa con el mismo toast solo si algo cambió: página oficial, regla de más de 90 días o choque con Passport Index. No corrige nada sola: el aviso lleva a pedirle a Claude «actualiza las reglas de este viaje» (skill `actualizar-viaje`).

**Terminado cuando:** una tarea programada corre sola, guarda el historial y avisa una sola vez por cada precio nuevo.
**Cómo probarlo:** tests con `Reloj` y fuente falsos; luego `schtasks /Run` manual.

### Fase 7: itinerario exportable
- [ ] `exportar/markdown.py` (vuelos, horas locales, escalas, requisitos de visa, checklist y enlaces) y `exportar/ics.py` (un VEVENT por tramo con TZID del aeropuerto).
- [ ] PDF: imprimir a PDF el Markdown convertido a HTML desde el navegador. `fpdf2` solo si hace falta.

**Terminado cuando:** el `.ics` importa bien en Google Calendar y Outlook, con las horas correctas en cada zona horaria.
**Cómo probarlo:** test golden del `.ics` y del `.md` generados con un fixture.

### Fase 8: Streamlit
- [ ] Una página que llama a los mismos `servicios/`: formulario de la matriz, tabla, historial con gráfico y chat.

**Terminado cuando:** todo lo de la CLI se hace desde la página, sin lógica duplicada.

### Fase 9+ (futuro)
Aerolíneas directas con Playwright leyendo las respuestas JSON (`page.on("response")`), con el mismo `FuenteProtegida` y la misma regla de parar ante un CAPTCHA. Van **de una en una**, cada una con un paso previo de diagnóstico de viabilidad: si aparece una barrera antibots o un CAPTCHA, esa aerolínea se descarta sin insistir. Hoteles (Booking o SerpApi `google_hotels`). Checklist de documentos de visa con datos prellenados (genera un borrador; **tú lo envías**). Seguimiento de vuelos.

## 6. Riesgos y mitigación
| Riesgo | Mitigación |
|---|---|
| Google cambia el HTML y `fast-flights` se rompe | Fijar la versión en `uv.lock`. Test de contrato con un HTML real guardado. Comando `viajes diagnostico` que hace una consulta real y valida campos. Respaldo SerpApi. Actualizar la librería solo cuando falle. |
| Bloqueo o CAPTCHA | Volumen bajo, pausa aleatoria, `max_consultas` y caché de 6 h. Cortacircuito persistente (`bloqueada_hasta`, 24 h). Se para sin reintentar. Sin proxies ni stealth adicional. |
| Huella TLS de `primp` | Aceptado por el usuario. Respaldo: `google_navegador` (Playwright) y SerpApi. |
| Cambia el formato interno del calendario de Google | Fixture, `viajes diagnostico` y vuelta automática a la rejilla de la Fase 1. |
| Precios en caché de Travelpayouts desactualizados | Solo ordenan candidatos; nunca se muestran como precio final. |
| Playwright pesado con ~10 GB de RAM | Un solo navegador a la vez, que se cierra al terminar, sin pestañas en paralelo. |
| Términos de Google y de las aerolíneas | Riesgo aceptado: uso personal, bajo volumen y parada ante bloqueos. |
| Cuotas gratuitas (SerpApi 250/mes y 50/h, Travel Buddy 120/mes) | Contadores en `estado_fuentes`, caché larga para visas y aviso al llegar al 80 %. |
| Modelo local débil o lento (CPU de 4 núcleos, ~10 GB de RAM) | El LLM solo enruta. Esquemas cortos, validación pydantic, pocas herramientas por turno y la CLI siempre disponible. Cambiar a Claude cuando haya presupuesto. |
| Datos de visa incorrectos o desactualizados | Aviso permanente, enlace oficial, `verificado_en` en la tabla de tránsito y caché con TTL. |
| Precio de Google ≠ precio final (maletas, tarifa básica) | `checked_bags` en la consulta, marcar "estimado" y siempre abrir el enlace antes de comprar. |
| Fuga del pasaporte | Fernet con la clave en el Administrador de credenciales de Windows, `data/` en `.gitignore` y el pasaporte nunca pasa al LLM ni a los logs. |

## 7. Estrategia de pruebas
- **Unitarias (núcleo):** matriz (generación y muestreo de pares), comparador, estrategias, evaluador de visas. Usan `FuenteFalsa` y `Reloj` fijo. Sin red ni SQLite real (o SQLite `:memory:`).
- **Contrato (adaptadores):** HTML y JSON reales guardados en `tests/fixtures/` (los HTML de Google Flights pasan por el `parse()` de fast-flights; SerpApi y Travel Buddy son JSON). Se verifica el mapeo a `Vuelo` o `RequisitoVisa` y la detección de bloqueo y errores.
- **Red bloqueada en tests:** un `conftest.py` que falla si algo intenta abrir un socket.
- **Golden:** salidas `.md` y `.ics`.
- **Manual y marcado `@pytest.mark.red`:** `viajes diagnostico` y la evaluación del agente. No corren por defecto.
- Comando: `uv run pytest`. Para uno solo: `uv run pytest tests/unit/test_matriz.py::test_muestreo -q`.

## 8. Migración a AWS (qué cambia y qué no)
**No cambia:** `dominio/`, `motor/`, `servicios/`, `agente/bucle.py`, ni los adaptadores de fuentes (solo su ubicación).
| Local | AWS |
|---|---|
| CLI / Streamlit | API Gateway + Lambda (handler fino que llama a `servicios/`). La interfaz queda en Streamlit local o en S3 + CloudFront. |
| SQLite (`almacen/sqlite_repo.py`) | `almacen/dynamo_repo.py` con los mismos puertos. Tabla única con PK/SK (`RUTA#CLO-NRT` / `PRECIO#2027-03-05#ts`), TTL nativo para la caché y las visas. |
| Matriz en un bucle con pausas | Step Functions con un estado Map (concurrencia 1–2) y `Wait` para las pausas. Cada consulta es una Lambda, evitando el límite de 15 min. |
| Programador de tareas de Windows | EventBridge Scheduler → Step Functions o Lambda de alertas. |
| Toast de Windows | SNS (correo o SMS) o Telegram. |
| `.env` + keyring | Secrets Manager / SSM Parameter Store para claves API y KMS para cifrar el pasaporte. |
| Ollama local | Bedrock (Claude) o la API de Claude, con el mismo `ProveedorLLM`. |
| Playwright | Imagen de contenedor para Lambda o Fargate (Chromium no cabe en un zip). |
| Riesgo nuevo | Las IP de AWS se bloquean más que las residenciales: SerpApi y Travelpayouts pasan a ser las fuentes principales en la nube. |
Infraestructura con CDK (Python), en `infra/`, sin tocar `src/viajes`.

## 9. OpenClaw (ya instalado: v2026.7.1, con Telegram configurado)
OpenClaw puede ser la **interfaz conversacional y el programador**, sin que el motor dependa de él:
- **Fase 1:** cada subcomando de la CLI acepta `--json`, con salida estable. Es el contrato con OpenClaw (y después con Lambda).
- **Fase 5 (alternativa recomendada):** en lugar de programar primero `agente/bucle.py`, crear la skill `~/.openclaw/workspace/skills/viajes/SKILL.md`. Describe los subcomandos `uv run viajes … --json`, con aprobación de exec limitada **solo** al binario `viajes`. Así el chat por Telegram sale casi gratis. El bucle propio (`agente/bucle.py` + `ProveedorLLM`) se hace después, solo si Streamlit o AWS lo necesitan.
  - Coste: depende del modelo que OpenClaw tenga configurado. Para que siga siendo gratis, debe apuntar a Ollama local, con las mismas limitaciones de hardware.
- **Fase 6:** `openclaw automations create "0 7,19 * * *" --name "Alertas vuelos" --command "uv run viajes alertas revisar --json" --command-cwd <repo> --announce --channel telegram`. Corre un comando, **sin LLM**, y avisa por Telegram. Reemplaza el Programador de tareas y los toasts. `schtasks` queda como respaldo si el gateway de OpenClaw no está corriendo.
- Reglas que siguen igual: la skill nunca recibe el pasaporte, y ninguna orden de OpenClaw puede pagar ni enviar formularios (el motor no tiene esas funciones).

## 10. Skills para desarrollar el proyecto
**Ya instaladas, se usan tal cual:** `superpowers:test-driven-development` y `superpowers:executing-plans` (implementar por fases), `agent-skills:incremental-implementation`, `backend-design:data-modeling-discipline` y `backend-design:migration-safety` (SQLite y después DynamoDB), `backend-design:security-discipline` (cifrado del pasaporte), `context7-mcp` (documentación de fast-flights, Ollama y OpenClaw), `dataviz` (gráfico del historial en Streamlit) y `ponytail`.
**Instalar solo al llegar a la fase** (fuentes oficiales, verificadas en skills.sh):
- Fase 8: `npx skills add streamlit/agent-skills@developing-with-streamlit -g -y` (Streamlit oficial, 3,9K instalaciones).
- Migración a AWS: `npx skills add aws/agent-toolkit-for-aws@aws-cdk -g -y` (AWS oficial, 12,5K).
**Descartadas:** `playwright-scraping-stealth` (viola la regla de no evadir la detección de bots). Los paquetes de dominios `*.surge.sh`, con conteos de instalación inflados y autor no verificable. La skill de Typer (38 instalaciones; Context7 basta). Para Ollama no hay una skill confiable; se usa Context7.
