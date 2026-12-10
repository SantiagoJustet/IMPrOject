"""
IMPO — capa de datos de la app (sin Streamlit, sin dependencias de interfaz).

Lee los artefactos que produce el grafo (impoengine_grafo_v1_1.ipynb):
    nodes_metadata, edges_relationships, edges_evidence, node_metrics

Principios (heredados del proyecto):
  * Todo lo que se muestra son relaciones CANDIDATAS: nadie las validó jurídicamente.
  * El grafo registra ACTOS (quién modificó / derogó / reglamentó a quién), no vigencia.
  * Una arista DEROGA o MODIFICA significa "afecta algún artículo", no la norma entera.
"""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path

import networkx as nx
import pandas as pd

GRAPH_TYPES = ["DEROGA", "MODIFICA", "REGLAMENTA"]

REQUIRED = {
    "nodes_metadata": ["norm_id", "title", "year", "url"],
    "edges_relationships": ["source_id", "target_id", "relationship_type", "promulgation_date"],
    "edges_evidence": [
        "relationship_id", "source_id", "target_id", "relationship_type",
        "relationship_type_detail", "actor_article", "affected_article",
        "promulgation_date", "target_verified", "evidence_text", "review_flags",
    ],
}

# ----------------------------------------------------------------------------
# Etiquetas legibles
# ----------------------------------------------------------------------------

_CODE_NAMES = {
    "CODIGO-PENAL": "Código Penal",
    "CODIGO-CIVIL": "Código Civil",
    "CODIGO-COMERCIO": "Código de Comercio",
    "CODIGO-RURAL": "Código Rural",
    "CODIGO-GENERAL-PROCESO": "Código General del Proceso",
    "CODIGO-NINEZ-ADOLESCENCIA": "Código de la Niñez y la Adolescencia",
    "CODIGO-PROCESO-PENAL-2017": "Código del Proceso Penal (2017)",
}

_SPECIAL = {"TOCAF2012": "TOCAF", "TODGI1996": "T.O. DGI 1996"}


def _thousands(number: str) -> str:
    try:
        return f"{int(number):,}".replace(",", ".")
    except ValueError:
        return str(number)


def split_norm_id(norm_id: str) -> tuple[str, str, str]:
    """'LEYES-18437-2008' -> ('LEYES', '18437', '2008')."""
    prefix, number, year = str(norm_id).rsplit("-", 2)
    return prefix, number, year


def norm_label(norm_id: str) -> str:
    """Etiqueta corta y legible a partir del identificador (no del título de IMPO).

    El título que da IMPO para un código es su leyenda de aprobación
    ('APROBADO POR LEY N° 9.155'), no su nombre; por eso se deriva del id.
    """
    try:
        prefix, number, year = split_norm_id(norm_id)
    except ValueError:
        return str(norm_id)

    if prefix == "LEYES":
        return f"Ley {_thousands(number)}/{year}"
    if prefix == "DECRETOS":
        return f"Decreto {number}/{year}"
    if prefix == "DECRETOS-LEYES":
        return f"Decreto-Ley {_thousands(number)}/{year}"
    if prefix == "RESOLUCIONES":
        return f"Resolución {number}/{year}"
    if prefix in _CODE_NAMES:
        return f"{_CODE_NAMES[prefix]} (Ley {_thousands(number)}/{year})"
    if prefix in _SPECIAL:
        return f"{_SPECIAL[prefix]} ({number}/{year})"
    return f"{prefix.title()} {number}/{year}"


def family(norm_id: str) -> str:
    """Familia para colorear: Ley, Decreto, Decreto-Ley, Código, Otra."""
    prefix = str(norm_id).rsplit("-", 2)[0]
    if prefix == "LEYES":
        return "Ley"
    if prefix == "DECRETOS":
        return "Decreto"
    if prefix == "DECRETOS-LEYES":
        return "Decreto-Ley"
    if prefix.startswith("CODIGO"):
        return "Código"
    return "Otra"


def article_sort_key(value) -> tuple:
    """'35-BIS' después de '35'; no numéricos al final."""
    m = re.match(r"(\d+)(?:-(.*))?$", str(value))
    if m:
        return (0, int(m.group(1)), m.group(2) or "")
    return (1, 0, str(value))


def sorted_articles(values) -> list[str]:
    return sorted({str(v) for v in values if pd.notna(v)}, key=article_sort_key)


# ----------------------------------------------------------------------------
# Carga
# ----------------------------------------------------------------------------

def _read(data_dir: Path, name: str) -> pd.DataFrame | None:
    parquet, csv = data_dir / f"{name}.parquet", data_dir / f"{name}.csv"
    if parquet.exists():
        return pd.read_parquet(parquet)
    if csv.exists():
        return pd.read_csv(csv, dtype=str)
    return None


def _check_columns(frame: pd.DataFrame, name: str) -> None:
    missing = [c for c in REQUIRED[name] if c not in frame.columns]
    if missing:
        raise ValueError(f"{name}: faltan columnas {missing}")


def compute_metrics(nodes: pd.DataFrame, edges: pd.DataFrame, evidence: pd.DataFrame) -> pd.DataFrame:
    """Mismo cálculo que la celda 4 del grafo v1.1 (respaldo si no hay node_metrics)."""
    G = nx.DiGraph()
    G.add_nodes_from(nodes["norm_id"])
    G.add_edges_from(zip(edges["source_id"], edges["target_id"]))
    pagerank = nx.pagerank(G, alpha=0.85) if G.number_of_edges() else {n: 1 / max(len(G), 1) for n in G}

    received = (
        edges.assign(tipo=edges["relationship_type"].astype(str))
        .groupby(["target_id", "tipo"])["source_id"].nunique()
        .unstack(fill_value=0)
        .reindex(columns=GRAPH_TYPES, fill_value=0)
        .rename(columns={"MODIFICA": "modifica_recibidas", "DEROGA": "deroga_recibidas",
                         "REGLAMENTA": "reglamenta_recibidas"})
    )
    affected = (
        evidence.groupby("target_id")["affected_article"].nunique().rename("articulos_afectados_recibidos")
    )
    metrics = pd.DataFrame({
        "norm_id": list(G.nodes),
        "in_degree": [G.in_degree(n) for n in G.nodes],
        "out_degree": [G.out_degree(n) for n in G.nodes],
        "pagerank": [pagerank[n] for n in G.nodes],
    })
    metrics = (metrics.merge(received, left_on="norm_id", right_index=True, how="left")
                      .merge(affected, left_on="norm_id", right_index=True, how="left"))
    counts = ["in_degree", "out_degree", "modifica_recibidas", "deroga_recibidas",
              "reglamenta_recibidas", "articulos_afectados_recibidos"]
    metrics[counts] = metrics[counts].fillna(0).astype(int)
    metrics["pagerank_rank"] = metrics["pagerank"].rank(ascending=False, method="min").astype(int)
    return metrics.sort_values("pagerank_rank").reset_index(drop=True)


def prepare_data(nodes: pd.DataFrame, edges: pd.DataFrame, evidence: pd.DataFrame,
                 metrics: pd.DataFrame | None = None) -> dict[str, pd.DataFrame]:
    """Tipa y valida las tablas del grafo. Lo usan la carga desde archivos y el modo en vivo.

    Devuelve {'nodes','edges','evidence','metrics'}; si no hay `metrics` las calcula.
    """
    for name, frame in (("nodes_metadata", nodes), ("edges_relationships", edges), ("edges_evidence", evidence)):
        _check_columns(frame, name)

    nodes, edges, evidence = nodes.copy(), edges.copy(), evidence.copy()

    nodes["year"] = pd.to_numeric(nodes["year"]).astype(int)
    nodes["title"] = nodes["title"].fillna("").map(lambda t: " ".join(str(t).split()))
    nodes["label"] = nodes["norm_id"].map(norm_label)
    nodes["family"] = nodes["norm_id"].map(family)

    edges["relationship_type"] = edges["relationship_type"].astype(str)
    edges["promulgation_date"] = pd.to_datetime(edges["promulgation_date"], errors="coerce")

    evidence["promulgation_date"] = pd.to_datetime(evidence["promulgation_date"], errors="coerce")
    if "publication_date" in evidence.columns:
        evidence["publication_date"] = pd.to_datetime(evidence["publication_date"], errors="coerce")
    evidence["target_verified"] = evidence["target_verified"].astype(str).str.lower().eq("true")
    for col in ("actor_article", "affected_article"):
        evidence[col] = evidence[col].where(evidence[col].notna(), None)

    unknown = (set(edges["source_id"]) | set(edges["target_id"])) - set(nodes["norm_id"])
    if unknown:
        raise ValueError(f"Aristas con nodos inexistentes: {sorted(unknown)[:5]}")

    if metrics is None:
        metrics = compute_metrics(nodes, edges, evidence)
    metrics = metrics.copy()
    for col in metrics.columns:
        if col != "norm_id":
            metrics[col] = pd.to_numeric(metrics[col])

    return {"nodes": nodes, "edges": edges, "evidence": evidence, "metrics": metrics}


def load_data(data_dir) -> dict[str, pd.DataFrame]:
    """Lee `data_dir` (parquet o csv) y devuelve {'nodes','edges','evidence','metrics'} ya tipados y validados."""
    data_dir = Path(data_dir)
    frames = {}
    for key in ("nodes_metadata", "edges_relationships", "edges_evidence"):
        frame = _read(data_dir, key)
        if frame is None:
            raise FileNotFoundError(f"No se encontró {key}.parquet ni {key}.csv en {data_dir}")
        frames[key] = frame
    return prepare_data(frames["nodes_metadata"], frames["edges_relationships"], frames["edges_evidence"],
                        _read(data_dir, "node_metrics"))


# ----------------------------------------------------------------------------
# Filtros y grafo
# ----------------------------------------------------------------------------

def filter_evidence(evidence: pd.DataFrame, types=None, years=None, verified_only=False) -> pd.DataFrame:
    """Filtra por tipo de relación, años de promulgación del acto y verificación del destino."""
    out = evidence
    if types is not None:
        out = out[out["relationship_type"].isin(types)]
    if years is not None:
        lo, hi = years
        year = out["promulgation_date"].dt.year
        out = out[year.between(lo, hi) | year.isna()]
    if verified_only:
        out = out[out["target_verified"]]
    return out


def edges_from_evidence(evidence: pd.DataFrame) -> pd.DataFrame:
    """Una fila por (origen, destino, tipo) con el número de relaciones y de artículos afectados."""
    if evidence.empty:
        return pd.DataFrame(columns=["source_id", "target_id", "relationship_type",
                                     "relaciones", "articulos_afectados", "promulgation_date"])
    return (
        evidence.groupby(["source_id", "target_id", "relationship_type"], as_index=False)
        .agg(relaciones=("relationship_id", "size"),
             articulos_afectados=("affected_article", "nunique"),
             promulgation_date=("promulgation_date", "min"))
    )


def build_graph(nodes: pd.DataFrame, edge_rows: pd.DataFrame) -> nx.MultiDiGraph:
    """Grafo con solo los nodos que tienen alguna arista en `edge_rows`."""
    G = nx.MultiDiGraph()
    used = set(edge_rows["source_id"]) | set(edge_rows["target_id"])
    info = nodes.set_index("norm_id")
    for norm_id in sorted(used):
        row = info.loc[norm_id]
        G.add_node(norm_id, label=row["label"], title=row["title"], year=int(row["year"]),
                   family=row["family"], url=row["url"])
    for _, r in edge_rows.iterrows():
        G.add_edge(r["source_id"], r["target_id"], key=r["relationship_type"],
                   relationship_type=r["relationship_type"],
                   relaciones=int(r["relaciones"]) if "relaciones" in r else 1,
                   articulos=int(r["articulos_afectados"]) if "articulos_afectados" in r else 0)
    return G


def ego_subgraph(G: nx.MultiDiGraph, norm_id: str) -> nx.MultiDiGraph:
    """La norma y sus vecinas directas (en ambos sentidos)."""
    if norm_id not in G:
        return G.subgraph([]).copy()
    keep = {norm_id} | set(G.successors(norm_id)) | set(G.predecessors(norm_id))
    return G.subgraph(keep).copy()


# ----------------------------------------------------------------------------
# Efecto dominó
# ----------------------------------------------------------------------------

def regulated_articles(evidence: pd.DataFrame, norm_id: str) -> list[str]:
    """Artículos de `norm_id` que alguna norma reglamenta (REGLAMENTA con ese destino)."""
    reg = evidence[(evidence["relationship_type"] == "REGLAMENTA") & (evidence["target_id"] == norm_id)]
    return sorted_articles(reg["affected_article"])


def domino(evidence: pd.DataFrame, norm_id: str, repealed_articles=None, max_depth: int = 5) -> dict:
    """Simula, como HIPÓTESIS, que se deroga `norm_id` (o solo `repealed_articles`).

    Devuelve las normas que la REGLAMENTAN y quedarían sin su base, con tres grados:
      TOTAL           todo lo que reglamenta de esa norma está dentro de lo derogado
      PARCIAL         solo una parte
      NO_DETERMINABLE reglamenta la norma sin indicar artículos (no se puede acotar)
    Luego sigue la cadena: normas que reglamentan a las anteriores (nivel 2, 3...).

    Alcance: solo cuenta la relación REGLAMENTA registrada en los datos. No evalúa
    derogaciones tácitas, jurisprudencia ni normas que no estén en el grafo.
    """
    reg = evidence[(evidence["relationship_type"] == "REGLAMENTA") & (evidence["target_id"] == norm_id)]
    whole = repealed_articles is None
    repealed = set() if whole else {str(a) for a in repealed_articles}

    rows = []
    for source, group in reg.groupby("source_id"):
        arts = set(group["affected_article"].dropna().astype(str))
        general = bool(group["affected_article"].isna().any())
        if whole:
            degree, hit = "TOTAL", arts
        elif general and not arts:
            degree, hit = "NO_DETERMINABLE", set()
        else:
            hit = arts & repealed
            if not hit:
                continue
            degree = "TOTAL" if (hit == arts and not general) else "PARCIAL"
        rows.append({
            "nivel": 1,
            "norma": source,
            "grado": degree,
            "articulos_que_reglamenta": ", ".join(sorted(arts, key=article_sort_key)) or "(sin artículo)",
            "articulos_derogados_que_reglamenta": ", ".join(sorted(hit, key=article_sort_key)) or "—",
            "fecha": group["promulgation_date"].min(),
        })

    # Cadena: quién reglamenta a las normas que quedaron afectadas
    seen = {norm_id} | {r["norma"] for r in rows}
    frontier = [r["norma"] for r in rows if r["grado"] != "NO_DETERMINABLE"]
    level = 1
    while frontier and level < max_depth:
        level += 1
        nxt = []
        sub = evidence[(evidence["relationship_type"] == "REGLAMENTA") & (evidence["target_id"].isin(frontier))]
        for (source, target), group in sub.groupby(["source_id", "target_id"]):
            if source in seen:
                continue
            seen.add(source)
            nxt.append(source)
            rows.append({
                "nivel": level, "norma": source, "grado": "CADENA",
                "articulos_que_reglamenta": f"reglamenta a {target}",
                "articulos_derogados_que_reglamenta": "—",
                "fecha": group["promulgation_date"].min(),
            })
        frontier = nxt

    table = pd.DataFrame(rows, columns=["nivel", "norma", "grado", "articulos_que_reglamenta",
                                        "articulos_derogados_que_reglamenta", "fecha"])
    if not table.empty:
        order = {"TOTAL": 0, "PARCIAL": 1, "NO_DETERMINABLE": 2, "CADENA": 3}
        table = (table.assign(_o=table["grado"].map(order))
                      .sort_values(["nivel", "_o", "fecha", "norma"]).drop(columns="_o")
                      .reset_index(drop=True))
    return {
        "norm_id": norm_id,
        "scope": "norma completa" if whole else f"artículos {', '.join(sorted(repealed, key=article_sort_key))}",
        "table": table,
        "n_total": int((table["grado"] == "TOTAL").sum()) if not table.empty else 0,
        "n_partial": int((table["grado"] == "PARCIAL").sum()) if not table.empty else 0,
        "n_undetermined": int((table["grado"] == "NO_DETERMINABLE").sum()) if not table.empty else 0,
        "n_chain": int((table["grado"] == "CADENA").sum()) if not table.empty else 0,
    }


# ----------------------------------------------------------------------------
# Resúmenes y búsqueda
# ----------------------------------------------------------------------------

def top_affected(evidence: pd.DataFrame, nodes: pd.DataFrame, n: int = 10) -> pd.DataFrame:
    """Normas más afectadas: artículos distintos que otras normas modifican o derogan."""
    sub = evidence[evidence["relationship_type"].isin(["MODIFICA", "DEROGA"])]
    if sub.empty:
        return pd.DataFrame(columns=["norm_id", "norma", "articulos_afectados", "normas_que_actuan"])
    out = (sub.groupby("target_id")
              .agg(articulos_afectados=("affected_article", "nunique"),
                   normas_que_actuan=("source_id", "nunique"))
              .sort_values(["articulos_afectados", "normas_que_actuan"], ascending=False)
              .head(n).reset_index().rename(columns={"target_id": "norm_id"}))
    out["norma"] = out["norm_id"].map(nodes.set_index("norm_id")["label"])
    return out


def activity_by_year(evidence: pd.DataFrame) -> pd.DataFrame:
    """Relaciones por año de promulgación del acto y tipo."""
    sub = evidence.dropna(subset=["promulgation_date"])
    if sub.empty:
        return pd.DataFrame(columns=["anio", "relationship_type", "relaciones"])
    return (sub.assign(anio=sub["promulgation_date"].dt.year)
               .groupby(["anio", "relationship_type"], as_index=False)
               .agg(relaciones=("relationship_id", "size")))


def _fold(text) -> str:
    text = unicodedata.normalize("NFKD", str(text or "").lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def search_evidence(evidence: pd.DataFrame, nodes: pd.DataFrame, query: str, limit: int = 100) -> pd.DataFrame:
    """Búsqueda léxica (todas las palabras) en el texto de la evidencia y en los nombres de las normas.

    NO es todavía la búsqueda híbrida del informe (BM25 + vectores): solo busca en los
    fragmentos de las notas que sustentan cada relación.
    """
    terms = [t for t in re.findall(r"\w+", _fold(query)) if len(t) > 1]
    if not terms:
        return evidence.head(0)
    names = nodes.set_index("norm_id")
    src = evidence["source_id"].map(names["label"]).fillna("") + " " + evidence["source_id"].map(names["title"]).fillna("")
    dst = evidence["target_id"].map(names["label"]).fillna("") + " " + evidence["target_id"].map(names["title"]).fillna("")
    haystack = (evidence["evidence_text"].fillna("") + " " + src + " " + dst + " "
                + evidence["affected_article"].fillna("") + " " + evidence["relationship_type_detail"].fillna("")).map(_fold)
    score = sum(haystack.str.contains(re.escape(t), regex=True).astype(int) for t in terms)
    hit = evidence[score == len(terms)].copy()
    hit["coincidencias"] = sum(haystack[hit.index].str.count(re.escape(t)) for t in terms)
    return hit.sort_values("coincidencias", ascending=False).head(limit)


def kpis(nodes: pd.DataFrame, edge_rows: pd.DataFrame, evidence: pd.DataFrame) -> dict:
    return {
        "normas": int(len(set(edge_rows["source_id"]) | set(edge_rows["target_id"]))),
        "aristas": int(len(edge_rows)),
        "relaciones": int(len(evidence)),
        "articulos_afectados": int(evidence["affected_article"].nunique()),
        "sin_verificar": int((~evidence["target_verified"]).sum()),
    }


# ----------------------------------------------------------------------------
# Diagnóstico de conexión con IMPO
# ----------------------------------------------------------------------------

PROBE_URL = "https://www.impo.com.uy/bases/leyes/19889-2020?json=true"


def probe_impo(url: str = PROBE_URL, timeout: float = 20.0, get=None) -> dict:
    """¿Responde IMPO desde ESTE servidor? Una sola descarga; no guarda nada.

    Sirve para decidir si buscar una ley cualquiera «en vivo» es viable desde Streamlit Cloud.
    Por defecto pide la Ley 19.889 (URL ya verificada en Colab: JSON de 476 artículos).
    `get` permite inyectar un sustituto de `requests.get` en las pruebas.
    """
    import json
    import time

    if get is None:
        import requests
        get = requests.get

    out = {"url": url, "ok": False, "http_status": None, "seconds": None, "bytes": 0,
           "content_type": "", "is_json": False, "articles": None, "error": ""}
    started = time.time()
    try:
        response = get(url, timeout=timeout, headers={"User-Agent": "impo-grafo-diagnostico/1.0"})
        out["seconds"] = round(time.time() - started, 2)
        out["http_status"] = response.status_code
        out["bytes"] = len(response.content)
        out["content_type"] = response.headers.get("Content-Type", "")
        try:
            # IMPO sirve ISO-8859-1 y a veces deja tabulaciones literales: latin-1 nunca falla y strict=False las admite
            data = json.loads(response.content.decode("latin-1"), strict=False)
        except ValueError:
            out["error"] = "La respuesta no es JSON (¿página de acceso, bloqueo o error?)"
        else:
            out["is_json"] = isinstance(data, dict) and isinstance(data.get("articulos"), list)
            if out["is_json"]:
                out["articles"] = len(data["articulos"])
            else:
                out["error"] = "Es JSON pero no tiene la forma de una norma de IMPO"
        out["ok"] = out["http_status"] == 200 and out["is_json"]
    except Exception as exc:  # sin red, DNS, tiempo agotado, etc.
        out["seconds"] = round(time.time() - started, 2)
        out["error"] = f"{type(exc).__name__}: {str(exc)[:150]}"
    return out
