"""impo_engine — extractor de relaciones normativas de IMPO como módulo reutilizable.

Es el extractor v2.2.5 (notebook) sin cambios de lógica; ver tools/port_notebook.py.
Principios: lo detectado son CANDIDATOS (no validados); no se inventan destinos, años ni URLs.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from .consolidate import consolidate
from .context import LawContext
from .extract import Extractor

__all__ = ["LawContext", "ExtractionResult", "extract_law"]


@dataclass
class ExtractionResult:
    ctx: LawContext
    candidates: pd.DataFrame          # equivale a edges_candidates_v22.csv
    aliases: pd.DataFrame             # normas con más de un identificador unificado
    article_info: pd.DataFrame        # qué trae el JSON por artículo
    raw_candidates: int = 0           # candidatos antes de consolidar
    log: list = field(default_factory=list)


def extract_law(law: dict, route: str, number, year, log=None) -> ExtractionResult:
    """Extrae y consolida los candidatos de UNA norma a partir de su JSON de IMPO.

    `law` es el JSON completo (`...?json=true`); `route` la ruta de IMPO ('leyes', 'decretos', …).
    No hace pedidos de red. Una norma sin citas devuelve DataFrames vacíos (no falla).
    """
    if not isinstance(law, dict) or not isinstance(law.get("articulos"), list):
        raise ValueError("El JSON no tiene la forma de una norma de IMPO (falta 'articulos').")

    messages: list = []
    sink = log if log is not None else (lambda *a, **k: messages.append(" ".join(str(x) for x in a)))

    ctx = LawContext(route=route, number=str(number), year=str(year))
    extractor = Extractor(ctx)
    article_info, _fields_seen = extractor.run(law["articulos"])
    info = pd.DataFrame(article_info.values())

    if not extractor.rows:
        return ExtractionResult(ctx, pd.DataFrame(), pd.DataFrame(), info, 0, messages)

    candidates, aliases = consolidate(extractor.rows, ctx, law, log=sink)
    return ExtractionResult(ctx, candidates, aliases, info, len(extractor.rows), messages)
