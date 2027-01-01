---
name: actualizar-viaje
description: Pone al día las reglas de visa, tránsito, costos y programas de stopover que usa un viaje antes de decidirlo o comprarlo. Úsala cuando el usuario planee un viaje, pida "actualiza las reglas de este viaje", o cuando `viajes revisar` marque algo para revisar.
---

# Actualizar las reglas de un viaje

El código detecta lo viejo; esta skill lo reinvestiga. Nada de lo que sale de aquí es oficial: cada dato lleva su fuente y la fecha en que se verificó.

## 1. Qué usa el viaje

Saca destino, escalas y stopovers de lo que el usuario vaya a comprar (salida de `viajes mejor`, `viajes estrategias` o lo que diga). Corre:

```
uv run viajes revisar DESTINO --escalas A,B --stopover C --json
```

Passport Index ya se renueva solo si tiene más de 7 días; las tasas de cambio, cada día; los precios de vuelos se buscan en vivo (caché de 6 h: si la búsqueda tiene más de un día, repítela antes de comprar).

## 2. Cada cosa marcada «revisar»

Según el motivo:

- **verificada hace más de 90 días**, **la página cambió** o **Passport Index dice otra cosa**: busca la regla vigente.
- **no se pudo leer sola**: el sitio bloquea lectores automáticos. No insistas con la misma URL; busca otra fuente oficial o usa el índice del buscador, y dilo en la nota ("leído del índice del buscador"). Al final, dile al usuario qué páginas debe abrir él.
- **sin regla curada**: crea la regla (copia el formato de las vecinas en `reglas.toml`).

Orden de fuentes: gobierno del país (inmigración, cancillería, embajada) > Cancillería de Colombia > aerolínea > prensa o blogs (marca "fuente secundaria" en la nota o en `costo_fuente`). Si las fuentes no coinciden, di cuál es más reciente y no elijas en silencio.

## 3. Actualiza los archivos

- Visas: `src/viajes/visas/reglas.toml`. Campos: `transito`, `entrada`, `tramite`, `tiempo`/`dias`, `costo` (texto con «monto MONEDA» o «gratis…») y `costo_fuente`, `exime_con`/`exime_transito_con`, `documentos`/`documentos_fuente`, `nota`, `fuente`, `transito_fuente`, y **`verificado_en` = la fecha de hoy**.
- Si Passport Index usa otra categoría para lo mismo (p. ej. «visa on arrival» para una exención gratis al llegar), pon `acepta_base` con su valor.
- Programas de stopover: `src/viajes/datos/programas_stopover.toml` (`fuente`, `verificado_en`).
- Nunca inventes: si no se confirma, deja `sin_dato` y dilo.

## 4. Verifica y guarda

```
uv run pytest
uv run ruff check src tests
uv run viajes revisar DESTINO --escalas A,B --stopover C
```

La segunda corrida de `revisar` toma las páginas actuales como nueva referencia. Haz commit (revisa que no haya valores de `.env` ni correos en el diff); push solo si el usuario lo pide.

## 5. Cuéntale al usuario

Qué cambió y con qué fuente; qué no se pudo confirmar; qué páginas debe abrir él, y el aviso: información no oficial, verifica en la embajada antes de pagar.
