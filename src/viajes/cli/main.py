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
from viajes.dominio.modelos import Perfil, SolicitudMatriz, Vuelo
from viajes.fuentes.google_flights import GoogleFlights
from viajes.servicios.busqueda import buscar_matriz, estimar_segundos, total_consultas
from viajes.visas.evaluador import Evaluador

app = typer.Typer(
    help="Agente de viajes personal. Nunca compra ni reserva: solo busca.", no_args_is_help=True
)
EXIT_BLOQUEO = 3


@app.callback()
def _raiz() -> None:
    """Mantiene `viajes <subcomando>` aunque por ahora solo exista `matriz`."""
    # la consola de Windows usa cp1252 por defecto y rompe con →, ≈ o tildes en JSON
    for flujo in (sys.stdout, sys.stderr):
        if hasattr(flujo, "reconfigure"):
            flujo.reconfigure(encoding="utf-8")


def _duraciones(valor: str) -> list[int]:
    """'15,20,30' o '10-14' o combinados: '13-15,30'."""
    try:
        dias = []
        for parte in valor.split(","):
            a, _, b = parte.strip().partition("-")
            dias += range(int(a), int(b or a) + 1)
        return dias
    except ValueError:
        raise typer.BadParameter("usa días sueltos o rangos: 15,20,30 o 10-14") from None


def _ruta_db() -> Path:
    return Path(os.environ.get("VIAJES_DB", "data/viajes.db"))


def _ruta_perfil() -> Path:
    return _ruta_db().parent / "perfil.json"


def _cargar_perfil() -> Perfil:
    ruta = _ruta_perfil()
    if not ruta.exists():
        typer.echo(
            "Falta tu perfil de viajero (pasaporte y visas). Configúralo con:\n"
            "  viajes perfil --nacionalidad CO [--visa US --visa CA ...]",
            err=True,
        )
        raise typer.Exit(2)
    return Perfil.model_validate_json(ruta.read_text(encoding="utf-8"))


@app.command()
def desbloquear(fuente: Annotated[str, typer.Argument(help="Fuente, ej. google_flights")]) -> None:
    """Levanta a mano el cortacircuito de una fuente (úsalo solo si el bloqueo fue un falso positivo)."""
    hubo = RepoSQLite(_ruta_db()).desbloquear(fuente)
    typer.echo(f"{fuente}: {'desbloqueada' if hubo else 'no estaba bloqueada'}.")


@app.command()
def perfil(
    nacionalidad: Annotated[str, typer.Option(help="País de tu pasaporte (ISO alfa-2), ej. CO")],
    visa: Annotated[
        list[str] | None, typer.Option(help="Visa o residencia vigente (repetible), ej. US")
    ] = None,
) -> None:
    """Guarda nacionalidad y visas vigentes. No guarda el número de pasaporte."""
    p = Perfil(nacionalidad=nacionalidad.upper(), visas=sorted({v.upper() for v in visa or []}))
    ruta = _ruta_perfil()
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(p.model_dump_json(), encoding="utf-8")
    typer.echo(f"Perfil guardado: pasaporte {p.nacionalidad}, visas: {', '.join(p.visas) or 'ninguna'}")


def _codigos(valor: str) -> list[str]:
    return [c.strip().upper() for c in valor.split(",") if c.strip()]


def _cop(v: Vuelo) -> str:
    return f"{int(v.precio):,}".replace(",", ".") + f" {v.moneda}"


def _duracion(minutos: int) -> str:
    return f"{minutos // 60}h{minutos % 60:02d}"


def _a_dict(v: Vuelo) -> dict:
    return {
        "origen": v.origen,
        "destino": v.destino,
        "ida": v.fecha_ida.isoformat(),
        "regreso": v.fecha_regreso.isoformat() if v.fecha_regreso else None,
        "precio": int(v.precio),
        "moneda": v.moneda,
        "aerolineas": v.aerolineas,
        "escalas": v.escalas,
        "via": [t.destino for t in v.ida[:-1]],
        "duracion_min": v.duracion_min,
        "url": v.url_reserva,
        "fuente": v.fuente,
        "migracion": v.migracion,
        "notas_migracion": v.notas_migracion,
    }


@app.command()
def matriz(
    origenes: Annotated[str, typer.Argument(help="IATA de salida, separados por coma: CLO,BOG")],
    destinos: Annotated[str, typer.Argument(help="IATA de llegada, separados por coma: NRT,HND")],
    desde: Annotated[datetime, typer.Option(formats=["%Y-%m-%d"], help="Primera fecha de ida")],
    hasta: Annotated[datetime, typer.Option(formats=["%Y-%m-%d"], help="Última fecha de regreso")],
    dias: Annotated[str, typer.Option(help="Días de viaje: 15,20,30 o un rango 10-14")],
    adultos: int = 1,
    bodega: Annotated[int, typer.Option(help="Maletas de bodega (suma la tarifa estimada)")] = 0,
    max_consultas: Annotated[int, typer.Option(help="Límite de peticiones a la fuente")] = 40,
    top: int = 5,
    pausa: Annotated[float, typer.Option(help="Pausa media entre peticiones, en segundos")] = 3.0,
    sin_cache: Annotated[bool, typer.Option("--sin-cache", help="Ignora la caché al leer")] = False,
    incluir_con_visa: Annotated[
        bool, typer.Option("--incluir-con-visa", help="Muestra también rutas con escalas que te exigen visa")
    ] = False,
    como_json: Annotated[bool, typer.Option("--json", help="Salida JSON estable")] = False,
) -> None:
    """Prueba combinaciones de fechas ida/regreso y muestra las más baratas."""
    duraciones = _duraciones(dias)
    perfil_viajero = _cargar_perfil()
    evaluador = Evaluador(perfil_viajero)
    try:
        s = SolicitudMatriz(
            origenes=_codigos(origenes),
            destinos=_codigos(destinos),
            fecha_desde=desde.date(),
            fecha_hasta=hasta.date(),
            duraciones=duraciones,
            max_consultas=max_consultas,
            top=top,
            adultos=adultos,
            maletas_bodega=bodega,
        )
    except ValueError as e:
        raise typer.BadParameter(str(e)) from None

    rango_pausa = (pausa * 2 / 3, pausa * 4 / 3)
    ruta_db = _ruta_db()
    repo = RepoSQLite(ruta_db)
    fuente = GoogleFlights(carpeta_depuracion=ruta_db.parent / "depuracion")
    consola = Console(stderr=True)

    if como_json:
        b = buscar_matriz(
            s,
            fuente,
            repo,
            usar_cache=not sin_cache,
            pausa=rango_pausa,
            evaluador=evaluador,
            incluir_con_visa=incluir_con_visa,
        )
    else:
        n = total_consultas(s)
        consola.print(
            f"Hasta {n} consultas; peor caso ≈ {estimar_segundos(s, rango_pausa) // 60 + 1} min "
            "(lo que ya esté en caché no cuenta)."
        )
        with Progress(console=consola, transient=True) as prog:
            tarea = prog.add_task("Buscando", total=n)
            b = buscar_matriz(
                s,
                fuente,
                repo,
                usar_cache=not sin_cache,
                pausa=rango_pausa,
                evaluador=evaluador,
                incluir_con_visa=incluir_con_visa,
                al_avanzar=lambda: prog.advance(tarea),
            )

    r = b.resultado
    destinos = {d: evaluador.destino(d) for d in s.destinos}
    if como_json:
        typer.echo(
            json.dumps(
                {
                    "opciones": [_a_dict(v) for v in r.top],
                    "consultas_red": b.consultas_red,
                    "desde_cache": b.desde_cache,
                    "descartados_por_visa": b.descartados_por_visa,
                    "perfil": perfil_viajero.model_dump(),
                    "destinos": {d: {"estado": m.estado, "notas": m.notas} for d, m in destinos.items()},
                    "detenido_por": r.detenido_por,
                    "motivo": r.motivo,
                    "tiempo_estimado_seg": estimar_segundos(s, rango_pausa),
                },
                ensure_ascii=False,
            )
        )
    else:
        _imprimir_tabla(r.top, b, destinos)
        if r.detenido_por:
            Console().print(
                f"[bold red]Búsqueda detenida:[/] {r.motivo}. "
                "Resultados parciales arriba. No se reintentará durante 24 h."
            )
    if r.detenido_por == "bloqueo":
        raise typer.Exit(EXIT_BLOQUEO)


def _imprimir_tabla(top: list[Vuelo], b, destinos) -> None:
    consola = Console()
    for iata, m in destinos.items():
        if m.estado != "libre":
            consola.print(
                f"[bold yellow]Destino {iata}: {m.estado.replace('_', ' ')}[/]. " + " ".join(m.notas)
            )
    if not top:
        consola.print("Sin resultados.")
    else:
        rutas = {(v.origen, v.destino) for v in top}
        una_ruta = len(rutas) == 1
        titulo = f"Top {len(top)} más baratos (precio total ida y vuelta, estimado)"
        if una_ruta:
            titulo = f"{'→'.join(next(iter(rutas)))}: " + titulo
        t = Table(title=titulo)
        for col in ("#", *([] if una_ruta else ["Ruta"]), "Ida", "Regreso", "Precio"):
            t.add_column(col, no_wrap=True)
        for col in ("Aerolíneas", "Escalas", "Duración ida", "Visa escalas"):
            t.add_column(col)
        for i, v in enumerate(top, 1):
            via = ", ".join(x.destino for x in v.ida[:-1])
            t.add_row(
                str(i),
                *([] if una_ruta else [f"{v.origen}→{v.destino}"]),
                v.fecha_ida.strftime("%d-%b"),
                v.fecha_regreso.strftime("%d-%b") if v.fecha_regreso else "-",
                _cop(v),
                ", ".join(v.aerolineas),
                f"{v.escalas}" + (f" ({via})" if via else ""),
                _duracion(v.duracion_min),
                (v.migracion or "-").replace("_", " "),
            )
        consola.print(t)
        for i, v in enumerate(top, 1):
            consola.print(f"{i}. {v.url_reserva}", soft_wrap=True)
            for n in v.notas_migracion:
                consola.print(f"   [yellow]⚠ {n}[/]", soft_wrap=True)
    consola.print(
        f"[dim]{b.consultas_red} consultas de red, {b.desde_cache} desde caché, "
        f"{b.descartados_por_visa} opciones descartadas por escalas que exigen visa "
        "(--incluir-con-visa para verlas). Escalas del regreso: revísalas en el enlace.[/]"
    )
