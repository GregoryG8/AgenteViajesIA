from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, model_validator

Cabina = Literal["economy", "premium-economy", "business", "first"]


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


class SolicitudMatriz(BaseModel):
    origenes: list[str] = Field(min_length=1)
    destinos: list[str] = Field(min_length=1)
    fecha_desde: date
    fecha_hasta: date
    dias_min: int = Field(ge=1)
    dias_max: int = Field(ge=1)
    max_consultas: int = Field(60, ge=1)
    top: int = Field(5, ge=1)
    adultos: int = Field(1, ge=1, le=9)
    cabina: Cabina = "economy"
    maletas_bodega: int = Field(0, ge=0, le=2)
    moneda: str = "COP"

    @model_validator(mode="after")
    def _rangos(self):
        if self.fecha_hasta < self.fecha_desde:
            raise ValueError("fecha_hasta es anterior a fecha_desde")
        if self.dias_max < self.dias_min:
            raise ValueError("dias_max es menor que dias_min")
        return self

    def consulta(self, origen: str, destino: str, ida: date, regreso: date) -> ConsultaVuelo:
        return ConsultaVuelo(origen=origen, destino=destino, fecha_ida=ida, fecha_regreso=regreso,
                             adultos=self.adultos, cabina=self.cabina,
                             maletas_bodega=self.maletas_bodega, moneda=self.moneda)
