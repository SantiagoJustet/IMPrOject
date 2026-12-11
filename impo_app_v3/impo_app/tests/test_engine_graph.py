"""Tablas del grafo: el módulo debe dar lo mismo que el notebook impoengine_grafo_v1_1 (celda 2)."""
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from nbrun import run_notebook_cells  # noqa: E402

from impo_engine import extract_law  # noqa: E402
from impo_engine.graph import GRAPH_TYPES, build_graph_tables, empty_tables  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
NB = ROOT / "reference" / "impoengine_grafo_v1_1.ipynb"
CORPUS = ROOT / "tests" / "fixtures" / "ley_19889_corpus.json"

pytestmark = pytest.mark.skipif(not NB.exists(), reason="falta el notebook de referencia del grafo")


@pytest.fixture(scope="module")
def extraction():
    law = json.loads(CORPUS.read_text(encoding="utf-8"))
    return law, extract_law(law, "leyes", 19889, 2020)


def synthetic_resolution(candidates):
    """Resolutor sintético: confirma 2 de cada 3 normas de destino; el resto queda sin resolver."""
    keys = sorted(candidates["target_norm_key"].dropna().unique())
    ids = candidates.dropna(subset=["target_norm_key", "target_norm_id"]).groupby("target_norm_key")["target_norm_id"].first()
    rows = []
    for i, key in enumerate(keys):
        if i % 3 == 0 or key not in ids.index:
            continue
        year = key.split("-")[-1]
        rows.append({
            "target_norm_key": key, "target_norm_id": ids[key], "target_title": f"NORMA {ids[key]}  de   prueba",
            "resolved_url": f"https://www.impo.com.uy/bases/leyes/{key}?json=true", "target_resolution_status": "CONFIRMADA",
            "target_promulgation_date": f"15/03/{year}", "target_publication_date": f"20/03/{year}",
        })
    return pd.DataFrame(rows, columns=["target_norm_key", "target_norm_id", "target_title", "resolved_url",
                                       "target_resolution_status", "target_promulgation_date", "target_publication_date"])


def run_reference(tmp_path, law, candidates, resolution):
    out = tmp_path / "impo_resultados"
    out.mkdir()
    candidates.to_csv(out / "edges_candidates_v22.csv", index=False, encoding="utf-8-sig")
    resolution.to_csv(out / "target_resolution_v1.csv", index=False, encoding="utf-8-sig")
    (tmp_path / "ley_19889.json").write_text(json.dumps(law, ensure_ascii=False), encoding="utf-8")
    return run_notebook_cells(NB, tmp_path, cells=[1, 2])


def assert_same(ns, tables):
    for name, a, b in [("nodos", ns["df_nodes"], tables.nodes), ("aristas", ns["df_edges"], tables.edges),
                       ("evidencia", ns["df_evidence"], tables.evidence), ("pendientes", ns["df_pending"], tables.pending)]:
        pd.testing.assert_frame_equal(a.reset_index(drop=True), b.reset_index(drop=True), check_dtype=True, obj=name)


def test_con_resolutor_identico_al_notebook(tmp_path, extraction):
    law, res = extraction
    resolution = synthetic_resolution(res.candidates)
    assert 0 < len(resolution) < res.candidates["target_norm_key"].nunique()       # hay verificados y sin verificar
    ns = run_reference(tmp_path, law, res.candidates, resolution)
    tables = build_graph_tables(res.candidates, law, res.ctx, resolution)
    assert_same(ns, tables)
    assert len(tables.pending) > 0 and tables.evidence["target_verified"].any() and (~tables.evidence["target_verified"]).any()


def test_sin_resolutor_identico_al_notebook_con_resolucion_vacia(tmp_path, extraction):
    law, res = extraction
    empty = pd.DataFrame(columns=["target_norm_key", "target_norm_id", "target_title", "resolved_url",
                                  "target_resolution_status", "target_promulgation_date", "target_publication_date"])
    ns = run_reference(tmp_path, law, res.candidates, empty)
    tables = build_graph_tables(res.candidates, law, res.ctx, None)
    assert_same(ns, tables)
    assert not tables.evidence["target_verified"].any()            # sin resolutor nada queda verificado


def test_include_unverified_agrega_solo_lo_que_el_notebook_dejaba_pendiente(extraction):
    law, res = extraction
    strict = build_graph_tables(res.candidates, law, res.ctx, None)
    loose = build_graph_tables(res.candidates, law, res.ctx, None, include_unverified=True)
    assert len(loose.evidence) > len(strict.evidence)
    assert set(strict.evidence["relationship_id"]) <= set(loose.evidence["relationship_id"])
    extra = loose.evidence[~loose.evidence["relationship_id"].isin(strict.evidence["relationship_id"])]
    # entran las que no traen URL oficial propia: identificador deducido del texto o aprendido de otro enlace
    assert not extra["target_verified"].any()
    assert extra["quality_status"].isin(["ID_COMPLETO_SIN_URL", "ID_INFERIDO_REVISAR", "ID_APRENDIDO_DE_ENLACE"]).all()
    # lo que sigue pendiente no tiene identificador o está en conflicto
    assert set(loose.pending["motivo"]) <= {"DESTINO_SIN_IDENTIFICADOR", "CONFLICTO_A_REVISAR"} or \
        any(m.startswith("DIRECCION_IMPOSIBLE") for m in loose.pending["motivo"])


def test_contrato_del_grafo(extraction):
    law, res = extraction
    t = build_graph_tables(res.candidates, law, res.ctx, None, include_unverified=True)
    ids = set(t.nodes["norm_id"])
    assert t.nodes["norm_id"].is_unique
    assert set(t.edges["source_id"]) <= ids and set(t.edges["target_id"]) <= ids
    assert set(t.edges["relationship_type"].astype(str)) <= set(GRAPH_TYPES)
    assert (t.edges["source_id"] != t.edges["target_id"]).all()
    assert set(zip(t.edges["source_id"], t.edges["target_id"], t.edges["relationship_type"].astype(str))) == \
        set(zip(t.evidence["source_id"], t.evidence["target_id"], t.evidence["relationship_type"]))
    assert not t.edges.duplicated(["source_id", "target_id", "relationship_type"]).any()


def test_norma_sin_relaciones_no_falla():
    law = {"tipoNorma": "Ley", "nroNorma": "18331", "anioNorma": 2008, "fechaPromulgacion": "11/08/2008",
           "articulos": [{"nroArticulo": "1", "textoArticulo": "<p>Texto sin ninguna cita de otras normas.</p>"}]}
    res = extract_law(law, "leyes", 18331, 2008)
    assert res.candidates.empty
    tables = build_graph_tables(res.candidates, law, res.ctx)
    assert tables.nodes.empty and tables.edges.empty and tables.evidence.empty
    assert list(tables.nodes.columns) == ["norm_id", "title", "year", "thematic_category", "is_active", "url"]


def test_todo_pendiente_no_falla():
    """Solo citas de texto con identificador deducido: sin resolutor y sin include_unverified todo queda pendiente."""
    law = {"tipoNorma": "Ley", "nroNorma": "19889", "anioNorma": 2020, "fechaPromulgacion": "09/07/2020",
           "articulos": [{"nroArticulo": "1", "textoArticulo": "<p>Modifícase el artículo 5 de la Ley Nº 17.823 de 07/09/2004.</p>"}]}
    res = extract_law(law, "leyes", 19889, 2020)
    assert len(res.candidates) == 1
    strict = build_graph_tables(res.candidates, law, res.ctx)
    assert strict.evidence.empty and len(strict.pending) == 1
    assert strict.pending.iloc[0]["motivo"] == "DESTINO_SIN_VERIFICAR_NI_ENLACE_OFICIAL"
    assert len(build_graph_tables(res.candidates, law, res.ctx, include_unverified=True).evidence) == 1


def test_norma_de_origen_que_no_es_una_ley():
    """Un decreto como origen: el prefijo sale de la ruta (en el notebook estaba fijo en LEYES)."""
    law = {"tipoNorma": "Decreto", "nroNorma": "283", "anioNorma": 2020, "fechaPromulgacion": "01/09/2020",
           "articulos": [{"nroArticulo": "1", "textoArticulo": "<p>Reglaméntase el artículo 5 de la Ley Nº 19.889 de 09/07/2020.</p>"},
                         {"nroArticulo": "2", "textoArticulo": "<p>Ver en esta norma, artículo: 1.</p>"}]}
    res = extract_law(law, "decretos", 283, 2020)
    assert res.ctx.source_norm_id == "DECRETOS-283-2020" and res.ctx.norm_type == "DECRETO"
    assert (res.candidates["source_norm_id"] == "DECRETOS-283-2020").all()
    assert res.candidates["direction_status"].eq("INTERNA").sum() == 1
    t = build_graph_tables(res.candidates, law, res.ctx, include_unverified=True)
    assert set(zip(t.evidence["source_id"], t.evidence["target_id"], t.evidence["relationship_type"])) == \
        {("DECRETOS-283-2020", "LEYES-19889-2020", "REGLAMENTA")}
    assert "DECRETOS-283-2020" in set(t.nodes["norm_id"])
