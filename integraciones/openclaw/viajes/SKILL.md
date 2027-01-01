---
name: viajes
description: Agente de viajes personal local: vuelos baratos entre fechas, visas y trámites por pasaporte, y si las reglas están al día. Solo consulta.
metadata: { "openclaw": { "os": ["win32"] } }
---

# Agente de viajes (CLI local `viajes`)

Usa esta skill cuando el usuario pregunte por vuelos, precios, fechas baratas, escalas, stopovers, visas, trámites
o requisitos de entrada o tránsito de un país.

## Cómo ejecutarlo (única forma permitida)

- Programa: `{{REPO}}\.venv\Scripts\viajes.exe`, siempre con `workdir` = `{{REPO}}`.
- Un solo comando por llamada, siempre con `--json`. Nada de `uv`, `python`, tuberías, redirecciones, `;` ni `&&`:
  la política de ejecución solo deja correr `viajes.exe`.
- Fechas en formato `AAAA-MM-DD`. Resuelve «en marzo», «la otra semana», etc. con la fecha de hoy.
- Aeropuertos y ciudades con código IATA (`BOG`, `NRT`; `TYO` = Tokio con NRT y HND); países con ISO de 2 letras (`JP`).
- Si el usuario no dice el origen, pregúntalo (suele ser `BOG`).
- El perfil (nacionalidad y visas del usuario) ya está guardado: los comandos lo usan solos.

## Comandos que NO gastan cuota (úsalos libremente)

| Pregunta del usuario | Comando |
|---|---|
| ¿Qué visa o trámite necesito para ir a X con escala en Y? | `viajes.exe visa TYO --escalas MAD,DOH --stopover IST --salida 2027-10-26 --json` |
| ¿A qué países puedo ir sin visa? | `viajes.exe visas --json` |
| ¿Está al día la información de visas de este viaje? | `viajes.exe revisar TYO --escalas MAD,DOH --stopover IST --json` |
| ¿Cuánto costaba / bajó el precio? (búsquedas ya hechas) | `viajes.exe historial BOG NRT --json` |
| ¿Por dónde conviene hacer escala? (precios orientativos) | `viajes.exe grafo BOG NRT --meses 2027-10,2027-11 --json` |

`grafo` hace muchas consultas gratis con pausas y puede tardar varios minutos: avísale al usuario y espera el resultado.
`revisar` consulta unas páginas oficiales y Travel Buddy (120 consultas al mes): agrega `--sin-red` si solo quieren
saber si las reglas son viejas.

## Comandos que SÍ gastan búsquedas de SerpApi (250 al mes)

Antes de correrlos, di cuántas búsquedas como máximo va a gastar y pide confirmación. Usa `--max-consultas 20`
salvo que el usuario pida otra cosa. Repetir la misma búsqueda dentro de 6 horas sale de la caché y no gasta.

| Pregunta del usuario | Comando |
|---|---|
| Lo más barato entre unas fechas (lo normal) | `viajes.exe mejor BOG NRT --desde 2027-10-15 --hasta 2027-11-20 --dias 15,20 --max-consultas 20 --json` |
| Unas fechas fijas: ida y vuelta, dos sencillos, open-jaw, stopovers | `viajes.exe estrategias BOG TYO --ida 2027-10-26 --regreso 2027-11-15 --max-consultas 20 --json` |
| Parar unos días en un hub con tiquetes separados | `viajes.exe escalas BOG NRT --ida 2027-10-26 --regreso 2027-11-15 --hubs MAD,IST --max-consultas 20 --json` |
| Stopover con el programa de una aerolínea (un tiquete) | `viajes.exe programa BOG NRT --hub IST --aerolinea TK --ida 2027-10-17 --regreso 2027-11-16 --json` |
| Solo la matriz de fechas, sin stopovers | `viajes.exe matriz BOG NRT --desde 2027-10-15 --hasta 2027-11-20 --dias 15,20 --max-consultas 20 --json` |

- Código de salida 3: la fuente se bloqueó. Muestra los resultados parciales y NO lo vuelvas a intentar.
- Solo se vende hasta unos 330 días adelante; la CLI recorta las fechas y lo avisa en su salida.

## Cómo leer y contar el resultado (respuestas cortas: es Telegram)

- `mejor` / `matriz` / `estrategias`: en `opciones` vienen `precio` + `moneda` (total de todos los viajeros),
  `ida`, `regreso`, `aerolineas`, `escalas`, `lista` (sin_visa, escala, en_linea, con_visa, sin_dato), `tramites` y
  `costo_tramites`. Muestra las 3 mejores, con la lista de visa de cada una, y la frase de `vale_la_pena` si la hay.
  Cuenta también las `advertencias` (tiquetes separados, autotransbordo): nunca las omitas.
- `visa`: por país, `estado`, `tramite`, `opcion` (la visa que conviene), `tiempo`, `costo`, `antes_de` (fecha límite
  para empezar) y `cubierta_por` (otra visa del viaje la exime). Resume `recomendaciones` y `costo_total`.
- `revisar`: si `al_dia` es falso, lista los `motivos` y sugiere pedirle a Claude Code «actualiza las reglas de este
  viaje».
- Precios de `grafo` y del prefiltro son orientativos: nunca los presentes como precio final.
- La información de visas NO es oficial: di siempre que la confirme en la fuente oficial y da el enlace (`fuente`).

## Nunca

- Pagar, reservar, llenar ni enviar formularios: el agente no tiene esas funciones. Si lo piden, explica que eso lo
  hace el usuario en el sitio de la aerolínea o del gobierno.
- Correr `pasaporte`, `documentos`, `perfil` ni `desbloquear`: manejan datos personales o la configuración. Si los
  piden, di que los corra el usuario en su PC.
- Insistir si una fuente se bloquea, ni usar otro programa para buscar vuelos.
