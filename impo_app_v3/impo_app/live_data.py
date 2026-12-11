"""
Pegamento entre el motor (impo_engine) y la app: de una norma de IMPO, escrita por el usuario,
a las tablas que muestra la app. Sin Streamlit: es lo que se prueba.

Flujo: texto del usuario -> LawQuery -> descarga (con caché y búsqueda del año) -> extractor v2.2.5
-> tablas del grafo -> core.prepare_data (mismas comprobaciones que los datos precalculados).

Qué significa «verificado» en el modo en vivo: NO se consultó a IMPO por cada norma vecina (eso lo hace el
resolutor y tarda minutos). Un destino cuenta como verificado cuando la propia nota oficial lo enlaza
(ID_Y_URL_OFICIAL o ID_APRENDIDO_DE_ENLACE); los deducidos solo del texto quedan sin verificar.
"""
from __future__ import annotations

from typing import Callable, Iterable, Optional

import pandas as pd

import core
from impo_engine import extract_law
from impo_engine import live as impo_live
from impo_engine.graph import build_graph_tables

OFFICIAL_QUALITY = {"ID_Y_URL_OFICIAL", "ID_APRENDIDO_DE_ENLACE"}


class LiveError(Exception):
    """Algo salió mal al buscar o construir; `kind` permite a la interfaz decidir cómo mostrarlo."""

    def __init__(self, kind: str, message: str, tries: Optional[list] = None):
        super().__init__(message)
        self.kind, self.message, self.tries = kind, message, tries or []


def explain(result: impo_live.FetchResult) -> str:
    k = result.kind
    if k in ("ACCESO_NO_VALIDO", "NO_ENCONTRADA"):
        return "IMPO no entregó esa norma en formato JSON: puede no existir con ese número y año, o no estar disponible."
    if k == "IDENTIDAD_NO_COINCIDE":
        return f"IMPO devolvió otra norma ({result.error}). No se usa."
    if k == "RED":
        return (f"No se pudo conectar con IMPO desde este servidor ({result.error}). No depende de la norma buscada: "
                "el servidor de la app no logra hablar con IMPO en este momento. Probá de nuevo en unos minutos; si sigue, "
                "«Acerca de los datos» → «Diagnóstico» muestra en qué etapa se corta.")
    if k == "LIMITADO":
        return "IMPO pidió esperar (demasiados pedidos). Probá en unos minutos."
    return f"IMPO respondió algo inesperado ({result.error or k}). Probá más tarde."


def build_live_dataset(law: dict, route: str, number, year, fetched_at: Optional[str] = None,
                       from_cache: bool = False) -> dict:
    """De la norma (JSON de IMPO) a {'data','meta','pending'}. LiveError('SIN_RELACIONES') si no hay nada que mostrar."""
    res = extract_law(law, route, number, year)
    tables = build_graph_tables(res.candidates, law, res.ctx, None, include_unverified=True)
    if tables.evidence.empty:
        raise LiveError("SIN_RELACIONES",
                        "No se detectó ninguna relación de esta norma con otras (solo se leen las notas oficiales y "
                        "las citas del texto). Puede ser una norma sin modificaciones, derogaciones ni reglamentaciones.")

    evidence = tables.evidence.copy()
    evidence["target_verified"] = evidence["quality_status"].isin(OFFICIAL_QUALITY)
    data = core.prepare_data(tables.nodes, tables.edges, evidence)

    ctx = res.ctx
    quality = res.candidates["quality_status"].value_counts().to_dict()
    pending = tables.pending
    meta = {
        "route": ctx.route, "number": ctx.number, "year": ctx.year,
        "source_norm_id": ctx.source_norm_id, "label": core.norm_label(ctx.source_norm_id),
        "title": " ".join(str(law.get("nombreNorma") or "").split()), "url": ctx.source_url,
        "fetched_at": fetched_at, "from_cache": from_cache,
        "articles": len(law.get("articulos", [])), "candidates": len(res.candidates),
        "quality": quality, "pending_reasons": pending["motivo"].value_counts().to_dict() if len(pending) else {},
        "relations": len(evidence), "official": int(evidence["target_verified"].sum()),
    }
    return {"data": data, "meta": meta, "pending": pending}


def search_and_build(text: str, kind: Optional[str] = None, year_text: str = "", anchors: Iterable = (),
                     cache: Optional[impo_live.DiskCache] = None, get: Optional[Callable] = None,
                     refresh: bool = False) -> dict:
    """Todo el camino. Lanza LiveError con un mensaje listo para mostrar."""
    try:
        q = impo_live.parse_query(text, kind)
    except ValueError as exc:
        raise LiveError("CONSULTA_INVALIDA", str(exc)) from exc

    year = q.year
    if (year_text or "").strip():
        y = year_text.strip()
        if not (y.isdigit() and len(y) == 4 and 1830 <= int(y) <= 2100):
            raise LiveError("CONSULTA_INVALIDA", "El año debe tener 4 dígitos (por ejemplo 2008).")
        year = y

    try:
        outcome = impo_live.find_law(q.route, q.number, year, anchors, get=get, cache=cache, refresh=refresh)
    except ValueError as exc:                                  # decreto sin año
        raise LiveError("CONSULTA_INVALIDA", str(exc)) from exc

    result = outcome.result
    if not result.ok:
        if year is None and result.kind in impo_live.NOT_THERE:
            tried = ", ".join(str(t["year"]) for t in outcome.tries)
            raise LiveError(result.kind, f"No encontré la ley {q.number} en los años que probé ({tried}). "
                                         "Indicá el año y volvé a buscar.", outcome.tries)
        raise LiveError(result.kind, explain(result), outcome.tries)

    found_year = outcome.year if outcome.year is not None else year
    try:
        ds = build_live_dataset(result.law, q.route, q.number, found_year, result.fetched_at, result.from_cache)
    except LiveError as exc:
        exc.tries = outcome.tries
        raise
    ds["tries"] = outcome.tries
    return ds
