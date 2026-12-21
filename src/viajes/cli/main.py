import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.progress import Progress
from rich.table import Table

from viajes.almacen.sqlite_repo import RepoSQLite
from viajes.dominio.modelos import SolicitudMatriz, Vuelo
from viajes.fuentes.google_flights import GoogleFlights
from viajes.servicios.busqueda import buscar_matriz, estimar_segundos, total_consultas

app = typer.Typer(help="Agente de viajes personal. Nunca compra ni reserva: solo busca.",
                  no_args_is_help=True)
EXIT_BLOQUEO = 3


@app.callback()
def _raiz() -> None:
    """Mantiene `viajes <subcomando>` aunque por ahora solo exista `matriz`."""
    # la consola de Windows usa cp1252 por defecto y rompe con →, ≈ o tildes en JSON
    for flujo in (sys.stdout, sys.stderr):
        if hasattr(flujo, "reconfigure"):
            flujo.reconfigure(encoding="utf-8")


def _rango_dias(valor: str) -> tuple[int, int]:
    try:
        a, _, b = valor.partition("-")
        return int(a), int(b or a)
    except ValueError:
        raise typer.BadParameter("usa el formato MIN-MAX, por ejemplo 10-14") from None


def _codigos(valor: str) -> list[str]:
    return [c.strip().upper() for c in valor.split(",") if c.strip()]


def _cop(v: Vuelo) -> str:
    return f"{int(v.precio):,}".replace(",", ".") + f" {v.moneda}"


def _duracion(minutos: int) -> str:
    return f"{minutos // 60}h{minutos % 60:02d}"


def _a_dict(v: Vuelo) -> dict:
    return {
        "origen": v.origen, "destino": v.destino,
        "ida": v.fecha_ida.isoformat(),
        "regreso": v.fecha_regreso.isoformat() if v.fecha_regreso else None,
        "precio": int(v.precio), "moneda": v.moneda,
        "aerolineas": v.aerolineas, "escalas": v.escalas,
        "via": [t.destino for t in v.ida[:-1]],
        "duracion_min": v.duracion_min, "url": v.url_reserva, "fuente": v.fuente,
    }


@app.command()
def matriz(
    origenes: Annotated[str, typer.Argument(help="IATA de salida, separados por coma: CLO,BOG")],
    destinos: Annotated[str, typer.Argument(help="IATA de llegada, separados por coma: NRT,HND")],
    desde: Annotated[datetime, typer.Option(formats=["%Y-%m-%d"], help="Primera fecha de ida")],
    hasta: Annotated[datetime, typer.Option(formats=["%Y-%m-%d"], help="Última fecha de regreso")],
    dias: Annotated[str, typer.Option(help="Duración del viaje MIN-MAX, ej. 10-14")],
    adultos: int = 1,
    bodega: Annotated[int, typer.Option(help="Maletas de bodega (suma la tarifa estimada)")] = 0,
    max_consultas: Annotated[int, typer.Option(help="Límite de peticiones a la fuente")] = 40,
    top: int = 5,
    pausa: Annotated[float, typer.Option(help="Pausa media entre peticiones, en segundos")] = 3.0,
    sin_cache: Annotated[bool, typer.Option("--sin-cache", help="Ignora la caché al leer")] = False,
    como_json: Annotated[bool, typer.Option("--json", help="Salida JSON estable")] = False,
) -> None:
    """Prueba combinaciones de fechas ida/regreso y muestra las más baratas."""
    dias_min, dias_max = _rango_dias(dias)
    try:
        s = SolicitudMatriz(origenes=_codigos(origenes), destinos=_codigos(destinos),
                            fecha_desde=desde.date(), fecha_hasta=hasta.date(),
                            dias_min=dias_min, dias_max=dias_max, max_consultas=max_consultas,
                            top=top, adultos=adultos, maletas_bodega=bodega)
    except ValueError as e:
        raise typer.BadParameter(str(e)) from None

    rango_pausa = (pausa * 2 / 3, pausa * 4 / 3)
    ruta_db = Path(os.environ.get("VIAJES_DB", "data/viajes.db"))
    repo = RepoSQLite(ruta_db)
    fuente = GoogleFlights(carpeta_depuracion=ruta_db.parent / "depuracion")
    consola = Console(stderr=True)

    if como_json:
        b = buscar_matriz(s, fuente, repo, usar_cache=not sin_cache, pausa=rango_pausa)
    else:
        n = total_consultas(s)
        consola.print(f"Hasta {n} consultas; peor caso ≈ {estimar_segundos(s, rango_pausa) // 60 + 1} min "
                      "(lo que ya esté en caché no cuenta).")
        with Progress(console=consola, transient=True) as prog:
            tarea = prog.add_task("Buscando", total=n)
            b = buscar_matriz(s, fuente, repo, usar_cache=not sin_cache, pausa=rango_pausa,
                              al_avanzar=lambda: prog.advance(tarea))

    r = b.resultado
    if como_json:
        typer.echo(json.dumps({
            "opciones": [_a_dict(v) for v in r.top],
            "consultas_red": b.consultas_red, "desde_cache": b.desde_cache,
            "detenido_por": r.detenido_por, "motivo": r.motivo,
            "tiempo_estimado_seg": estimar_segundos(s, rango_pausa),
        }, ensure_ascii=False))
    else:
        _imprimir_tabla(r.top, b)
        if r.detenido_por:
            Console().print(f"[bold red]Búsqueda detenida:[/] {r.motivo}. "
                            "Resultados parciales arriba. No se reintentará durante 24 h.")
    if r.detenido_por == "bloqueo":
        raise typer.Exit(EXIT_BLOQUEO)


def _imprimir_tabla(top: list[Vuelo], b) -> None:
    consola = Console()
    if not top:
        consola.print("Sin resultados.")
    else:
        t = Table(title=f"Top {len(top)} más baratos (precio total ida y vuelta, estimado)")
        for col in ("#", "Ruta", "Ida", "Regreso", "Precio"):
            t.add_column(col, no_wrap=True)
        for col in ("Aerolíneas", "Escalas", "Duración"):
            t.add_column(col)
        for i, v in enumerate(top, 1):
            via = ", ".join(x.destino for x in v.ida[:-1])
            t.add_row(str(i), f"{v.origen}→{v.destino}", v.fecha_ida.strftime("%d-%b"),
                      v.fecha_regreso.strftime("%d-%b") if v.fecha_regreso else "-", _cop(v),
                      ", ".join(v.aerolineas), f"{v.escalas}" + (f" ({via})" if via else ""),
                      _duracion(v.duracion_min))
        consola.print(t)
        for i, v in enumerate(top, 1):
            consola.print(f"{i}. {v.url_reserva}", soft_wrap=True)
    consola.print(f"[dim]{b.consultas_red} consultas de red, {b.desde_cache} desde caché.[/]")
