"""Tablas del grafo (nodos, aristas, evidencia, pendientes) a partir de los candidatos.

Generado por tools/port_notebook.py a partir de impoengine_grafo_v1_1.ipynb (celda 2).
No editar a mano: cambiar el notebook (o el script) y volver a generar; luego correr los tests.
"""
import io
import re
from datetime import datetime
from typing import NamedTuple

import pandas as pd

GRAPH_TYPES = ["DEROGA", "MODIFICA", "REGLAMENTA"]

EVIDENCE_COLUMNS = [
    "relationship_id", "source_id", "target_id", "relationship_type", "relationship_type_detail",
    "actor_article", "affected_article", "promulgation_date", "publication_date", "date_source", "target_verified",
    "quality_status", "review_flags", "evidence_text", "source_field", "detection_method", "validation_status",
]
NODE_COLUMNS = ["norm_id", "title", "year", "thematic_category", "is_active", "url"]
RESOLUTION_COLUMNS = [
    "target_norm_key", "target_norm_id", "target_title", "resolved_url", "target_resolution_status",
    "target_promulgation_date", "target_publication_date",
]


def parse_day(value):
    """'dd/mm/aaaa' o 'aaaa-mm-dd' -> date. None si no se puede."""
    if value is None or pd.isna(value):
        return None
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(value).strip(), fmt).date()
        except ValueError:
            pass
    return None


def year_of(norm_id):
    return int(str(norm_id).rsplit("-", 1)[1])


def norm_url(url):
    """URL de la norma (sin artículo ni ?json=true)."""
    m = re.match(r"(https?://[^/]+/bases/[^/?#]+/[^/?#]+)", str(url))
    return m.group(1) if m else None


class GraphTables(NamedTuple):
    nodes: pd.DataFrame
    edges: pd.DataFrame
    evidence: pd.DataFrame
    pending: pd.DataFrame


def empty_tables():
    """Tablas vacías con sus columnas y tipos (norma sin relaciones operativas)."""
    nodes = pd.DataFrame(columns=NODE_COLUMNS).astype({"year": "Int32", "is_active": "boolean"})
    nodes["thematic_category"] = pd.Categorical(nodes["thematic_category"], categories=pd.Index([], dtype="string"))
    edges = pd.DataFrame(columns=["source_id", "target_id", "relationship_type", "promulgation_date"])
    edges["relationship_type"] = pd.Categorical(edges["relationship_type"], categories=GRAPH_TYPES)
    return GraphTables(nodes, edges, pd.DataFrame(columns=EVIDENCE_COLUMNS), pd.DataFrame(columns=["motivo"]))


def build_graph_tables(candidates, law, ctx, resolution=None, include_unverified=False):
    """Candidatos consolidados -> nodos, aristas, evidencia y pendientes (contrato de fuentes.json).

    `resolution`: salida del resolutor (target_resolution_v1) o None. Sin resolutor ningún destino queda
    verificado: solo entran las relaciones con enlace oficial de IMPO, salvo `include_unverified=True`, que
    también deja pasar (marcadas target_verified=False) las que solo tienen identificador deducido del texto.
    Una norma sin relaciones operativas devuelve tablas vacías con sus columnas.
    """
    if candidates is None or len(candidates) == 0:
        return empty_tables()

    # Mismas entradas que el notebook: todo texto, NaN para lo que falta (lectura de un CSV).
    edges = pd.read_csv(io.StringIO(candidates.to_csv(index=False)), dtype=str)


    source_date = parse_day(law.get("fechaPromulgacion"))
    source_pub = parse_day(law.get("fechaPublicacion"))

    if resolution is None:
        resolution = pd.DataFrame(columns=RESOLUTION_COLUMNS)
    res = resolution.set_index("target_norm_key")


    def res_value(key, column):
        if key in res.index and column in res.columns:
            value = res.at[key, column]
            return None if pd.isna(value) else value
        return None


    operative = edges[
        edges["graph_relationship_type"].isin(GRAPH_TYPES)
        & (edges["direction_status"] != "INTERNA")
    ]

    rows, pending = [], []

    for _, r in operative.iterrows():

        key = r["target_norm_key"]
        other = r["target_norm_id"]
        verified = res_value(key, "target_resolution_status") == "CONFIRMADA"
        reverse = r["direction_status"] == "DESTINO_A_ORIGEN"

        reason = None

        if pd.isna(other):
            reason = "DESTINO_SIN_IDENTIFICADOR"
        elif r["quality_status"] == "REVISAR_CONFLICTO":
            reason = "CONFLICTO_A_REVISAR"
        elif reverse and year_of(other) < year_of(ctx.source_norm_id):
            reason = "DIRECCION_IMPOSIBLE (¿candidatos de una versión anterior a v2.2.5?)"
        elif not include_unverified and not verified and pd.isna(r["target_url"]):
            reason = "DESTINO_SIN_VERIFICAR_NI_ENLACE_OFICIAL"

        if reason:
            pending.append({**r.to_dict(), "motivo": reason})
            continue

        if reverse:
            date = parse_day(res_value(key, "target_promulgation_date"))
            date_source = "IMPO_JSON" if date else None
            if not date:
                date = parse_day(r["target_date"])
                date_source = "FECHA_EN_NOTA" if date else None
            published = parse_day(res_value(key, "target_publication_date"))
        else:
            date, date_source, published = source_date, "IMPO_JSON", source_pub

        rows.append({
            "relationship_id": r["relationship_id"],
            "source_id": other if reverse else ctx.source_norm_id,
            "target_id": ctx.source_norm_id if reverse else other,
            "relationship_type": r["graph_relationship_type"],
            "relationship_type_detail": r["relationship_type"],
            "actor_article": r["target_article"] if reverse else r["source_article"],
            "affected_article": r["source_article"] if reverse else r["target_article"],
            "promulgation_date": date,
            "publication_date": published,
            "date_source": date_source,
            "target_verified": verified,
            "quality_status": r["quality_status"],
            "review_flags": r["review_flags"],
            "evidence_text": r["evidence_text"],
            "source_field": r["source_field"],
            "detection_method": r["detection_method"],
            "validation_status": r["validation_status"],
        })

    df_evidence = pd.DataFrame(rows, columns=EVIDENCE_COLUMNS)
    # Con columnas explícitas: si no hay pendientes el CSV igual trae encabezado.
    df_pending = pd.DataFrame(pending, columns=list(edges.columns) + ["motivo"])

    df_edges = (
        df_evidence[["source_id", "target_id", "relationship_type", "promulgation_date"]]
        .drop_duplicates()
        .sort_values(["source_id", "target_id", "relationship_type"])
        .reset_index(drop=True)
    )

    df_edges["relationship_type"] = pd.Categorical(df_edges["relationship_type"], categories=GRAPH_TYPES)

    # ---------------- Nodos ----------------
    by_id = {}

    for key, row in res.iterrows():
        if pd.notna(row.get("target_norm_id")):
            by_id[row["target_norm_id"]] = row

    official_url = (
        edges.dropna(subset=["target_url", "target_norm_id"])
        .groupby("target_norm_id")["target_url"].first()
    )

    nodes = []

    for norm_id in sorted(set(df_edges["source_id"]) | set(df_edges["target_id"])):

        if norm_id == ctx.source_norm_id:
            title, url = law.get("nombreNorma"), ctx.source_url
        else:
            info = by_id.get(norm_id)
            title = info.get("target_title") if info is not None else None
            url = info.get("resolved_url") if info is not None else None
            if url is None or pd.isna(url):
                url = official_url.get(norm_id)
            url = norm_url(url) if url is not None else None

        title = " ".join(str(title).split()) if title is not None and pd.notna(title) else None

        nodes.append({
            "norm_id": norm_id, "title": title, "year": year_of(norm_id),
            "thematic_category": None, "is_active": None, "url": url,
        })

    df_nodes = pd.DataFrame(nodes, columns=NODE_COLUMNS).astype({"year": "Int32", "is_active": "boolean"})
    # Categoría tipada aunque no tenga valores. Sin categorías explícitas el tipo
    # Parquet dependía de las versiones (en Colab salió "null"; en otras, "double").
    df_nodes["thematic_category"] = pd.Categorical(
        df_nodes["thematic_category"], categories=pd.Index([], dtype="string")
    )


    return GraphTables(df_nodes, df_edges, df_evidence, df_pending)
