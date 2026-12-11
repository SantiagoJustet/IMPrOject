"""Contexto de la norma de origen (lo que en el notebook eran variables globales)."""
from __future__ import annotations

from dataclasses import dataclass

from .rules import PREFIX_TO_TYPE
from .text import BASE_IMPO, ROUTE_PREFIX


@dataclass(frozen=True)
class LawContext:
    """Norma que se procesa: ruta de IMPO (leyes, decretos, decretos-ley, codigo-penal…), número y año.

    En el notebook el prefijo del origen estaba fijo en LEYES; aquí sale de la ruta, para poder procesar
    decretos, decretos-ley y códigos. Para una ley el resultado es idéntico al del notebook.
    """

    route: str
    number: str
    year: str
    base: str = BASE_IMPO

    def __post_init__(self):
        object.__setattr__(self, "number", str(self.number))
        object.__setattr__(self, "year", str(self.year))

    @property
    def prefix(self) -> str:
        return ROUTE_PREFIX.get(self.route, self.route.upper())

    @property
    def source_norm_id(self) -> str:
        return f"{self.prefix}-{self.number}-{self.year}"

    @property
    def source_key(self) -> str:
        return f"{self.number}-{self.year}"

    @property
    def source_url(self) -> str:
        return f"{self.base}/bases/{self.route}/{self.number}-{self.year}"

    @property
    def norm_type(self) -> str:
        return PREFIX_TO_TYPE.get(self.prefix, self.prefix)

    @property
    def norm_number(self) -> str:
        return self.number

    @property
    def norm_year(self) -> str:
        return self.year
