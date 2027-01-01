import json
import os
import sys
from dataclasses import asdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.progress import Progress
from rich.table import Table

from viajes.almacen.cifrado import guardar as guardar_cifrado
from viajes.almacen.cifrado import leer as leer_cifrado
from viajes.almacen.cifrado import obtener_clave
from viajes.almacen.sqlite_repo import RepoSQLite
from viajes.dominio.modelos import ConsultaVuelo, Pasaporte, Perfil, SolicitudEscalas, SolicitudMatriz, Vuelo
from viajes.fuentes.google_flights import GoogleFlights
from viajes.fuentes.paginas import huella as huella_pagina
from viajes.fuentes.serpapi import SerpApi
from viajes.fuentes.tasas import tasas as tasas_de_cambio
from viajes.fuentes.travelbuddy import FUENTE as FUENTE_TRAVELBUDDY
from viajes.fuentes.travelbuddy import entrada as entrada_travelbuddy
from viajes.fuentes.travelbuddy import pedir as pedir_travelbuddy
from viajes.fuentes.travelpayouts import Travelpayouts
from viajes.programas import programas_en
from viajes.servicios.busqueda import (
    buscar_escalas,
    buscar_estrategias,
    buscar_matriz,
    buscar_mejor,
    estimar_segundos,
    total_consultas,
)
from viajes.servicios.grafo import armar_grafo
from viajes.servicios.historial import historial_precios
from viajes.servicios.programa import buscar_programa
from viajes.servicios.vigencia import revisar_paginas
from viajes.visas.base import descargar as descargar_base
from viajes.visas.base import leer as leer_base
from viajes.visas.evaluador import GRAVEDAD, Evaluador, aeropuertos_de, cargar_hubs
from viajes.visas.tramites import (
    COMPLETA,
    TRAMITES,
    analizar,
    aviso_pasaporte,
    costo_numerico,
    en_moneda,
    recomendaciones,
)
from viajes.visas.tramites import documentos as preparar_documentos
from viajes.visas.vigencia import fuentes_de
from viajes.visas.vigencia import revisar as revisar_vigencia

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


# Las aerolíneas venden ~330 días antes: el 2026-12-29 Google ya no daba regresos del 2027-11-25
DIAS_EN_VENTA = 330


def _hoy() -> date:
    return date.today()


def _en_venta(desde: date, hasta: date) -> date:
    """Recorta `hasta` a la última fecha que ya se vende y avisa cuándo buscar el resto."""
    tope = _hoy() + timedelta(days=DIAS_EN_VENTA)
    if desde > tope:
        raise typer.BadParameter(
            f"el {desde} aún no se vende: vuelve a buscar desde el {desde - timedelta(days=DIAS_EN_VENTA)}"
        )
    if hasta > tope:
        typer.echo(
            f"Las fechas después del {tope} aún no se venden: busco hasta ahí. "
            f"El {hasta} se podrá buscar desde el {hasta - timedelta(days=DIAS_EN_VENTA)}.",
            err=True,
        )
    return min(hasta, tope)


def _ruta_base() -> Path:
    return _ruta_db().parent / "passport_index.csv"


DIAS_BASE = 7  # Passport Index cambia poco; una semana basta para estar al día sin bajarlo a cada rato


def _base_al_dia() -> Path:
    """Baja Passport Index si falta o tiene más de DIAS_BASE días; sin red sigue con el que hay."""
    ruta = _ruta_base()
    edad = (_hoy() - date.fromtimestamp(ruta.stat().st_mtime)).days if ruta.exists() else None
    if edad is None or edad > DIAS_BASE:
        try:
            descargar_base(ruta)
            if edad is not None:
                typer.echo(f"Passport Index actualizado (tenía {edad} días).", err=True)
        except (OSError, RuntimeError) as e:  # RuntimeError: respuesta que no es el CSV
            if edad is not None:
                typer.echo(f"No pude actualizar Passport Index ({e}); uso el de hace {edad} días.", err=True)
    return ruta


def _evaluador(perfil: Perfil | None = None) -> Evaluador:
    """Reglas curadas + la entrada a todos los países de Passport Index, renovada si está vieja."""
    perfil = perfil or _cargar_perfil()
    return Evaluador(perfil, base=leer_base(_base_al_dia(), perfil.nacionalidad))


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


def _monto(valor, moneda: str) -> str:
    return f"{int(valor):,}".replace(",", ".") + f" {moneda}"


def _cop(v: Vuelo) -> str:
    return _monto(v.precio, v.moneda)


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
        "autotransbordo": v.autotransbordo,
        "advertencias": v.advertencias,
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
    sin_calendario: Annotated[
        bool, typer.Option("--sin-calendario", help="No ordena fechas con el calendario de SerpApi")
    ] = False,
    como_json: Annotated[bool, typer.Option("--json", help="Salida JSON estable")] = False,
) -> None:
    """Prueba combinaciones de fechas ida/regreso y muestra las más baratas."""
    duraciones = _duraciones(dias)
    perfil_viajero = _cargar_perfil()
    evaluador = _evaluador(perfil_viajero)
    try:
        s = SolicitudMatriz(
            origenes=_codigos(origenes),
            destinos=_codigos(destinos),
            fecha_desde=desde.date(),
            fecha_hasta=_en_venta(desde.date(), hasta.date()),
            duraciones=duraciones,
            max_consultas=max_consultas,
            top=top,
            adultos=adultos,
            maletas_bodega=bodega,
        )
    except ValueError as e:
        raise typer.BadParameter(str(e)) from None

    ruta_db = _ruta_db()
    repo = RepoSQLite(ruta_db)
    fuente, rango_pausa = _fuente_vuelos(ruta_db, pausa, *s.origenes, *s.destinos)
    s = _con_cuota(s, fuente)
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
            usar_calendario=not sin_calendario,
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
                usar_calendario=not sin_calendario,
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
            for n in [*v.notas_migracion, *v.advertencias]:
                consola.print(f"   [yellow]⚠ {n}[/]", soft_wrap=True)
    consola.print(
        f"[dim]{b.consultas_red} consultas de red, {b.desde_cache} desde caché, "
        f"{b.descartados_por_visa} opciones descartadas por escalas que exigen visa "
        "(--incluir-con-visa para verlas). Escalas del regreso: revísalas en el enlace.[/]"
    )


HUBS_STOPOVER = "MAD,CDG,AMS,FRA,IST,MEX,DOH,DXB,ICN,HKG"


@app.command()
def escalas(
    origen: Annotated[str, typer.Argument(help="IATA de salida, ej. BOG")],
    destino: Annotated[str, typer.Argument(help="IATA de llegada, ej. NRT")],
    ida: Annotated[datetime, typer.Option(formats=["%Y-%m-%d"], help="Salida desde tu ciudad")],
    regreso: Annotated[datetime, typer.Option(formats=["%Y-%m-%d"], help="Salida desde el destino")],
    dias: Annotated[str, typer.Option(help="Días de stopover en el hub: 1-4 o 2,3")] = "1-4",
    hubs: Annotated[str, typer.Option(help="Ciudades de stopover (IATA)")] = HUBS_STOPOVER,
    top_hubs: Annotated[int, typer.Option(help="Hubs que se prueban con todos los días")] = 3,
    adultos: int = 1,
    bodega: Annotated[int, typer.Option(help="Maletas de bodega")] = 0,
    max_consultas: Annotated[int, typer.Option(help="Límite de peticiones a la fuente")] = 40,
    pausa: Annotated[float, typer.Option(help="Pausa media entre peticiones, en segundos")] = 3.0,
    sin_cache: Annotated[bool, typer.Option("--sin-cache", help="Ignora la caché al leer")] = False,
    incluir_con_visa: Annotated[
        bool, typer.Option("--incluir-con-visa", help="Prueba también hubs y escalas que exigen visa")
    ] = False,
    como_json: Annotated[bool, typer.Option("--json", help="Salida JSON estable")] = False,
) -> None:
    """Tiquetes separados con días de stopover en un hub (ej. BOG⇄MAD + MAD⇄NRT) frente al directo."""
    evaluador = _evaluador()
    try:
        s = SolicitudEscalas(
            origen=origen.upper(),
            destino=destino.upper(),
            ida=ida.date(),
            regreso=regreso.date(),
            hubs=_codigos(hubs),
            dias=_duraciones(dias),
            top_hubs=top_hubs,
            max_consultas=max_consultas,
            adultos=adultos,
            maletas_bodega=bodega,
        )
    except ValueError as e:
        raise typer.BadParameter(str(e)) from None
    ruta_db = _ruta_db()
    fuente, rango_pausa = _fuente_vuelos(ruta_db, pausa, s.origen, s.destino, *s.hubs)
    s = _con_cuota(s, fuente)
    kwargs = dict(
        usar_cache=not sin_cache,
        pausa=rango_pausa,
        evaluador=evaluador,
        incluir_con_visa=incluir_con_visa,
    )
    if como_json:
        b = buscar_escalas(s, fuente, RepoSQLite(ruta_db), **kwargs)
    else:
        consola = Console(stderr=True)
        consola.print(f"Hasta {s.max_consultas} consultas (lo que ya esté en caché no cuenta).")
        with Progress(console=consola, transient=True) as prog:
            tarea = prog.add_task("Buscando", total=s.max_consultas)
            b = buscar_escalas(
                s, fuente, RepoSQLite(ruta_db), al_avanzar=lambda: prog.advance(tarea), **kwargs
            )
    r = b.resultado
    entradas = {c.hub: evaluador.destino(c.hub) for c in r.combinaciones}
    if como_json:
        typer.echo(
            json.dumps(
                {
                    "combinaciones": [_stopover_a_dict(c, entradas[c.hub]) for c in r.combinaciones],
                    "directo": _a_dict(r.directo) if r.directo else None,
                    "hubs_con_visa": b.hubs_con_visa,
                    "consultas_red": b.consultas_red,
                    "desde_cache": b.desde_cache,
                    "descartados_por_visa": b.descartados_por_visa,
                    "detenido_por": r.detenido_por,
                    "motivo": r.motivo,
                },
                ensure_ascii=False,
            )
        )
    else:
        _imprimir_escalas(s, b, entradas)
    if r.detenido_por == "bloqueo":
        raise typer.Exit(EXIT_BLOQUEO)


def _imprimir_escalas(s: SolicitudEscalas, b, entradas) -> None:
    consola, r = Console(), b.resultado
    base = r.directo.precio if r.directo else None
    if r.directo:
        consola.print(
            f"Directo {s.origen}⇄{s.destino} ({s.ida:%d-%b} → {s.regreso:%d-%b}): "
            f"[bold]{_cop(r.directo)}[/] · {', '.join(r.directo.aerolineas)}"
        )
    if not r.combinaciones:
        consola.print("Sin combinaciones con stopover.")
    else:
        t = Table(title=f"{s.origen}→{s.destino} con stopover (2 tiquetes ida y vuelta, precio estimado)")
        for col in ("#", "Hub", "Precio", "Ahorro", "Días hub ida/vuelta"):
            t.add_column(col, no_wrap=True)
        for col in ("Tiquete 1", "Tiquete 2", "Entrada hub"):
            t.add_column(col)
        for i, c in enumerate(r.combinaciones, 1):
            a, b2 = c.tiquete1, c.tiquete2
            t.add_row(
                str(i),
                c.hub,
                _monto(c.precio, a.moneda),
                _monto(base - c.precio, a.moneda) if base else "-",
                f"{c.horas_en_hub_ida / 24:.1f} / {c.dias_regreso}",
                f"{a.origen}⇄{a.destino} {a.fecha_ida:%d-%b}/{a.fecha_regreso:%d-%b} {_cop(a)} "
                f"{', '.join(a.aerolineas)}",
                f"{b2.origen}⇄{b2.destino} {b2.fecha_ida:%d-%b}/{b2.fecha_regreso:%d-%b} {_cop(b2)} "
                f"{', '.join(b2.aerolineas)}",
                entradas[c.hub].estado.replace("_", " "),
            )
        consola.print(t)
        for i, c in enumerate(r.combinaciones, 1):
            consola.print(f"{i}. T1 {c.tiquete1.url_reserva}\n   T2 {c.tiquete2.url_reserva}", soft_wrap=True)
            for n in [
                *entradas[c.hub].notas,
                *c.tiquete1.notas_migracion,
                *c.tiquete2.notas_migracion,
                *c.tiquete1.advertencias,
                *c.tiquete2.advertencias,
            ]:
                consola.print(f"   [yellow]⚠ {n}[/]", soft_wrap=True)
    consola.print(
        "[yellow]Tiquetes separados: si el primero se retrasa, la aerolínea del segundo no responde. "
        "Pasas migración y recoges maletas en el hub. Al regreso solo se conoce la fecha: revisa que el "
        "tiquete 2 llegue al hub antes de que salga el tiquete 1.[/]"
    )
    if b.hubs_con_visa:
        consola.print(f"[dim]Hubs omitidos porque entrar exige visa: {', '.join(b.hubs_con_visa)}.[/]")
    consola.print(f"[dim]{b.consultas_red} consultas de red, {b.desde_cache} desde caché.[/]")
    if r.detenido_por:
        consola.print(f"[bold red]Búsqueda detenida:[/] {r.motivo}. Resultados parciales arriba.")


def _stopover_a_dict(c, entrada) -> dict:
    return {
        "tipo": "stopover",
        "hub": c.hub,
        "precio": int(c.precio),
        "moneda": c.tiquete1.moneda,
        "dias_ida": c.dias_ida,
        "dias_regreso": c.dias_regreso,
        "horas_en_hub_ida": c.horas_en_hub_ida,
        "entrada_hub": {"estado": entrada.estado, "notas": entrada.notas},
        "tiquete1": _a_dict(c.tiquete1),
        "tiquete2": _a_dict(c.tiquete2),
    }


NOMBRES_ESTRATEGIA = {
    "ida_vuelta": "Ida y vuelta",
    "dos_sencillos": "Dos sencillos",
    "open_jaw": "Open-jaw (1 tiquete)",
    "stopover": "Stopover",
}


@app.command()
def estrategias(
    origen: Annotated[str, typer.Argument(help="IATA de salida, ej. BOG")],
    destino: Annotated[str, typer.Argument(help="IATA o ciudad de llegada, ej. NRT o TYO")],
    ida: Annotated[datetime, typer.Option(formats=["%Y-%m-%d"], help="Salida desde tu ciudad")],
    regreso: Annotated[datetime, typer.Option(formats=["%Y-%m-%d"], help="Salida de regreso")],
    regreso_desde: Annotated[
        str, typer.Option(help="Open-jaw: ciudades desde donde también probar el regreso, ej. KIX,OSA")
    ] = "",
    hubs: Annotated[str, typer.Option(help="Hubs de stopover con tiquetes separados, ej. MAD,IST")] = "",
    dias: Annotated[str, typer.Option(help="Días de stopover en el hub: 1-4 o 2,3")] = "1-4",
    top_hubs: Annotated[int, typer.Option(help="Hubs que se prueban con todos los días")] = 2,
    adultos: int = 1,
    bodega: Annotated[int, typer.Option(help="Maletas de bodega")] = 0,
    max_consultas: Annotated[int, typer.Option(help="Tope de búsquedas")] = 20,
    pausa: Annotated[float, typer.Option(help="Segundos promedio entre peticiones")] = 8.0,
    incluir_con_visa: Annotated[
        bool, typer.Option("--incluir-con-visa", help="Muestra también rutas cuyas escalas exigen visa")
    ] = False,
    sin_cache: Annotated[bool, typer.Option("--sin-cache", help="Ignora la caché al leer")] = False,
    como_json: Annotated[bool, typer.Option("--json", help="Salida JSON estable")] = False,
) -> None:
    """Para unas fechas fijas: ida y vuelta frente a dos sencillos, open-jaw y stopovers, con el ahorro
    y las advertencias de cada una."""
    evaluador = _evaluador()
    otras = _codigos(regreso_desde) if regreso_desde else []
    if otras and not _secreto("SERPAPI_KEY"):
        typer.echo("Falta SERPAPI_KEY: el open-jaw de un solo tiquete solo se pide por SerpApi.", err=True)
        raise typer.Exit(2)
    _en_venta(regreso.date(), regreso.date())  # fechas fijas: si el regreso aún no se vende, error
    try:
        s = SolicitudEscalas(
            origen=origen.upper(),
            destino=destino.upper(),
            ida=ida.date(),
            regreso=regreso.date(),
            hubs=_codigos(hubs) if hubs else [],
            dias=_duraciones(dias),
            top_hubs=top_hubs,
            max_consultas=max_consultas,
            adultos=adultos,
            maletas_bodega=bodega,
        )
    except ValueError as e:
        raise typer.BadParameter(str(e)) from None
    ruta_db = _ruta_db()
    fuente, rango_pausa = _fuente_vuelos(ruta_db, pausa, s.origen, s.destino, *s.hubs, *otras)
    s = _con_cuota(s, fuente)
    kwargs = dict(
        usar_cache=not sin_cache, pausa=rango_pausa, evaluador=evaluador, incluir_con_visa=incluir_con_visa
    )
    if como_json:
        b = buscar_estrategias(s, otras, fuente, RepoSQLite(ruta_db), **kwargs)
    else:
        consola = Console(stderr=True)
        consola.print(f"Hasta {s.max_consultas} consultas (lo que ya esté en caché no cuenta).")
        with Progress(console=consola, transient=True) as prog:
            tarea = prog.add_task("Buscando", total=s.max_consultas)
            b = buscar_estrategias(
                s, otras, fuente, RepoSQLite(ruta_db), al_avanzar=lambda: prog.advance(tarea), **kwargs
            )
    r = b.resultado
    iv = next((o for o in r.opciones if o.estrategia == "ida_vuelta"), None)
    base = iv.precio if iv else None
    opciones = [_estrategia_a_dict(o, s, evaluador, base) for o in r.opciones]
    tasas = _poner_costos(opciones, s.adultos)
    vale = _vale_la_pena(opciones, tasas, s.adultos)
    if como_json:
        typer.echo(
            json.dumps(
                {
                    "base": int(base) if base is not None else None,
                    "opciones": opciones,
                    "hubs_con_visa": b.hubs_con_visa,
                    "consultas_red": b.consultas_red,
                    "desde_cache": b.desde_cache,
                    "descartados_por_visa": b.descartados_por_visa,
                    "detenido_por": r.detenido_por,
                    "motivo": r.motivo,
                    "vale_la_pena": vale,
                },
                ensure_ascii=False,
            )
        )
    else:
        _imprimir_estrategias(s, opciones, b)
        _imprimir_vale_la_pena(vale, Console())
    if r.detenido_por == "bloqueo":
        raise typer.Exit(EXIT_BLOQUEO)


def _estrategia_a_dict(o, s: SolicitudEscalas, evaluador: Evaluador, base) -> dict:
    conexiones = [t.destino for v in o.vuelos for t in v.ida[:-1]]
    # salir por otro país (llegar a NRT, volver desde ICN) es entrar a ese país, como un stopover
    pais = evaluador.paises.get
    otro_pais = o.regreso_desde if o.regreso_desde and pais(o.regreso_desde) != pais(s.destino) else None
    return {
        "estrategia": o.estrategia,
        "precio": int(o.precio),
        "moneda": o.vuelos[0].moneda,
        "diferencia": int(o.precio - base) if base is not None else None,
        "hub": o.hub,
        "regreso_desde": o.regreso_desde,
        "lista": evaluador.categoria(s.origen, s.destino, conexiones, stopover=o.hub or otro_pais),
        "tramites": _tramites(evaluador, s.destino, conexiones, [x for x in (o.hub, otro_pais) if x], s.ida),
        "advertencias": o.advertencias,
        "tiquetes": [_a_dict(v) for v in o.vuelos],
    }


def _imprimir_estrategias(s: SolicitudEscalas, opciones: list[dict], b) -> None:
    consola = Console()
    if not opciones:
        consola.print("Sin resultados.")
    else:
        t = Table(
            title=f"{s.origen}→{s.destino} {s.ida:%d-%b} → {s.regreso:%d-%b}: estrategias (precio estimado)"
        )
        for col in ("#", "Estrategia", "Precio", "vs ida y vuelta"):
            t.add_column(col, no_wrap=True)
        for col in ("Tiquetes", "Visa"):
            t.add_column(col)
        for i, o in enumerate(opciones, 1):
            nombre = NOMBRES_ESTRATEGIA[o["estrategia"]]
            if o["hub"]:
                nombre = f"{nombre} en {o['hub']}"
            if o["regreso_desde"]:
                nombre = f"{nombre}, regreso desde {o['regreso_desde']}"
            if o["estrategia"] == "ida_vuelta":
                vs = "base"
            else:
                dif = o["diferencia"]
                vs = "-" if dif is None else ("+" if dif > 0 else "") + _monto(dif, o["moneda"])
            tiquetes = [
                f"{v['origen']}→{v['destino']} {v['ida']}{'/' + v['regreso'] if v['regreso'] else ''} "
                f"{', '.join(v['aerolineas'])} {_monto(v['precio'], v['moneda'])}"
                for v in o["tiquetes"]
            ]
            t.add_row(
                str(i),
                nombre,
                _monto(o["precio"], o["moneda"]),
                vs,
                "\n".join(tiquetes),
                CORTOS_LISTAS.get(o["lista"], o["lista"]),
            )
        consola.print(t)
        for i, o in enumerate(opciones, 1):
            for v in o["tiquetes"]:
                consola.print(f"{i}. {v['url']}", soft_wrap=True)
            _imprimir_tramites(o, consola)
            for a in o["advertencias"]:
                consola.print(f"   [yellow]⚠ {a}[/]", soft_wrap=True)
    if b.hubs_con_visa:
        consola.print(f"Hubs omitidos porque entrar exige visa: {', '.join(b.hubs_con_visa)}")
    consola.print(
        f"[dim]{b.consultas_red} consultas de red, {b.desde_cache} desde caché, "
        f"{b.descartados_por_visa} opciones descartadas por escalas que exigen visa. "
        "En «vs ida y vuelta», + es más caro y - es ahorro.[/]"
    )


@app.command()
def mejor(
    origenes: Annotated[str, typer.Argument(help="IATA de salida, separados por coma: CLO,BOG")],
    destino: Annotated[str, typer.Argument(help="IATA de llegada, ej. NRT")],
    desde: Annotated[datetime, typer.Option(formats=["%Y-%m-%d"], help="Primera fecha de ida")],
    hasta: Annotated[datetime, typer.Option(formats=["%Y-%m-%d"], help="Última fecha de regreso")],
    dias: Annotated[str, typer.Option(help="Días de viaje: 15,20,30 o un rango 10-14")],
    dias_hub: Annotated[str, typer.Option(help="Días de stopover en el hub: 1-4")] = "1-4",
    hubs: Annotated[
        str | None,
        typer.Option(help="Ciudades de stopover (IATA). Por defecto: todas con prefiltro, si no 10"),
    ] = None,
    hubs_google: Annotated[int, typer.Option(help="Hubs que Google confirma tras el prefiltro")] = 4,
    top_fechas: Annotated[int, typer.Option(help="Pares de fechas baratos donde probar stopovers")] = 2,
    top_hubs: Annotated[int, typer.Option(help="Hubs que se prueban con todos los días")] = 3,
    adultos: int = 1,
    bodega: Annotated[int, typer.Option(help="Maletas de bodega")] = 0,
    max_consultas: Annotated[int, typer.Option(help="Límite total de peticiones a la fuente")] = 60,
    top: int = 10,
    pausa: Annotated[float, typer.Option(help="Pausa media entre peticiones, en segundos")] = 8.0,
    sin_cache: Annotated[bool, typer.Option("--sin-cache", help="Ignora la caché al leer")] = False,
    incluir_con_visa: Annotated[
        bool, typer.Option("--incluir-con-visa", help="Prueba también hubs y escalas que exigen visa")
    ] = False,
    sin_calendario: Annotated[
        bool, typer.Option("--sin-calendario", help="No ordena fechas con el calendario de SerpApi")
    ] = False,
    como_json: Annotated[bool, typer.Option("--json", help="Salida JSON estable")] = False,
) -> None:
    """Lo más barato entre fechas: matriz directa y, en las fechas baratas, stopovers en un hub."""
    evaluador = _evaluador()
    try:
        s = SolicitudMatriz(
            origenes=_codigos(origenes),
            destinos=[destino.upper()],
            fecha_desde=desde.date(),
            fecha_hasta=_en_venta(desde.date(), hasta.date()),
            duraciones=_duraciones(dias),
            max_consultas=max_consultas,
            top=max(top, top_fechas),
            adultos=adultos,
            maletas_bodega=bodega,
        )
    except ValueError as e:
        raise typer.BadParameter(str(e)) from None
    ruta_db = _ruta_db()
    fuente, rango_pausa = _fuente_vuelos(ruta_db, pausa, *s.origenes, *s.destinos)
    s = _con_cuota(s, fuente)
    kwargs = dict(
        usar_calendario=not sin_calendario,
        top_fechas=top_fechas,
        top_hubs=top_hubs,
        usar_cache=not sin_cache,
        pausa=rango_pausa,
        evaluador=evaluador,
        incluir_con_visa=incluir_con_visa,
        hubs_google=hubs_google,
    )
    token = _secreto("TRAVELPAYOUTS_TOKEN")
    if token:
        kwargs["precios"] = Travelpayouts(token)
    lista_hubs = _codigos(hubs) if hubs else (cargar_hubs() if token else _codigos(HUBS_STOPOVER))
    args = (s, lista_hubs, _duraciones(dias_hub), fuente, RepoSQLite(ruta_db))
    if como_json:
        b = buscar_mejor(*args, **kwargs)
    else:
        consola = Console(stderr=True)
        minutos = round(max_consultas * (sum(rango_pausa) / 2 + 3) / 60) + 1
        consola.print(
            f"Hasta {max_consultas} consultas, ≈ {minutos} min en el peor "
            "caso (lo que ya esté en caché no cuenta)."
        )
        with Progress(console=consola, transient=True) as prog:
            tarea = prog.add_task("Buscando", total=max_consultas)
            b = buscar_mejor(*args, al_avanzar=lambda: prog.advance(tarea), **kwargs)

    entradas = {c.hub: evaluador.destino(c.hub) for c in b.stopovers}
    opciones = sorted(
        [{"tipo": "directo", **_a_dict(v)} for v in b.directos]
        + [_stopover_a_dict(c, entradas[c.hub]) for c in b.stopovers],
        key=lambda o: o["precio"],
    )
    por_lista: dict[str, int] = {}  # el top cuenta en cada lista: lo barato con visa no tapa lo sin visa
    elegidas = []
    for o in opciones:
        if o["tipo"] == "directo":
            o["lista"] = evaluador.categoria(o["origen"], o["destino"], o["via"])
            # mismo tiquete por el hub de la aerolínea: puede pedir el stopover de su programa
            o["programas"] = [p["aerolinea"] for p in programas_en(o["via"], o["aerolineas"])]
        else:
            t1, t2 = o["tiquete1"], o["tiquete2"]
            o["lista"] = evaluador.categoria(t1["origen"], t2["destino"], t1["via"] + t2["via"], o["hub"])
        por_lista[o["lista"]] = por_lista.get(o["lista"], 0) + 1
        if por_lista[o["lista"]] <= top:
            elegidas.append(o)
    flexibles = _flexibles(opciones)  # con todas las opciones, no solo el top
    opciones = elegidas
    for o in opciones:
        if o["tipo"] == "directo":
            o["tramites"] = _tramites(evaluador, o["destino"], o["via"], [], o["ida"])
        else:
            t1, t2 = o["tiquete1"], o["tiquete2"]
            o["tramites"] = _tramites(evaluador, t2["destino"], t1["via"] + t2["via"], [o["hub"]], t1["ida"])
    tasas = _poner_costos(opciones, s.adultos)
    vale = _vale_la_pena(opciones, tasas, s.adultos)
    if como_json:
        typer.echo(
            json.dumps(
                {
                    "opciones": opciones,
                    "destino": {"estado": (m := evaluador.destino(destino.upper())).estado, "notas": m.notas},
                    "hubs_con_visa": b.hubs_con_visa,
                    "consultas_red": b.consultas_red,
                    "desde_cache": b.desde_cache,
                    "descartados_por_visa": b.descartados_por_visa,
                    "detenido_por": b.detenido_por,
                    "motivo": b.motivo,
                    "prefiltro": b.prefiltro,
                    "flexibles": flexibles,
                    "vale_la_pena": vale,
                },
                ensure_ascii=False,
            )
        )
    else:
        _imprimir_mejor(opciones, b, evaluador.destino(destino.upper()))
        _imprimir_vale_la_pena(vale, Console())
        _imprimir_flexibles(flexibles)
    if b.detenido_por == "bloqueo":
        raise typer.Exit(EXIT_BLOQUEO)


def _flexibles(opciones: list[dict]) -> dict[str, list[dict]]:
    """Por lista de visa, la opción más barata de cada (duración del viaje, semana de salida)."""
    mejores: dict[tuple, dict] = {}
    for o in opciones:
        # en stopover el viaje va de la ida del tiquete 1 al regreso del tiquete 2 (sale de Tokio)
        ida, regreso = (
            (o["ida"], o["regreso"])
            if o["tipo"] == "directo"
            else (o["tiquete1"]["ida"], o["tiquete2"]["regreso"])
        )
        d_ida = date.fromisoformat(ida)
        duracion = (date.fromisoformat(regreso) - d_ida).days
        semana = (d_ida - timedelta(days=d_ida.weekday())).isoformat()
        clave = (o["lista"], duracion, semana)
        if clave not in mejores or o["precio"] < mejores[clave]["precio"]:
            mejores[clave] = {
                "duracion": duracion,
                "semana": semana,
                "precio": o["precio"],
                "ida": ida,
                "regreso": regreso,
                "tipo": o["tipo"],
            }
    resultado: dict[str, list[dict]] = {}
    for (lista, *_), f in sorted(mejores.items(), key=lambda kv: kv[0][1:]):
        resultado.setdefault(lista, []).append(f)
    return resultado


CORTOS_LISTAS = {
    "sin_visa": "1. Sin visa",
    "escala": "2. Solo escala",
    "en_linea": "3. En línea",
    "con_visa": "4. Visa consular",
    "sin_dato": "Sin dato",
}


def _imprimir_flexibles(flexibles: dict[str, list[dict]]) -> None:
    """Una rejilla por lista: filas = días de viaje, columnas = semana de salida, celda = más barato."""
    consola = Console()
    for lista in LISTAS_VUELO:
        filas = flexibles.get(lista)
        if not filas:
            continue
        semanas = sorted({f["semana"] for f in filas})
        t = Table(title=f"Fechas flexibles · {CORTOS_LISTAS[lista]} (millones COP)", title_justify="left")
        t.add_column("Días", no_wrap=True)
        for sem in semanas:
            t.add_column(f"sem {sem[8:]}/{sem[5:7]}", no_wrap=True, justify="right")
        celdas = {(f["duracion"], f["semana"]): f["precio"] for f in filas}
        minimo = min(celdas.values())
        for dur in sorted({f["duracion"] for f in filas}):
            fila = []
            for sem in semanas:
                p = celdas.get((dur, sem))
                texto = f"{p / 1e6:.2f}".replace(".", ",") if p else "-"
                fila.append(f"[bold green]{texto}[/]" if p == minimo else texto)
            t.add_row(str(dur), *fila)
        consola.print(t)


def _secreto(nombre: str) -> str:
    """De la variable de entorno o, si no existe, del `.env` (git-ignorado). Vacío = no configurado."""
    if nombre in os.environ:
        return os.environ[nombre].strip()
    env = Path(".env")
    if env.exists():
        for linea in env.read_text(encoding="utf-8").splitlines():
            clave, _, valor = linea.partition("=")
            if clave.strip() == nombre:
                return valor.strip().strip("\"'")
    return ""


def _fuente_vuelos(ruta_db: Path, pausa: float, *codigos: str):
    """SerpApi si hay key (API con permiso, sin bloqueos); si no, descarga directa de Google Flights."""
    if key := _secreto("SERPAPI_KEY"):
        return SerpApi(key), (0.5, 1.0)  # el límite lo pone la cuota mensual, no hace falta esperar
    if ciudades := [c for c in codigos if aeropuertos_de(c) != [c]]:
        sueltos = ", ".join(",".join(aeropuertos_de(c)) for c in ciudades)
        raise typer.BadParameter(
            f"{', '.join(ciudades)} tiene varios aeropuertos: se busca así solo con SerpApi (SERPAPI_KEY). "
            f"Sin SerpApi, escribe los aeropuertos: {sueltos}"
        )
    return GoogleFlights(carpeta_depuracion=ruta_db.parent / "depuracion"), (pausa * 2 / 3, pausa * 4 / 3)


def _libres(fuente) -> int | None:
    """Búsquedas de SerpApi que se pueden gastar ya; None si la fuente no tiene cuota o no se leyó.
    Si no queda ninguna, sale con código 3 (pasarse del límite bloquea 24 h)."""
    if not hasattr(fuente, "disponibles"):
        return None
    try:
        libres = fuente.disponibles()
    except Exception as e:  # si la API de cuenta falla, se sigue con lo pedido
        typer.echo(f"No pude leer la cuota de SerpApi ({e!r:.80}); sigo con lo pedido.", err=True)
        return None
    if libres <= 0:
        typer.echo("SerpApi: no quedan búsquedas esta hora o este mes; prueba en una hora.", err=True)
        raise typer.Exit(3)
    return libres


def _con_cuota(s, fuente):
    """Con SerpApi, baja `max_consultas` a lo que queda esta hora y este mes."""
    libres = _libres(fuente)
    if libres is None or libres >= s.max_consultas:
        return s
    # shortcut: las consultas en caché también cuentan contra el límite; recorta de más, no de menos
    typer.echo(f"SerpApi: quedan {libres} búsquedas ahora; bajo --max-consultas a {libres}.", err=True)
    return s.model_copy(update={"max_consultas": libres})


@app.command()
def programa(
    origen: Annotated[str, typer.Argument(help="IATA de salida, ej. BOG")],
    destino: Annotated[str, typer.Argument(help="IATA de llegada, ej. NRT")],
    hub: Annotated[str, typer.Option(help="Hub del programa de stopover, ej. IST")],
    aerolinea: Annotated[str, typer.Option(help="Código IATA de la aerolínea, ej. TK")],
    ida: Annotated[datetime, typer.Option(formats=["%Y-%m-%d"], help="Salida desde tu ciudad")],
    regreso: Annotated[datetime, typer.Option(formats=["%Y-%m-%d"], help="Salida desde el destino")],
    dias: Annotated[str, typer.Option(help="Días entre tu salida y la salida del hub: 2,3 o 2-4")] = "2-4",
    adultos: int = 1,
    sin_cache: Annotated[bool, typer.Option("--sin-cache", help="Ignora la caché al leer")] = False,
    como_json: Annotated[bool, typer.Option("--json", help="Salida JSON estable")] = False,
) -> None:
    """Stopover con el programa de una aerolínea: un solo tiquete multi-ciudad por su hub, comparado
    con el mismo tiquete sin parar. Solo por SerpApi."""
    if not (key := _secreto("SERPAPI_KEY")):
        typer.echo("Falta SERPAPI_KEY: el multi-ciudad solo se pide por SerpApi.", err=True)
        raise typer.Exit(2)
    evaluador = _evaluador()
    _en_venta(regreso.date(), regreso.date())  # fechas fijas: si el regreso aún no se vende, error
    hub, ks = hub.upper(), _duraciones(dias)
    fuente = SerpApi(key)
    if (libres := _libres(fuente)) is not None and libres < 1 + len(ks):
        ks = ks[: libres - 1]  # shortcut: las de caché no gastan, pero se cuentan igual
        typer.echo(f"SerpApi: quedan {libres} búsquedas ahora; pruebo solo {ks or 'el directo'}.", err=True)
    try:
        base = ConsultaVuelo(
            origen=origen.upper(),
            destino=destino.upper(),
            fecha_ida=ida.date(),
            fecha_regreso=regreso.date(),
            adultos=adultos,
            aerolineas=[aerolinea.upper()],
        )
        b = buscar_programa(base, hub, ks, fuente, RepoSQLite(_ruta_db()), usar_cache=not sin_cache)
    except ValueError as e:
        raise typer.BadParameter(str(e)) from None

    def fila(k, v):
        sin_parar = b.directo.precio if b.directo else None
        return {
            "dias": k,
            "precio": int(v.precio),
            "diferencia": int(v.precio - sin_parar) if sin_parar is not None else None,
            "llega_al_hub": v.ida[-1].llegada.isoformat(),
            "sale_del_hub": (base.fecha_ida + timedelta(days=k)).isoformat(),
            "aerolineas": v.aerolineas,
            "via": [t.destino for t in v.ida[:-1]],
            "lista": evaluador.categoria(
                base.origen, base.destino, [t.destino for t in v.ida[:-1]], stopover=hub
            ),
            "url": v.url_reserva,
        }

    opciones = [fila(k, v) for k, v in b.opciones]
    progs = programas_en([hub])
    if como_json:
        d = b.directo
        directo = d and {
            "precio": int(d.precio),
            "aerolineas": d.aerolineas,
            "via": [t.destino for t in d.ida[:-1]],
        }
        datos = {
            "moneda": base.moneda,
            "directo": directo,
            "opciones": opciones,
            "programas": progs,
            "consultas_red": b.consultas_red,
            "desde_cache": b.desde_cache,
            "detenido_por": b.detenido_por,
            "motivo": b.motivo,
        }
        typer.echo(json.dumps(datos, ensure_ascii=False, default=str))
    else:
        consola = Console()
        if b.directo:
            consola.print(
                f"Sin parar, mismo tiquete: [bold]{_cop(b.directo)}[/] ({', '.join(b.directo.aerolineas)})"
            )
        tabla = Table(
            title=f"{base.origen} → {hub} (stopover) → {base.destino}, un solo tiquete {aerolinea.upper()}"
        )
        for col in ("Días", f"Llegas a {hub}", f"Sales de {hub}", "Total", "vs. sin parar", "Vía", "Lista"):
            tabla.add_column(col)
        for o in opciones:
            dif = (
                "-"
                if o["diferencia"] is None
                else ("+" if o["diferencia"] >= 0 else "") + _monto(o["diferencia"], "")
            )
            tabla.add_row(
                str(o["dias"]),
                o["llega_al_hub"].replace("T", " ")[:16],
                o["sale_del_hub"],
                _monto(o["precio"], base.moneda),
                dif.strip(),
                ", ".join(o["via"]) or "directo",
                CORTOS_LISTAS.get(o["lista"], o["lista"]),
            )
        consola.print(tabla)
        if not opciones:
            consola.print(
                f"No salieron tiquetes de {aerolinea.upper()} con stopover en {hub} en esas fechas."
            )
        for p in progs:
            consola.print(f"★ {p['aerolinea']}: {p['beneficio']}. {p['condiciones']} ({p['fuente']})")
        consola.print(
            "[dim]Google solo detalla el primer tramo: la hora de salida del hub se ve al reservar "
            "(el programa pide un mínimo de horas). El hotel se pide a la aerolínea, no va incluido solo.[/]"
        )
        if b.detenido_por:
            consola.print(f"[bold red]Búsqueda detenida:[/] {b.motivo}. No se reintentará durante 24 h.")
    if b.detenido_por == "bloqueo":
        raise typer.Exit(EXIT_BLOQUEO)


def _tiquete(t: dict) -> str:
    ruta = f"{t['origen']}⇄{t['destino']} {t['ida']}/{t['regreso']}"
    return f"{ruta} {', '.join(t['aerolineas'])} {_monto(t['precio'], t['moneda'])}"


def _visa_de(o: dict) -> tuple[str, list[str]]:
    """Peor estado migratorio de la opción y sus avisos (en stopover: ambos tiquetes y entrar al hub)."""
    if o["tipo"] == "directo":
        return o["migracion"] or "-", [*o["notas_migracion"], *o["advertencias"]]
    t1, t2, hub = o["tiquete1"], o["tiquete2"], o["entrada_hub"]
    estados = [e for e in (t1["migracion"], t2["migracion"], hub["estado"]) if e]
    notas = [
        *hub["notas"],
        *t1["notas_migracion"],
        *t2["notas_migracion"],
        *t1["advertencias"],
        *t2["advertencias"],
    ]
    return max(estados, key=GRAVEDAD.get, default="-"), list(dict.fromkeys(notas))


LISTAS_VUELO = {
    "sin_visa": "1. Sin visa: ninguna escala ni stopover pide nada",
    "escala": "2. Solo escala sin salir del aeropuerto (para entrar ese país pide visa)",
    "en_linea": "3. eVisa, autorización o prerregistro en línea (pagas o llenas y te aprueban rápido)",
    "con_visa": "4. Piden visa consular (escala o stopover)",
    "sin_dato": "Sin dato confirmado de tránsito: verifica con la aerolínea",
}


def _tramites(
    ev: Evaluador, destino: str, escalas: list[str], stopovers: list[str], salida: str
) -> list[dict]:
    """Lo que pide cada país de una opción (el destino siempre; escalas y stopover si piden algo)."""
    reqs = analizar(ev, destino, escalas, stopovers, date.fromisoformat(str(salida)), _hoy())
    campos = (
        "pais",
        "rol",
        "estado",
        "tramite",
        "opcion",
        "cubierta_por",
        "dias",
        "tiempo",
        "costo",
        "salir",
    )
    campos += ("alcanza",)
    return [
        {**{k: getattr(q, k) for k in campos}, "antes_de": str(q.antes_de) if q.antes_de else None}
        for q in reqs
        if q.rol == "destino" or q.estado != "libre" or q.salir
    ]


def _tramite_corto(t: dict) -> str:
    if t.get("cubierta_por"):
        return f"{t['pais']}: te exime la visa de {t['cubierta_por']}"
    if t["estado"] == "libre":
        return f"{t['pais']}: no salgas del aeropuerto"
    if t["estado"] == "sin_dato":
        return f"{t['pais']}: sin dato, verifica"
    que = t.get("opcion") or TRAMITES.get(t["tramite"], "trámite")
    texto = f"{t['pais']} {que}" + (f" {t['costo']}" if t["costo"] else "")
    if t["alcanza"] is False:
        return texto + f" (no alcanza: ~{t['dias']} días)"
    return texto + (f", antes del {t['antes_de']}" if t["antes_de"] else ", sin tiempo confirmado")


def _tasas() -> dict[str, float] | None:
    return tasas_de_cambio(_ruta_db().parent / "tasas.json", _hoy())


def _costo(
    tramites: list[dict], moneda: str, tasas: dict | None, personas: int
) -> tuple[int | None, list[str]]:
    """Costo de los trámites en la moneda del tiquete para todos los viajeros, y países sin costo conocido."""
    total, sin_dato = Decimal(0), []
    for t in tramites:
        if t["estado"] not in ("tramite", "requiere_visa") or t.get("cubierta_por"):
            continue
        c = costo_numerico(t["costo"])
        valor = en_moneda(c, moneda, tasas) if c else None
        if valor is None:
            sin_dato.append(t["pais"])
        else:
            total += valor * personas
    return (None if sin_dato else round(total)), sin_dato


def _poner_costos(opciones: list[dict], personas: int) -> dict | None:
    """Pone `costo_tramites` en cada opción; baja tasas de cambio solo si algún costo está en otra moneda."""
    otras = {
        c[1]
        for o in opciones
        for t in o["tramites"]
        if (c := costo_numerico(t["costo"])) and c[0] and c[1] != o["moneda"]
    }
    tasas = _tasas() if otras else None
    for o in opciones:
        o["costo_tramites"] = _costo(o["tramites"], o["moneda"], tasas, personas)[0]
    return tasas


def _vale_la_pena(opciones: list[dict], tasas: dict | None = None, personas: int = 1) -> list[str]:
    """Lo más barato de cada lista frente a lo más barato sin visa, menos lo que cuestan sus trámites."""
    mejores: dict[str, dict] = {}
    for o in sorted(opciones, key=lambda o: o["precio"]):
        mejores.setdefault(o["lista"], o)
    if (sin := mejores.pop("sin_visa", None)) is None:
        return []
    frases = []
    for lista, o in mejores.items():
        pide = "; ".join(_tramite_corto(t) for t in o["tramites"] if t["rol"] != "destino") or "nada más"
        ahorro, nombre, m = sin["precio"] - o["precio"], CORTOS_LISTAS[lista], o["moneda"]
        if ahorro <= 0:
            frases.append(f"{nombre}: no ahorra frente a sin visa, no vale la pena ({pide}).")
            continue
        extra = [t for t in o["tramites"] if t["rol"] != "destino"]
        costo, sin_dato = _costo(extra, m, tasas, personas)
        if sin_dato:
            cuanto = f"costo sin dato de {', '.join(sin_dato)}: réstalo tú"
        elif costo < ahorro:
            neto = _monto(ahorro - costo, m)
            cuanto = f"los trámites cuestan ~{_monto(costo, m)}: te quedan ~{neto}, vale la pena"
        else:
            cuanto = f"los trámites cuestan ~{_monto(costo, m)}, más que el ahorro: no vale la pena"
        frases.append(f"{nombre}: ahorras {_monto(ahorro, m)} frente a sin visa; {cuanto}; pide: {pide}.")
    return frases


def _imprimir_tramites(o: dict, consola: Console) -> None:
    total = "" if o["costo_tramites"] is None else f" · total ~{_monto(o['costo_tramites'], o['moneda'])}"
    consola.print(
        f"   Trámites: {' · '.join(_tramite_corto(t) for t in o['tramites'])}{total}", soft_wrap=True
    )


def _imprimir_vale_la_pena(frases: list[str], consola: Console) -> None:
    if frases:
        consola.print("[bold]¿Vale la pena?[/] (lo más barato de cada lista frente a lo más barato sin visa)")
        for f in frases:
            consola.print(f"• {f}", soft_wrap=True)
        consola.print(
            f"[dim]{AVISO_VISAS} Detalle por país: viajes visa DESTINO --escalas ... --salida ...[/]"
        )


def _imprimir_mejor(opciones: list[dict], b, destino) -> None:
    consola = Console()
    if destino.estado != "libre":
        consola.print(
            f"[bold yellow]Destino: {destino.estado.replace('_', ' ')}[/]. " + " ".join(destino.notas)
        )
    if not opciones:
        consola.print("Sin resultados.")
    opciones = sorted(opciones, key=lambda o: list(LISTAS_VUELO).index(o["lista"]))  # estable: precio
    tablas: dict[str, Table] = {}
    for i, o in enumerate(opciones, 1):
        if (t := tablas.get(o["lista"])) is None:
            t = tablas[o["lista"]] = Table(title=LISTAS_VUELO[o["lista"]], title_justify="left")
            for col in ("#", "Tipo", "Precio", "Fechas"):
                t.add_column(col, no_wrap=True)
            t.add_column("Detalle")
            t.add_column("Visa", no_wrap=True)
        visa = _visa_de(o)[0].replace("_", " ")
        if o["tipo"] == "directo":
            via = ", ".join(o["via"]) or "directo"
            t.add_row(
                str(i),
                f"{o['origen']}→{o['destino']}",
                _monto(o["precio"], o["moneda"]),
                f"{o['ida']} → {o['regreso']}",
                f"{', '.join(o['aerolineas'])} vía {via}",
                visa,
            )
        else:
            t1, t2 = o["tiquete1"], o["tiquete2"]
            t.add_row(
                str(i),
                f"stopover {o['hub']}",
                _monto(o["precio"], t1["moneda"]),
                f"{t1['ida']} → {t1['regreso']}",
                f"{_tiquete(t1)} + {_tiquete(t2)} · "
                f"{o['horas_en_hub_ida'] / 24:.1f} / {o['dias_regreso']} días en el hub",
                visa,
            )
    consola.print("[bold]Lo más barato por lista (precio total ida y vuelta, estimado)[/]")
    for t in tablas.values():
        consola.print(t)
    for i, o in enumerate(opciones, 1):
        urls = [o["url"]] if o["tipo"] == "directo" else [o["tiquete1"]["url"], o["tiquete2"]["url"]]
        consola.print(f"{i}. " + "\n   ".join(urls), soft_wrap=True)
        _imprimir_tramites(o, consola)
        for nota in _visa_de(o)[1]:
            consola.print(f"   [yellow]⚠ {nota}[/]", soft_wrap=True)
        for p in programas_en(o.get("via", []), o.get("programas", [])):
            consola.print(
                f"   [green]★ {p['aerolinea']}: con este mismo tiquete puedes pedir stopover en "
                f"{', '.join(p['hubs'])}. {p['beneficio']}. {p['condiciones']} ({p['fuente']})[/]",
                soft_wrap=True,
            )
    if any(o["tipo"] == "stopover" for o in opciones):
        consola.print(
            "[yellow]Stopover = 2 tiquetes separados: pasas migración y recoges maletas en el hub, y si "
            "el primero se retrasa nadie te reubica. Del regreso solo se conoce la fecha.[/]"
        )
    if b.hubs_con_visa:
        consola.print(f"[dim]Hubs omitidos porque entrar exige visa: {', '.join(b.hubs_con_visa)}.[/]")
    for linea in b.prefiltro:
        consola.print(f"[dim]Prefiltro: {linea}[/]")
    consola.print(f"[dim]{b.consultas_red} consultas de red, {b.desde_cache} desde caché.[/]")
    if b.detenido_por:
        consola.print(
            f"[bold red]Búsqueda detenida:[/] {b.motivo}. Resultados parciales arriba. "
            "La caché guarda lo consultado 6 h: repetir el comando después retoma sin repetir peticiones."
        )


TITULOS_LISTAS = {
    "sin_visa": "Sin visa",
    "en_linea": "Trámite en línea (autorización o eVisa: pagas, envías y te aprueban en horas o días)",
    "escala": "Si exigen visa para entrar: ¿puedes hacer escala sin salir del aeropuerto?",
    "con_visa": "Visa con proceso de aprobación (consulado)",
    "sin_dato": "Sin dato",
}
ESCALA = {
    "libre": "sí, sin visa",
    "requiere_visa": "no: exige visa de tránsito",
    "tramite": "con trámite en línea",
    "sin_dato": "sin dato, confirma con la aerolínea",
}


@app.command()
def historial(
    origen: Annotated[str, typer.Argument(help="IATA de salida, ej. BOG")],
    destino: Annotated[str, typer.Argument(help="IATA de llegada, ej. NRT")],
    ida: Annotated[datetime | None, typer.Option(formats=["%Y-%m-%d"], help="Solo esta fecha de ida")] = None,
    regreso: Annotated[
        datetime | None, typer.Option(formats=["%Y-%m-%d"], help="Solo esta fecha de regreso")
    ] = None,
    top: Annotated[int, typer.Option(help="Últimas consultas que se muestran")] = 20,
    como_json: Annotated[bool, typer.Option("--json", help="Salida JSON estable")] = False,
) -> None:
    """Precios mínimos que dieron las búsquedas ya hechas de una ruta (no gasta consultas)."""
    h = historial_precios(
        RepoSQLite(_ruta_db()),
        origen.upper(),
        destino.upper(),
        ida.date() if ida else None,
        regreso.date() if regreso else None,
    )
    if como_json:
        typer.echo(json.dumps(h, ensure_ascii=False, indent=2))
        return
    consola = Console()
    if not h["serie"]:
        consola.print(f"Sin historial de {origen.upper()}→{destino.upper()}: aún no se ha buscado.")
        return
    for etiqueta, f in (("Mínimo visto", h["min"]), ("Máximo visto", h["max"]), ("Último", h["ultimo"])):
        fechas = f"{f['fecha_ida']} → {f['fecha_regreso'] or '-'}"
        consola.print(
            f"{etiqueta}: {_monto(f['precio'], f['moneda'])} ({fechas}, {', '.join(f['aerolineas'])}; "
            f"consultado {f['consultado_en'][:16].replace('T', ' ')})"
        )
    t = Table(title=f"{origen.upper()}→{destino.upper()}: últimas {min(top, len(h['serie']))} consultas")
    for col in ("Consultado", "Ida", "Regreso", "Precio", "Aerolíneas"):
        t.add_column(col)
    for f in h["serie"][-top:][::-1]:
        t.add_row(
            f["consultado_en"][:16].replace("T", " "),
            f["fecha_ida"],
            f["fecha_regreso"] or "-",
            _monto(f["precio"], f["moneda"]),
            ", ".join(f["aerolineas"]),
        )
    consola.print(t)
    consola.print(
        "[dim]Mínimo de cada búsqueda hecha, sin evaluar visas: si buscaste con --incluir-con-visa puede "
        "ser una ruta que exige visa.[/]"
    )


def _ruta_pasaporte() -> Path:
    return _ruta_db().parent / "pasaporte.enc"


def _clave() -> bytes:
    return obtener_clave()


def _pasaporte() -> Pasaporte | None:
    """El pasaporte descifrado, o None si no se ha guardado (entonces no toca el llavero)."""
    if not _ruta_pasaporte().exists():
        return None
    return Pasaporte(**leer_cifrado(_ruta_pasaporte(), _clave()))


@app.command()
def pasaporte(
    ver: Annotated[bool, typer.Option("--ver", help="Muestra lo guardado, con el número oculto")] = False,
    borrar: Annotated[bool, typer.Option("--borrar", help="Borra el archivo cifrado")] = False,
) -> None:
    """Guarda tu pasaporte cifrado (clave en el llavero del sistema) para llenar borradores de visa."""
    ruta = _ruta_pasaporte()
    if borrar:
        ruta.unlink(missing_ok=True)
        typer.echo("Pasaporte borrado.")
        return
    if ver:
        if (p := _pasaporte()) is None:
            typer.echo("No hay pasaporte guardado: corre viajes pasaporte.")
            return
        typer.echo(f"{p.nombres} {p.apellidos} · pasaporte ***{p.numero[-3:]} · vence {p.vencimiento}")
        return
    campos = {
        "nombres": "Nombres (como en el pasaporte)",
        "apellidos": "Apellidos",
        "numero": "Número de pasaporte",
        "nacimiento": "Fecha de nacimiento (AAAA-MM-DD)",
        "vencimiento": "Fecha de vencimiento (AAAA-MM-DD)",
    }
    try:
        p = Pasaporte(**{k: typer.prompt(texto).strip() for k, texto in campos.items()})
    except ValueError as e:
        raise typer.BadParameter(str(e)) from None
    guardar_cifrado(ruta, p.model_dump(mode="json"), _clave())
    typer.echo(f"Pasaporte guardado cifrado en {ruta} (la clave está en el llavero del sistema).")
    if aviso := aviso_pasaporte(p.vencimiento, _hoy()):
        typer.echo(aviso)


@app.command()
def documentos(
    destino: Annotated[str, typer.Argument(help="País (ISO) o aeropuerto/ciudad (IATA)")],
    ida: Annotated[datetime, typer.Option(formats=["%Y-%m-%d"], help="Fecha de ida")],
    regreso: Annotated[datetime, typer.Option(formats=["%Y-%m-%d"], help="Fecha de regreso")],
    como_json: Annotated[bool, typer.Option("--json", help="Salida JSON estable")] = False,
) -> None:
    """Documentos que pide el destino y un borrador con tus datos e itinerario. No envía nada."""
    d = preparar_documentos(_evaluador(), destino.upper(), ida.date(), regreso.date(), _pasaporte())
    if como_json:
        typer.echo(json.dumps({**d, "aviso": AVISO_DOCUMENTOS}, ensure_ascii=False))
        return
    consola = Console()
    consola.print(f"[bold]Documentos para {d['pais']}[/] (pasaporte {_cargar_perfil().nacionalidad})")
    if d["lista"]:
        for doc in d["lista"]:
            consola.print(f"[ ] {doc}", markup=False)
        consola.print(f"[dim]Lista orientativa: {d['fuente_lista']}[/]", soft_wrap=True)
    else:
        consola.print("Sin lista curada para este país.")
    if d["fuente_oficial"]:
        consola.print(f"Lista oficial: {d['fuente_oficial']}", soft_wrap=True)
    if d["pasaporte"]:
        consola.print(f"[yellow]⚠ {d['pasaporte']}[/]")
    if d["borrador"]["Pasaporte"] == COMPLETA:
        consola.print("[dim]Para llenar tus datos: viajes pasaporte (se guarda cifrado).[/]")
    t = Table(title="Borrador del formulario", title_justify="left")
    t.add_column("Campo")
    t.add_column("Valor")
    for campo, valor in d["borrador"].items():
        t.add_row(campo, str(valor))
    consola.print(t)
    t = Table(title="Itinerario día por día (borrador)", title_justify="left")
    t.add_column("Fecha", no_wrap=True)
    t.add_column("Plan")
    for dia in d["itinerario"]:
        t.add_row(dia["fecha"], dia["plan"])
    consola.print(t)
    consola.print(f"[yellow]{AVISO_DOCUMENTOS}[/]")


AVISO_DOCUMENTOS = (
    "El agente no envía formularios ni paga trámites: revisa el borrador, completa lo que falta y "
    "preséntalo tú. Información no oficial: confirma en la embajada."
)
AVISO_VISAS = (
    "Información no oficial (reglas curadas y Passport Index): verifica en la embajada o el sitio oficial "
    "antes de comprar o pagar un trámite."
)
DONDE = {"destino": "Destino", "stopover": "Stopover (sales)", "escala": "Escala (sin salir)"}


def _que_pide(q) -> str:
    if q.estado == "libre":
        return "nada" + (f" · para salir: {q.salir.replace('_', ' ')}" if q.salir else "")
    if q.estado == "sin_dato":
        return "sin dato"
    if q.cubierta_por:
        return f"nada: te exime la visa de {q.cubierta_por}"
    que = TRAMITES.get(q.tramite, q.estado.replace("_", " "))
    return f"{que}: {q.opcion}" if q.opcion else que


@app.command()
def visa(
    destino: Annotated[str, typer.Argument(help="País (ISO: JP) o aeropuerto/ciudad (IATA: NRT, TYO)")],
    escalas: Annotated[str, typer.Option(help="Escalas sin salir del aeropuerto, ej. MEX,LHR")] = "",
    stopover: Annotated[str, typer.Option(help="Donde sales del aeropuerto unos días, ej. IST")] = "",
    salida: Annotated[
        datetime | None, typer.Option(formats=["%Y-%m-%d"], help="Tu fecha de salida, para las fechas límite")
    ] = None,
    regreso: Annotated[
        datetime | None,
        typer.Option(formats=["%Y-%m-%d"], help="Tu regreso, para revisar la vigencia del pasaporte"),
    ] = None,
    moneda: Annotated[str, typer.Option(help="Moneda del costo total de los trámites")] = "COP",
    como_json: Annotated[bool, typer.Option("--json", help="Salida JSON estable")] = False,
) -> None:
    """Qué pide el destino y cada escala o stopover, cuánto tarda, hasta cuándo tramitarlo y qué conviene."""
    reqs = analizar(
        _evaluador(),
        destino.upper(),
        _codigos(escalas),
        _codigos(stopover),
        salida.date() if salida else None,
        _hoy(),
    )
    frases = recomendaciones(reqs)
    fin = regreso or salida
    if fin and (p := _pasaporte()) and (aviso := aviso_pasaporte(p.vencimiento, fin.date())):
        frases.insert(0, aviso)
    filas, moneda = [asdict(q) for q in reqs], moneda.upper()
    otras = {c[1] for f in filas if (c := costo_numerico(f["costo"])) and c[0] and c[1] != moneda}
    total, sin_costo = _costo(filas, moneda, _tasas() if otras else None, 1)
    if como_json:
        datos = {
            "requisitos": filas,
            "recomendaciones": frases,
            "costo_total": total,
            "moneda": moneda,
            "costo_sin_dato": sin_costo,
            "aviso": AVISO_VISAS,
        }
        typer.echo(json.dumps(datos, ensure_ascii=False, default=str))
        return
    consola = Console()
    t = Table(title=f"Visas y trámites para pasaporte {_cargar_perfil().nacionalidad}", title_justify="left")
    for col in ("País", "Dónde", "Qué pide", "Tiempo", "Costo", "Empieza antes del"):
        t.add_column(col)
    for q in reqs:
        tiempo = q.tiempo or (f"~{q.dias} días (estimado)" if q.dias_estimado else "-")
        t.add_row(
            q.pais,
            DONDE[q.rol],
            _que_pide(q),
            "-" if q.cubierta_por else tiempo,
            "-" if q.cubierta_por else q.costo or "-",
            str(q.antes_de) if q.antes_de else "-",
        )
    consola.print(t)
    if total is not None:
        consola.print(f"Costo de los trámites: ~{_monto(total, moneda)} por persona.")
    else:
        consola.print(
            f"Costo total sin dato: falta el costo (o la tasa de cambio) de {', '.join(sin_costo)}."
        )
    for f in frases:
        consola.print(f"• {f}", soft_wrap=True)
    for q in reqs:
        if q.fuente:
            consola.print(f"[dim]{q.pais}: {q.fuente} (verificado {q.verificado_en})[/]", soft_wrap=True)
        if q.costo_fuente:
            consola.print(f"[dim]{q.pais}, costo: {q.costo_fuente}[/]", soft_wrap=True)
    consola.print("Antes de pagar: viajes revisar con el mismo destino y escalas (¿cambió alguna fuente?).")
    consola.print(f"[yellow]{AVISO_VISAS}[/]")


PAUSA_PAGINAS = (1.0, 2.5)  # segundos entre páginas oficiales: bajo volumen
ROL_REVISION = {**DONDE, "programa": "Programa de stopover"}


@app.command()
def revisar(
    destino: Annotated[str, typer.Argument(help="País (ISO: JP) o aeropuerto/ciudad (IATA: NRT, TYO)")],
    escalas: Annotated[str, typer.Option(help="Escalas sin salir del aeropuerto, ej. MEX,LHR")] = "",
    stopover: Annotated[str, typer.Option(help="Donde sales del aeropuerto unos días, ej. IST")] = "",
    sin_red: Annotated[
        bool, typer.Option("--sin-red", help="Solo edades y choques, sin bajar páginas")
    ] = False,
    como_json: Annotated[bool, typer.Option("--json", help="Salida JSON estable")] = False,
) -> None:
    """¿Está al día lo que usa este viaje? Reglas viejas, choques con Passport Index y páginas cambiadas."""
    ev = _evaluador()
    curadas = {p: r for p, r in ev.reglas.items() if not r.get("base")}
    base = leer_base(_ruta_base(), ev.perfil.nacionalidad)
    vias, paradas = _codigos(escalas), _codigos(stopover)
    items = [(q.pais, q.rol, curadas.get(q.pais)) for q in analizar(ev, destino.upper(), vias, paradas)]
    items += [(p["aerolinea"], "programa", p) for p in programas_en(vias + paradas)]
    verificadas = {u: r["verificado_en"] for _, _, r in items if r for u in fuentes_de(r)}
    paginas = (
        {}
        if sin_red
        else revisar_paginas(
            verificadas, _ruta_db().parent / "huellas.json", _hoy(), huella_pagina, PAUSA_PAGINAS
        )
    )
    segunda, aviso_tb = {}, None
    if (clave := _secreto("RAPIDAPI_KEY")) and not sin_red:
        paises = [n for n, rol, _ in items if rol != "programa"]
        cache = _ruta_db().parent / "travelbuddy.json"
        segunda, aviso_tb = entrada_travelbuddy(
            ev.perfil.nacionalidad, paises, clave, cache, _hoy(), pedir_travelbuddy
        )
    revisiones = revisar_vigencia(items, base, _hoy(), paginas, segunda)
    al_dia = all(x.estado == "al_dia" for x in revisiones)
    if como_json:
        datos = {
            "al_dia": al_dia,
            "revisiones": [asdict(x) for x in revisiones],
            "paginas": paginas,
            "travelbuddy": segunda,
            "aviso_travelbuddy": aviso_tb,
        }
        typer.echo(json.dumps(datos, ensure_ascii=False))
        return
    consola = Console()
    t = Table(title="¿Está al día lo que usa este viaje?", title_justify="left")
    for col in ("Qué", "Dónde", "Estado"):
        t.add_column(col, no_wrap=True)
    t.add_column("Por qué")
    for x in revisiones:
        estado = "[green]al día[/]" if x.estado == "al_dia" else "[yellow]revisar[/]"
        t.add_row(x.nombre, ROL_REVISION[x.rol], estado, "\n".join(x.motivos) or "-")
    consola.print(t)
    if sin_red:
        consola.print("[dim]Sin red: no revisé si cambiaron las páginas oficiales.[/]")
    if segunda:
        consola.print(
            f"[dim]Segunda opinión no oficial: Travel Buddy ({FUENTE_TRAVELBUDDY}), {len(segunda)} países.[/]"
        )
    if aviso_tb:
        consola.print(f"[yellow]Travel Buddy dejó de responder: {aviso_tb}.[/]")
    if al_dia:
        consola.print("Todo al día: reglas de menos de 90 días y páginas sin cambios.")
    else:
        consola.print(
            "Para ponerlo al día: en Claude Code pide «actualiza las reglas de este viaje» (skill "
            "actualizar-viaje), o abre las fuentes marcadas y verifica tú.",
            soft_wrap=True,
        )
    consola.print(f"[yellow]{AVISO_VISAS}[/]")


@app.command()
def visas(
    actualizar: Annotated[
        bool, typer.Option("--actualizar", help="Baja la entrada a todos los países (Passport Index, gratis)")
    ] = False,
    como_json: Annotated[bool, typer.Option("--json", help="Salida JSON")] = False,
) -> None:
    """Tus listas de países según tu pasaporte y visas: sin visa, en línea, escala y consulado."""
    if actualizar:
        filas = descargar_base(_ruta_base())
        typer.echo(f"Passport Index: {filas} pares pasaporte–destino guardados en {_ruta_base()}.", err=True)
    listas = _evaluador().listas()
    datos = {
        nombre: [
            {"pais": p, "transito": x}
            if nombre == "escala"
            else {"pais": p, **{k: x.get(k) for k in ("tramite", "tiempo", "costo", "nota", "fuente")}}
            for p, x in items
        ]
        for nombre, items in listas.items()
    }
    if como_json:
        typer.echo(json.dumps(datos, ensure_ascii=False, default=str))
        return
    consola = Console()
    for nombre, items in datos.items():
        if not items:
            continue
        t = Table(title=TITULOS_LISTAS[nombre], title_justify="left")
        if nombre == "escala":
            t.add_column("País", no_wrap=True)
            t.add_column("Escala sin salir del aeropuerto")
            for x in items:
                t.add_row(x["pais"], ESCALA.get(x["transito"], x["transito"]))
        else:
            for col in ("País", "Trámite", "Tiempo", "Costo"):
                t.add_column(col, no_wrap=True)
            t.add_column("Nota")
            for x in items:
                t.add_row(x["pais"], x["tramite"] or "-", x["tiempo"] or "-", x["costo"] or "-", x["nota"])
        consola.print(t)
    consola.print(
        "[dim]Reglas curadas a mano con fuente (visas/reglas.toml) y, para el resto de países, "
        "Passport Index (viajes visas --actualizar); ninguna es oficial. Verifica antes de comprar.[/]"
    )


@app.command()
def grafo(
    origen: Annotated[str, typer.Argument(help="IATA de salida, ej. BOG")],
    destino: Annotated[str, typer.Argument(help="IATA de llegada, ej. NRT")],
    meses: Annotated[str, typer.Option(help="Meses de salida AAAA-MM, separados por coma: 2027-10,2027-11")],
    hubs: Annotated[
        str | None, typer.Option(help="Hubs a considerar; por defecto todos los de datos/hubs.txt")
    ] = None,
    max_hubs: Annotated[int, typer.Option(help="Máximo de hubs (tiquetes separados) por camino")] = 2,
    top: Annotated[int, typer.Option(help="Caminos a mostrar por lista de visa")] = 5,
    como_json: Annotated[bool, typer.Option("--json", help="Salida JSON")] = False,
) -> None:
    """Caminos más baratos origen → hub(s) → destino con precios orientativos gratis (Travelpayouts),
    agrupados por lista de visa. No gasta la cuota de SerpApi ni de Google."""
    token = _secreto("TRAVELPAYOUTS_TOKEN")
    if not token:
        typer.echo(
            "Falta TRAVELPAYOUTS_TOKEN (entorno o .env): el grafo usa precios de Travelpayouts.", err=True
        )
        raise typer.Exit(2)
    lista_meses = _codigos(meses) if "," in meses else [meses.strip()]
    for m in lista_meses:
        try:
            datetime.strptime(m, "%Y-%m")
        except ValueError:
            raise typer.BadParameter(f"mes inválido: {m!r} (usa AAAA-MM)", param_hint="--meses") from None
    evaluador = _evaluador()
    lista_hubs = _codigos(hubs) if hubs else cargar_hubs()
    precios = Travelpayouts(token)
    resultado = {}
    for mes in lista_meses:
        if como_json:
            evaluados = armar_grafo(
                origen.upper(), destino.upper(), mes, lista_hubs, precios, evaluador, max_hubs=max_hubs
            )
        else:
            with Progress(console=Console(stderr=True), transient=True) as prog:
                tarea = prog.add_task(f"Precios {mes}", total=1 + 2 * len(lista_hubs) + 8 * 12)
                evaluados = armar_grafo(
                    origen.upper(),
                    destino.upper(),
                    mes,
                    lista_hubs,
                    precios,
                    evaluador,
                    max_hubs=max_hubs,
                    al_avanzar=lambda t=tarea: prog.advance(t),
                )
        por_lista: dict[str, int] = {}
        elegidos = []
        for e in evaluados:  # ya vienen por precio; el top cuenta en cada lista
            por_lista[e.lista] = por_lista.get(e.lista, 0) + 1
            if por_lista[e.lista] <= top:
                elegidos.append(e)
        resultado[mes] = elegidos
    if como_json:
        typer.echo(
            json.dumps(
                {
                    "moneda": "COP",
                    "meses": {
                        mes: {"caminos": [_camino_a_dict(e) for e in elegidos]}
                        for mes, elegidos in resultado.items()
                    },
                },
                ensure_ascii=False,
            )
        )
        return
    _imprimir_grafo(origen.upper(), destino.upper(), resultado)


def _camino_a_dict(e) -> dict:
    return {
        "nodos": list(e.camino.nodos),
        "tramos": [{"origen": a, "destino": b, "precio": int(p)} for a, b, p in e.camino.tramos],
        "precio": int(e.camino.precio),
        "lista": e.lista,
        "aproximado": e.aproximado,
        "programas": [
            {k: p[k] for k in ("aerolinea", "hubs", "beneficio", "condiciones", "fuente")}
            for p in e.programas
        ],
    }


def _imprimir_grafo(origen: str, destino: str, resultado: dict) -> None:
    consola = Console()
    programas: dict[str, dict] = {}
    sugeridos: list[tuple] = []  # (precio, hub) de caminos de 1 hub que se pueden confirmar
    for mes, elegidos in resultado.items():
        consola.print(
            f"[bold]Salidas en {mes}: caminos más baratos (precio orientativo, ida y vuelta por tiquete)[/]"
        )
        if not elegidos:
            consola.print("Sin precios para este mes.")
        for lista, titulo in LISTAS_VUELO.items():
            filas = [e for e in elegidos if e.lista == lista]
            if not filas:
                continue
            t = Table(
                title=titulo.replace("ninguna escala ni stopover", "ningún stopover"), title_justify="left"
            )
            for col in ("#", "Camino", "Total"):
                t.add_column(col, no_wrap=True)
            t.add_column("Tiquetes")
            t.add_column("Programa (con 1 tiquete)")
            for i, e in enumerate(filas, 1):
                t.add_row(
                    str(i),
                    " → ".join(e.camino.nodos),
                    _monto(e.camino.precio, "COP") + (" ≈" if e.aproximado else ""),
                    " + ".join(f"{a}⇄{b} {_monto(p, 'COP')}" for a, b, p in e.camino.tramos),
                    ", ".join(p["aerolinea"] for p in e.programas) or "-",
                )
                programas.update({p["aerolinea"]: p for p in e.programas})
                if lista not in ("con_visa", "sin_dato") and len(e.camino.hubs) == 1:
                    sugeridos.append((e.camino.precio, e.camino.hubs[0]))
            consola.print(t)
    for p in programas.values():
        consola.print(
            f"[green]★ {p['aerolinea']} ({', '.join(p['hubs'])}):[/] {p['beneficio']}. "
            f"{p['condiciones']} ({p['fuente']})",
            soft_wrap=True,
        )
    consola.print(
        "[dim]Precios orientativos de Travelpayouts (búsquedas recientes de otros usuarios): "
        "no son precio final. "
        "≈ = algún tramo no tenía dato para ese mes y se usó el más barato visto en otra fecha. "
        "Cada hub es un stopover con tiquetes separados: pasas migración y recoges maletas. "
        "Los programas de aerolínea aplican solo con un tiquete de esa aerolínea que pase por su hub.[/]"
    )
    sugeridos = list(dict.fromkeys(h for _, h in sorted(sugeridos)))
    if sugeridos:
        consola.print(
            "Para confirmar con precios reales: "
            f"uv run viajes mejor {origen} {destino} --hubs {','.join(sugeridos[:4])} …",
            soft_wrap=True,
        )
