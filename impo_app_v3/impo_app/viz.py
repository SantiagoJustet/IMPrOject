"""Gráficos de la app: grafo interactivo (PyVis) y figuras Plotly."""
from __future__ import annotations

import json
import math
import re

import networkx as nx
import pandas as pd

FAMILY_COLORS = {
    "Ley": "#2f6fb3",
    "Decreto": "#e08a1e",
    "Decreto-Ley": "#8a5cc2",
    "Código": "#2e9e6b",
    "Otra": "#8c8c8c",
}
EDGE_COLORS = {"DEROGA": "#d64545", "MODIFICA": "#7b8794", "REGLAMENTA": "#12a4a4"}

_OPTIONS = {
    "nodes": {"shape": "dot", "borderWidth": 1, "font": {"size": 13, "face": "sans-serif", "color": "#222", "strokeWidth": 4, "strokeColor": "#ffffff"}},
    "edges": {"arrows": {"to": {"enabled": True, "scaleFactor": 0.6}}, "smooth": {"enabled": True, "type": "continuous"}},
    "physics": {
        "solver": "forceAtlas2Based",
        "forceAtlas2Based": {"gravitationalConstant": -70, "springLength": 130, "springConstant": 0.05, "avoidOverlap": 0.6},
        "stabilization": {"enabled": True, "iterations": 300, "updateInterval": 50},
    },
    "interaction": {"hover": True, "tooltipDelay": 80, "navigationButtons": True, "keyboard": False, "multiselect": False},
}


def node_size(pagerank: float, pagerank_max: float) -> float:
    """Área proporcional al PageRank (radio ∝ √PageRank) con un mínimo legible."""
    if pagerank_max <= 0:
        return 12.0
    return 10.0 + 40.0 * math.sqrt(max(pagerank, 0.0) / pagerank_max)


def _clean(text) -> str:
    """Quita < y > (y saltos raros) del texto que viene de IMPO antes de ponerlo en el HTML."""
    return re.sub(r"[<>]", "", " ".join(str(text or "").split()))


def network_html(G: nx.MultiDiGraph, metrics: pd.DataFrame, focus: str | None = None, height: int = 680) -> str:
    """HTML autocontenido (JS incluido: no depende de un CDN) con el grafo interactivo."""
    from pyvis.network import Network

    m = metrics.set_index("norm_id")
    pr_max = float(m["pagerank"].max()) if len(m) else 1.0
    small = G.number_of_nodes() <= 25
    top_labels = set(m.loc[[n for n in G.nodes if n in m.index], "pagerank"].nlargest(10).index) if len(m) else set()

    net = Network(height=f"{height}px", width="100%", directed=True, bgcolor="#ffffff",
                  font_color="#222222", cdn_resources="in_line")

    for node, a in G.nodes(data=True):
        row = m.loc[node] if node in m.index else None
        pr = float(row["pagerank"]) if row is not None else 0.0
        tip = [_clean(a["label"]), _clean(a["title"])[:140], f"Año {a['year']}"]
        if row is not None:
            tip.append(f"PageRank {pr:.3f} · entra {int(row['in_degree'])} · sale {int(row['out_degree'])}")
        show = small or node == focus or node in top_labels
        net.add_node(
            node,
            label=_clean(a["label"]) if show else " ",
            title="\n".join(t for t in tip if t),
            size=node_size(pr, pr_max),
            color={"background": FAMILY_COLORS.get(a["family"], "#8c8c8c"),
                   "border": "#111111" if node == focus else "#ffffff"},
            borderWidth=4 if node == focus else 1,
        )

    seen: dict[tuple, int] = {}
    for u, v, key, a in G.edges(keys=True, data=True):
        idx = seen.get((u, v), 0)
        seen[(u, v)] = idx + 1
        arts = a.get("articulos", 0)
        net.add_edge(
            u, v,
            color=EDGE_COLORS.get(a["relationship_type"], "#999999"),
            width=1.0 + math.log1p(a.get("relaciones", 1)),
            title=f"{a['relationship_type']}: {a.get('relaciones', 1)} relación(es), {arts} artículo(s) afectado(s)",
            smooth={"enabled": True, "type": "curvedCW", "roundness": 0.18 * idx} if idx else {"enabled": True, "type": "continuous"},
        )

    net.set_options(json.dumps(_OPTIONS))
    html = net.generate_html(notebook=False)
    # PyVis enlaza Bootstrap desde un CDN solo para decorar el contenedor; se quita para
    # que el componente sea autocontenido (vis-network ya viene incluido en el HTML).
    html = re.sub(r"<link[^>]*bootstrap[^>]*>\s*", "", html)
    html = re.sub(r"<script[^>]*bootstrap[^>]*></script>\s*", "", html)
    return html


def top_affected_figure(table: pd.DataFrame):
    import plotly.express as px

    data = table.sort_values("articulos_afectados")
    fig = px.bar(data, x="articulos_afectados", y="norma", orientation="h",
                 hover_data={"normas_que_actuan": True, "norma": False},
                 labels={"articulos_afectados": "Artículos afectados", "norma": ""})
    fig.update_traces(marker_color="#2f6fb3")
    fig.update_layout(height=380, margin=dict(l=0, r=10, t=10, b=0))
    return fig


def activity_figure(table: pd.DataFrame):
    import plotly.express as px

    fig = px.bar(table, x="anio", y="relaciones", color="relationship_type",
                 color_discrete_map=EDGE_COLORS, barmode="stack",
                 labels={"anio": "Año de promulgación del acto", "relaciones": "Relaciones",
                         "relationship_type": "Tipo"})
    fig.update_xaxes(dtick=1)
    fig.update_layout(height=380, margin=dict(l=0, r=10, t=10, b=0), legend_title_text="")
    return fig
