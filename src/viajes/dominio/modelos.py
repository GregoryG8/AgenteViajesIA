from datetime import date, datetime
from decimal import Decimal
from itertools import pairwise
from typing import Literal

from pydantic import BaseModel, Field, model_validator

Cabina = Literal["economy", "premium-economy", "business", "first"]

# Fijas: toda opción con tiquetes que se conectan o con autotransbordo sale con ellas (un test lo exige)
TIQUETES_SEPARADOS = [
    "Tiquetes separados: si el primero se retrasa o se cancela, la aerolínea del segundo no te reubica "
    "ni te devuelve el dinero.",
    "En el hub pasas migración (entras al país), recoges la maleta y la vuelves a facturar.",
]
AUTOTRANSBORDO = (
    "Autotransbordo: en la escala recoges la maleta, pasas migración y vuelves a facturar; revisa en el "
    "enlace si es un solo tiquete (si son separados y pierdes la conexión, nadie te reubica)."
)


class Tramo(BaseModel):
    """Un segmento volado. Horas locales del aeropuerto (sin zona horaria)."""

    origen: str
    destino: str
    salida: datetime
    llegada: datetime
    aerolinea: str | None = None  # fast-flights no la da por tramo
    numero_vuelo: str | None = None
    duracion_min: int


class Equipaje(BaseModel):
    mano_incluida: bool | None = None
    bodega_incluidas: int | None = None
    tarifa_bodega_estimada: Decimal | None = None


class Vuelo(BaseModel):
    """Una opción cotizada. En ida y vuelta, `precio` es el total y `regreso`
    puede venir vacío: Google solo detalla la ida en la primera página."""

    aerolineas: list[str]
    precio: Decimal
    moneda: str
    ida: list[Tramo]
    regreso: list[Tramo] = []
    fecha_regreso: date | None = None
    escalas: int
    duracion_min: int
    equipaje: Equipaje | None = None
    url_reserva: str
    fuente: str
    consultado_en: datetime
    autotransbordo: bool = False
    migracion: str | None = None  # libre | tramite | sin_dato | requiere_visa (lo pone el evaluador)
    notas_migracion: list[str] = []

    @model_validator(mode="after")
    def _cambio_de_aeropuerto(self):
        # la búsqueda no dice si un itinerario es autotransbordo (SerpApi solo lo da en booking_options,
        # 1 búsqueda más por opción); cambiar de aeropuerto en la escala sí se ve y casi siempre lo es
        if self.cambios_de_aeropuerto:
            self.autotransbordo = True
        return self

    @property
    def cambios_de_aeropuerto(self) -> list[tuple[str, str]]:
        return [(a.destino, b.origen) for a, b in pairwise(self.ida) if a.destino != b.origen]

    @property
    def advertencias(self) -> list[str]:
        if not self.autotransbordo:
            return []
        cambios = ", ".join(f"{a}→{b}" for a, b in self.cambios_de_aeropuerto)
        return [AUTOTRANSBORDO + (f" Cambias de aeropuerto: {cambios}." if cambios else "")]

    @property
    def fecha_ida(self) -> date:
        return self.ida[0].salida.date()

    @property
    def origen(self) -> str:
        return self.ida[0].origen

    @property
    def destino(self) -> str:
        return self.ida[-1].destino


class ConsultaVuelo(BaseModel):
    """Una petición a una fuente. Su JSON normalizado es la clave de caché."""

    origen: str
    destino: str
    fecha_ida: date
    fecha_regreso: date | None = None
    adultos: int = Field(1, ge=1, le=9)
    cabina: Cabina = "economy"
    maletas_bodega: int = Field(0, ge=0, le=2)
    moneda: str = "COP"
    max_escalas: int | None = None
    conexiones: list[str] | None = None  # aeropuertos de escala permitidos; None = cualquiera
    # Multi-ciudad con un solo tiquete: origen→escala_en (fecha_ida), escala_en→destino (fecha_escala),
    # destino→origen (fecha_regreso). Vacíos no salen en el JSON: la clave de caché de lo demás no cambia.
    escala_en: str | None = Field(None, exclude_if=lambda v: v is None)
    fecha_escala: date | None = Field(None, exclude_if=lambda v: v is None)
    aerolineas: list[str] | None = Field(None, exclude_if=lambda v: v is None)  # IATA permitidas
    # Open-jaw con un solo tiquete: el regreso sale de aquí y no del destino (llegar a NRT, volver desde KIX)
    regreso_desde: str | None = Field(None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def _escala_dentro_del_viaje(self):
        if self.escala_en and not (
            self.fecha_escala
            and self.fecha_regreso
            and self.fecha_ida < self.fecha_escala < self.fecha_regreso
        ):
            raise ValueError("la salida del hub debe quedar entre la ida y el regreso")
        if self.regreso_desde and not self.fecha_regreso:
            raise ValueError("un open-jaw necesita fecha de regreso")
        return self


class ConsultaCalendario(BaseModel):
    """Precio ida y vuelta de Google por cada fecha de salida entre `desde` y `hasta`, para viajes de
    `dias` días. Es el más barato por CUALQUIER ruta (sin filtro de escalas): solo sirve para ordenar
    fechas, que luego se confirman con `ConsultaVuelo`."""

    tipo: Literal["calendario"] = "calendario"  # su JSON nunca coincide con el de una ConsultaVuelo
    origen: str
    destino: str
    desde: date
    hasta: date
    dias: int = Field(ge=1)
    adultos: int = Field(1, ge=1, le=9)
    cabina: Cabina = "economy"
    moneda: str = "COP"


class Perfil(BaseModel):
    """Lo mínimo para decidir rutas: nacionalidad y visas vigentes (ISO alfa-2). Sin número de pasaporte."""

    nacionalidad: str = Field(min_length=2, max_length=2)
    visas: list[str] = []


class Pasaporte(BaseModel):
    """Datos del pasaporte: solo se guardan cifrados (almacen/cifrado.py), nunca en texto plano."""

    nombres: str = Field(min_length=1)
    apellidos: str = Field(min_length=1)
    numero: str = Field(min_length=5, max_length=20)
    nacimiento: date
    vencimiento: date


class _Viajeros(BaseModel):
    """Quiénes viajan y cómo; sabe armar la consulta a la fuente."""

    adultos: int = Field(1, ge=1, le=9)
    cabina: Cabina = "economy"
    maletas_bodega: int = Field(0, ge=0, le=2)
    moneda: str = "COP"

    def consulta(self, origen: str, destino: str, ida: date, regreso: date | None) -> ConsultaVuelo:
        return ConsultaVuelo(
            origen=origen,
            destino=destino,
            fecha_ida=ida,
            fecha_regreso=regreso,
            adultos=self.adultos,
            cabina=self.cabina,
            maletas_bodega=self.maletas_bodega,
            moneda=self.moneda,
        )


class SolicitudMatriz(_Viajeros):
    origenes: list[str] = Field(min_length=1)
    destinos: list[str] = Field(min_length=1)
    fecha_desde: date
    fecha_hasta: date
    duraciones: list[int] = Field(min_length=1)  # días de viaje a probar, ej. [15, 20, 30]
    max_consultas: int = Field(60, ge=1)
    top: int = Field(5, ge=1)

    @model_validator(mode="after")
    def _rangos(self):
        if self.fecha_hasta < self.fecha_desde:
            raise ValueError("fecha_hasta es anterior a fecha_desde")
        if any(d < 1 for d in self.duraciones):
            raise ValueError("las duraciones deben ser de al menos 1 día")
        self.duraciones = sorted(set(self.duraciones))
        return self


class SolicitudEscalas(_Viajeros):
    """Tiquetes separados: origen⇄hub y hub⇄destino, con `dias` de stopover en el hub."""

    origen: str
    destino: str
    ida: date
    regreso: date
    hubs: list[str]
    dias: list[int] = Field(min_length=1)  # días en el hub a probar, ej. [1, 2, 3, 4]
    top_hubs: int = Field(3, ge=1)  # hubs que se amplían con todos los días
    max_consultas: int = Field(40, ge=1)

    @model_validator(mode="after")
    def _rangos(self):
        if self.regreso <= self.ida:
            raise ValueError("el regreso debe ser posterior a la ida")
        if any(d < 1 for d in self.dias):
            raise ValueError("los días de stopover deben ser al menos 1")
        self.dias = sorted(set(self.dias))
        return self


Estrategia = Literal["ida_vuelta", "dos_sencillos", "open_jaw", "stopover"]


class OpcionViaje(BaseModel):
    """Una forma de hacer el viaje con 1..n tiquetes (`vuelos`); `precio` es la suma."""

    estrategia: Estrategia
    vuelos: list[Vuelo] = Field(min_length=1)
    hub: str | None = None  # stopover
    regreso_desde: str | None = None  # el regreso sale de otra ciudad (open-jaw)
    advertencias: list[str] = []

    @model_validator(mode="after")
    def _advertencias_fijas(self):
        fijas = [w for v in self.vuelos for w in v.advertencias]
        if self.estrategia == "stopover":
            fijas = [*TIQUETES_SEPARADOS, *fijas]
        if self.regreso_desde and self.regreso_desde != (llega := self.vuelos[0].destino):
            tramo = f"De {llega} a {self.regreso_desde}"
            fijas.append(f"{tramo} vas por tu cuenta (tren, bus o vuelo): no está en el precio.")
        if self.estrategia == "dos_sencillos":
            fijas.append("Son dos tiquetes: un cambio o una cancelación en uno no mueve el otro.")
        self.advertencias = list(dict.fromkeys([*self.advertencias, *fijas]))
        return self

    @property
    def precio(self) -> Decimal:
        return sum((v.precio for v in self.vuelos), Decimal(0))
