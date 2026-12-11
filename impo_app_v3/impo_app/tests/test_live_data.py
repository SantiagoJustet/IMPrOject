"""Pegamento motor -> app: de una norma de IMPO (simulada) a las tablas que muestra la app."""
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core  # noqa: E402
import live_data  # noqa: E402
from fakes import FakeIMPO, law_json  # noqa: E402
from impo_engine import live as impo_live  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "tests" / "fixtures" / "ley_19889_corpus.json"


@pytest.fixture(scope="module")
def luc_law():
    return json.loads(CORPUS.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def luc_dataset(luc_law):
    return live_data.build_live_dataset(luc_law, "leyes", 19889, 2020, "2026-12-06T12:00:00Z", False)


@pytest.fixture(scope="module")
def anchors():
    return impo_live.anchors_from_nodes(core.load_data(ROOT / "data")["nodes"]["norm_id"])


def small_law(number, year, note="Reglamentado por: Decreto Nº 63/021 de 18/02/2021."):
    """Dos relaciones operativas: un decreto posterior la reglamenta (nota) y ella modifica a una ley de 1995 (texto).
    No cita a ninguna ley que pueda ser ella misma ni posterior, para no activar reglas de dirección ni de conflicto."""
    return json.dumps({
        "tipoNorma": "Ley", "nroNorma": str(number), "anioNorma": year, "nombreNorma": "NORMA DE PRUEBA",
        "fechaPromulgacion": f"11/08/{year}", "fechaPublicacion": f"20/08/{year}",
        "articulos": [{"nroArticulo": "1", "textoArticulo": "<p>Texto. (*)</p>", "notasArticulo": note + "\r\n"},
                      {"nroArticulo": "2", "textoArticulo": "<p>Modifícase el artículo 7 de la Ley Nº 16.707 de 12/07/1995.</p>"}],
    }, ensure_ascii=False)


# ------------------------------------------------------------------ construcción del conjunto de datos

def test_dataset_passes_the_same_checks_as_the_precomputed_data(luc_dataset):
    d = luc_dataset["data"]
    assert set(d) == {"nodes", "edges", "evidence", "metrics"}
    assert set(d["nodes"]["norm_id"]) >= set(d["edges"]["source_id"]) | set(d["edges"]["target_id"])
    assert d["metrics"]["pagerank"].sum() == pytest.approx(1.0)
    row = d["nodes"][d["nodes"]["norm_id"] == "LEYES-19889-2020"].iloc[0]
    assert row["label"] == "Ley 19.889/2020" and "URGENTE CONSIDERACION" in row["title"]
    assert row["url"] == "https://www.impo.com.uy/bases/leyes/19889-2020"


def test_verified_in_live_mode_means_official_link(luc_dataset):
    ev = luc_dataset["data"]["evidence"]
    assert (ev["target_verified"] == ev["quality_status"].isin(live_data.OFFICIAL_QUALITY)).all()
    assert 0 < ev["target_verified"].sum() < len(ev)             # hay con enlace oficial y hay deducidos del texto
    assert luc_dataset["meta"]["official"] == int(ev["target_verified"].sum())


def test_round_trip_reproduces_the_validated_graph(luc_dataset):
    """Ida y vuelta (circular: el corpus sale de las 656 filas reales). Prueba que la tubería sin resolutor no
    pierde ni inventa relaciones respecto del grafo precalculado y validado; NO prueba que el JSON real dé lo mismo."""
    key = ["source_id", "target_id", "relationship_type", "affected_article"]
    real = core.load_data(ROOT / "data")["evidence"]
    live = luc_dataset["data"]["evidence"]
    rset = set(map(tuple, real[key].astype(str).values))
    lset = set(map(tuple, live[key].astype(str).values))
    assert len(rset & lset) / len(rset) >= 0.99
    assert len(lset - rset) <= 2
    assert (len(luc_dataset["data"]["nodes"]), len(luc_dataset["data"]["edges"])) == (80, 91)


def test_neighbours_have_no_title_in_live_mode(luc_dataset):
    nodes = luc_dataset["data"]["nodes"]
    assert (nodes["title"] != "").sum() == 1                       # solo la norma buscada: no se consultó cada vecina


def test_law_without_relations_raises_a_clear_error():
    law = {"tipoNorma": "Ley", "nroNorma": "18331", "anioNorma": 2008, "fechaPromulgacion": "11/08/2008",
           "articulos": [{"nroArticulo": "1", "textoArticulo": "<p>Sin ninguna cita.</p>"}]}
    with pytest.raises(live_data.LiveError) as exc:
        live_data.build_live_dataset(law, "leyes", 18331, 2008)
    assert exc.value.kind == "SIN_RELACIONES" and "ninguna relación" in exc.value.message


# ------------------------------------------------------------------ búsqueda completa

def test_search_with_year(anchors):
    get = FakeIMPO({("leyes", 18331, 2008): small_law(18331, 2008)})
    ds = live_data.search_and_build("Ley 18.331 de 2008", anchors=anchors, get=get)
    assert ds["meta"]["source_norm_id"] == "LEYES-18331-2008" and ds["meta"]["relations"] == 2
    assert ds["tries"] == [{"year": 2008, "kind": "JSON", "from_cache": False}]


def test_search_year_from_the_separate_field(anchors):
    get = FakeIMPO({("leyes", 18331, 2008): small_law(18331, 2008)})
    ds = live_data.search_and_build("18331", year_text="2008", anchors=anchors, get=get)
    assert ds["meta"]["year"] == "2008"


def test_search_discovers_the_year(anchors):
    number = 18100                                                  # no es ancla: se interpola
    assert number not in {n for n, _ in anchors}
    candidates = impo_live.year_candidates(number, anchors, 2026)
    true_year = candidates[min(2, len(candidates) - 1)]             # un año que no es el primero
    get = FakeIMPO({("leyes", number, true_year): small_law(number, true_year)})
    ds = live_data.search_and_build(f"ley {number}", anchors=anchors, get=get)
    assert ds["meta"]["year"] == str(true_year) and len(ds["tries"]) >= 2 and ds["tries"][-1]["kind"] == "JSON"


def test_search_from_an_impo_url(anchors):
    get = FakeIMPO({("leyes", 18437, 2008): small_law(18437, 2008)})
    ds = live_data.search_and_build("https://www.impo.com.uy/bases/leyes/18437-2008", anchors=anchors, get=get)
    assert ds["meta"]["source_norm_id"] == "LEYES-18437-2008"


def test_search_a_decree_with_its_year(anchors):
    law = json.dumps({"tipoNorma": "Decreto", "nroNorma": "283", "anioNorma": 2020, "nombreNorma": "REGLAMENTACION",
                      "fechaPromulgacion": "01/09/2020",
                      "articulos": [{"nroArticulo": "1", "textoArticulo": "<p>Reglaméntase el artículo 5 de la Ley Nº 19.889 de 09/07/2020.</p>"}]})
    get = FakeIMPO({("decretos", 283, 2020): law})
    ds = live_data.search_and_build("decreto 283/020", anchors=anchors, get=get)
    assert ds["meta"]["source_norm_id"] == "DECRETOS-283-2020"
    ev = ds["data"]["evidence"]
    assert list(zip(ev["source_id"], ev["target_id"], ev["relationship_type"])) == [("DECRETOS-283-2020", "LEYES-19889-2020", "REGLAMENTA")]


@pytest.mark.parametrize("text,year,fragment", [
    ("", "", "Escribí"),
    ("decreto 283", "", "año"),                                    # un decreto sin año no se puede deducir
    ("ley 18331", "20x8", "4 dígitos"),
    ("https://evil.example/bases/leyes/1-2000", "", "no es de una norma de IMPO"),
])
def test_invalid_queries_never_reach_the_network(anchors, text, year, fragment):
    get = FakeIMPO({})
    with pytest.raises(live_data.LiveError, match=fragment) as exc:
        live_data.search_and_build(text, year_text=year, anchors=anchors, get=get)
    assert exc.value.kind == "CONSULTA_INVALIDA" and get.calls == []


def test_not_found_with_year(anchors):
    with pytest.raises(live_data.LiveError) as exc:
        live_data.search_and_build("ley 18331 de 1990", anchors=anchors, get=FakeIMPO({}))
    assert exc.value.kind == "ACCESO_NO_VALIDO" and "no entregó esa norma" in exc.value.message


def test_not_found_without_year_lists_what_was_tried(anchors):
    with pytest.raises(live_data.LiveError) as exc:
        live_data.search_and_build("ley 18100", anchors=anchors, get=FakeIMPO({}))
    assert "Indicá el año" in exc.value.message and exc.value.tries and all(t["kind"] == "ACCESO_NO_VALIDO" for t in exc.value.tries)


def test_network_down(anchors):
    with pytest.raises(live_data.LiveError) as exc:
        live_data.search_and_build("ley 18331 de 2008", anchors=anchors, get=FakeIMPO(raises=ConnectionError("sin red")))
    assert exc.value.kind == "RED" and "No se pudo conectar" in exc.value.message and "ConnectionError" in exc.value.message


def test_search_uses_the_cache(tmp_path, anchors):
    cache = impo_live.DiskCache(tmp_path)
    get = FakeIMPO({("leyes", 18331, 2008): small_law(18331, 2008)})
    live_data.search_and_build("ley 18331 de 2008", anchors=anchors, get=get, cache=cache)
    ds = live_data.search_and_build("ley 18331 de 2008", anchors=anchors, get=get, cache=cache)
    assert len(get.calls) == 1 and ds["meta"]["from_cache"] is True
    live_data.search_and_build("ley 18331 de 2008", anchors=anchors, get=get, cache=cache, refresh=True)
    assert len(get.calls) == 2


def test_explain_covers_every_fetch_kind():
    for kind in ["ACCESO_NO_VALIDO", "NO_ENCONTRADA", "IDENTIDAD_NO_COINCIDE", "RED", "LIMITADO", "HTML", "ERROR", "JSON_SIN_ARTICULOS"]:
        msg = live_data.explain(impo_live.FetchResult(kind, "u", error="detalle"))
        assert msg and not msg.startswith("{")
