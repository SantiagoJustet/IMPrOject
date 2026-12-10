"""Pruebas de la capa de datos con los artefactos reales (Ley 19.889)."""
from pathlib import Path

import pandas as pd
import pytest

import core

DATA = Path(__file__).resolve().parents[1] / "data"
LUC = "LEYES-19889-2020"


@pytest.fixture(scope="module")
def d():
    return core.load_data(DATA)


def test_load_counts_match_graph_notebook(d):
    # Cifras del grafo v1.1 con los datos del usuario (ver traspaso §0)
    assert len(d["nodes"]) == 80
    assert len(d["edges"]) == 91
    assert len(d["evidence"]) == 420
    assert d["edges"]["relationship_type"].value_counts().to_dict() == {"MODIFICA": 52, "REGLAMENTA": 20, "DEROGA": 19}
    assert int((~d["evidence"]["target_verified"]).sum()) == 1


def test_every_edge_has_evidence_and_nodes(d):
    ev = set(zip(d["evidence"]["source_id"], d["evidence"]["target_id"], d["evidence"]["relationship_type"]))
    ed = set(zip(d["edges"]["source_id"], d["edges"]["target_id"], d["edges"]["relationship_type"]))
    assert ed == ev


def test_metrics_consistent(d):
    m = d["metrics"]
    assert abs(m["pagerank"].sum() - 1) < 1e-6
    assert set(m["norm_id"]) == set(d["nodes"]["norm_id"])
    # el respaldo calcula lo mismo que la celda 4 del grafo
    again = core.compute_metrics(d["nodes"], d["edges"], d["evidence"]).set_index("norm_id")
    shown = m.set_index("norm_id").loc[again.index]
    assert (again["in_degree"] == shown["in_degree"]).all()
    assert (again["pagerank"] - shown["pagerank"]).abs().max() < 1e-9


@pytest.mark.parametrize("norm_id,expected", [
    ("LEYES-18437-2008", "Ley 18.437/2008"),
    ("DECRETOS-283-2020", "Decreto 283/2020"),
    ("DECRETOS-LEYES-14294-1974", "Decreto-Ley 14.294/1974"),
    ("CODIGO-PENAL-9155-1933", "Código Penal (Ley 9.155/1933)"),
    ("CODIGO-PROCESO-PENAL-2017-19293-2014", "Código del Proceso Penal (2017) (Ley 19.293/2014)"),
    ("TOCAF2012-150-2012", "TOCAF (150/2012)"),
])
def test_labels(norm_id, expected):
    assert core.norm_label(norm_id) == expected


def test_article_sort():
    assert core.sorted_articles(["35-BIS", "9", "35", "100", None, "A"]) == ["9", "35", "35-BIS", "100", "A"]


def test_domino_whole_norm_matches_data(d):
    out = core.domino(d["evidence"], LUC)
    reg = d["evidence"][(d["evidence"]["relationship_type"] == "REGLAMENTA") & (d["evidence"]["target_id"] == LUC)]
    assert out["n_total"] == reg["source_id"].nunique() == 20
    assert out["n_partial"] == 0 and out["n_undetermined"] == 0
    assert set(out["table"].query("nivel == 1")["norma"]) == set(reg["source_id"])


def test_domino_single_article_and_partial(d):
    ev = d["evidence"]
    # el decreto 63/2021 solo reglamenta el art. 56
    out = core.domino(ev, LUC, ["56"])
    assert out["table"]["norma"].tolist() == ["DECRETOS-63-2021"]
    assert out["table"].iloc[0]["grado"] == "TOTAL"
    # un decreto que reglamenta varios artículos queda PARCIAL si se deroga solo uno
    multi = (ev[(ev["relationship_type"] == "REGLAMENTA")].groupby("source_id")["affected_article"].nunique())
    decree = multi[multi > 1].index[0]
    arts = core.sorted_articles(ev[(ev["source_id"] == decree) & (ev["relationship_type"] == "REGLAMENTA")]["affected_article"])
    part = core.domino(ev, LUC, [arts[0]])
    row = part["table"][part["table"]["norma"] == decree].iloc[0]
    assert row["grado"] == "PARCIAL"
    full = core.domino(ev, LUC, arts)
    assert full["table"][full["table"]["norma"] == decree].iloc[0]["grado"] == "TOTAL"


def test_domino_norm_without_regulations(d):
    out = core.domino(d["evidence"], "CODIGO-PENAL-9155-1933")
    assert out["table"].empty and out["n_total"] == 0


def test_domino_chain_and_no_cycles():
    ev = pd.DataFrame({
        "relationship_id": ["1", "2", "3"],
        "source_id": ["DECRETOS-1-2021", "DECRETOS-2-2022", "DECRETOS-1-2021"],
        "target_id": ["LEYES-10-2020", "DECRETOS-1-2021", "DECRETOS-2-2022"],   # ciclo 1 <-> 2 a propósito
        "relationship_type": ["REGLAMENTA"] * 3,
        "affected_article": ["5", None, None],
        "promulgation_date": pd.to_datetime(["2021-01-01", "2022-01-01", "2023-01-01"]),
    })
    out = core.domino(ev, "LEYES-10-2020")
    assert out["table"]["norma"].tolist() == ["DECRETOS-1-2021", "DECRETOS-2-2022"]
    assert out["table"]["nivel"].tolist() == [1, 2]
    assert out["n_chain"] == 1


def test_domino_decree_without_article_is_undetermined():
    ev = pd.DataFrame({
        "relationship_id": ["1"], "source_id": ["DECRETOS-1-2021"], "target_id": ["LEYES-10-2020"],
        "relationship_type": ["REGLAMENTA"], "affected_article": [None],
        "promulgation_date": pd.to_datetime(["2021-01-01"]),
    })
    assert core.domino(ev, "LEYES-10-2020", ["5"])["n_undetermined"] == 1
    assert core.domino(ev, "LEYES-10-2020")["n_total"] == 1


def test_filters_and_edges(d):
    ev = d["evidence"]
    only_reg = core.filter_evidence(ev, types=["REGLAMENTA"])
    assert set(only_reg["relationship_type"]) == {"REGLAMENTA"}
    assert core.filter_evidence(ev, types=[]).empty
    y2020 = core.filter_evidence(ev, years=(2020, 2020))
    assert (y2020["promulgation_date"].dt.year == 2020).all()
    ver = core.filter_evidence(ev, verified_only=True)
    assert len(ver) == 419
    edges = core.edges_from_evidence(ev)
    assert len(edges) == 91 and edges["relaciones"].sum() == 420
    assert core.edges_from_evidence(ev.head(0)).empty


def test_graph_and_ego(d):
    G = core.build_graph(d["nodes"], core.edges_from_evidence(d["evidence"]))
    assert G.number_of_nodes() == 80 and G.number_of_edges() == 91
    ego = core.ego_subgraph(G, "CODIGO-PENAL-9155-1933")
    assert set(ego.nodes) == {"CODIGO-PENAL-9155-1933", LUC}
    assert core.ego_subgraph(G, "NO-EXISTE-1-2000").number_of_nodes() == 0
    empty = core.build_graph(d["nodes"], core.edges_from_evidence(d["evidence"].head(0)))
    assert empty.number_of_nodes() == 0


def test_top_and_activity(d):
    top = core.top_affected(d["evidence"], d["nodes"], 5)
    assert len(top) == 5 and top["articulos_afectados"].is_monotonic_decreasing
    act = core.activity_by_year(d["evidence"])
    assert act["relaciones"].sum() == 420
    assert core.activity_by_year(d["evidence"].head(0)).empty


def test_search(d):
    hit = core.search_evidence(d["evidence"], d["nodes"], "Reglamentado por decreto 63/021")
    assert len(hit) >= 1 and (hit["source_id"] == "DECRETOS-63-2021").any()
    assert core.search_evidence(d["evidence"], d["nodes"], "   ").empty
    # sin tildes y sin distinguir mayúsculas
    a = core.search_evidence(d["evidence"], d["nodes"], "Código Penal")
    b = core.search_evidence(d["evidence"], d["nodes"], "CODIGO penal")
    assert len(a) == len(b) > 0


def test_missing_data_dir(tmp_path):
    with pytest.raises(FileNotFoundError):
        core.load_data(tmp_path)


def test_bad_columns(tmp_path, d):
    d["nodes"].drop(columns=["label", "family"]).drop(columns=["url"]).to_csv(tmp_path / "nodes_metadata.csv", index=False)
    d["edges"].to_csv(tmp_path / "edges_relationships.csv", index=False)
    d["evidence"].to_csv(tmp_path / "edges_evidence.csv", index=False)
    with pytest.raises(ValueError, match="faltan columnas"):
        core.load_data(tmp_path)


def test_regulation_articles_match_official_decree_titles(d):
    """Control independiente: el TÍTULO oficial de IMPO de cada decreto dice qué artículos de la LUC
    reglamenta; esos artículos deben ser los que el extractor le asignó (16 de los 20 decretos
    tienen un título con ese patrón simple; los demás son genéricos o nombran otras leyes)."""
    import re
    ev, nodes = d["evidence"], d["nodes"].set_index("norm_id")
    reg = ev[(ev["relationship_type"] == "REGLAMENTA") & (ev["target_id"] == LUC)]
    pattern = re.compile(r"^REGLAMENTACION DE(?:L| LOS) (?:ARTS?\.|ARTICULOS?) (\d+)(?: (A|Y) (\d+))? DE LA LEY 19\.889", re.I)
    checked = 0
    for decree, group in reg.groupby("source_id"):
        m = pattern.match(nodes.loc[decree, "title"])
        if not m:
            continue
        first, joiner, last = int(m.group(1)), m.group(2), m.group(3)
        expected = ({str(n) for n in range(first, int(last) + 1)} if (joiner or "").upper() == "A"
                    else {str(first)} | ({last} if last else set()))
        assert set(group["affected_article"].dropna()) == expected, decree
        checked += 1
    assert checked == 16


def test_network_html_is_self_contained_and_sanitized(d):
    import re
    import viz
    nodes = d["nodes"].copy()
    nodes.loc[nodes["norm_id"] == "CODIGO-PENAL-9155-1933", "title"] = "<img src=x onerror=alert(1)> Código"
    G = core.build_graph(nodes, core.edges_from_evidence(d["evidence"]))
    html = viz.network_html(G, d["metrics"], focus=LUC)
    assert not re.findall(r'(?:src|href)=["\']https?://', html)      # sin recursos externos
    assert "<img src=x" not in html                                  # el HTML del título no pasa
    assert "img src=x onerror=alert(1) C" in html                    # el texto sí, ya sin < > (la ó va escapada en JSON)


# --- Diagnóstico de conexión con IMPO (sin red: se inyecta un `get` falso) ---------------

class _FakeResponse:
    def __init__(self, status_code=200, body=b"", content_type="application/json; charset=ISO-8859-1"):
        self.status_code, self.content, self.headers = status_code, body, {"Content-Type": content_type}


def test_probe_impo_reads_a_norm_json_with_literal_tabs():
    body = ('{"nroNorma":"1","articulos":[{"nroArticulo":"1","textoArticulo":"a\tb"},{"nroArticulo":"2"}]}').encode("latin-1")
    out = core.probe_impo(get=lambda url, **kw: _FakeResponse(200, body))
    assert out["ok"] is True and out["articles"] == 2 and out["is_json"] is True and out["bytes"] == len(body)


def test_probe_impo_rejects_an_html_access_page():
    out = core.probe_impo(get=lambda url, **kw: _FakeResponse(200, b"<html>Acceso no valido</html>", "text/html"))
    assert out["ok"] is False and out["is_json"] is False and "no es JSON" in out["error"]


def test_probe_impo_rejects_json_that_is_not_a_norm_and_bad_status():
    out = core.probe_impo(get=lambda url, **kw: _FakeResponse(200, b'{"hola": 1}'))
    assert out["ok"] is False and "forma de una norma" in out["error"]
    out = core.probe_impo(get=lambda url, **kw: _FakeResponse(503, b'{"articulos": []}'))
    assert out["ok"] is False and out["http_status"] == 503


def test_probe_impo_reports_network_errors_without_raising():
    def boom(url, **kw):
        raise TimeoutError("sin respuesta")
    out = core.probe_impo(get=boom)
    assert out["ok"] is False and out["http_status"] is None and "TimeoutError" in out["error"]
