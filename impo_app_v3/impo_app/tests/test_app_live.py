"""Búsqueda en vivo desde la interfaz, de punta a punta, con un IMPO simulado."""
import json
import sys
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core  # noqa: E402
from fakes import FakeIMPO  # noqa: E402
from impo_engine import live as impo_live  # noqa: E402
from test_live_data import small_law  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
APP = str(ROOT / "app.py")
CORPUS = ROOT / "tests" / "fixtures" / "ley_19889_corpus.json"


def start(monkeypatch, tmp_path, fake=None, cooldown="0", live="1"):
    monkeypatch.setenv("IMPO_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("IMPO_SEARCH_COOLDOWN", cooldown)
    monkeypatch.setenv("IMPO_LIVE", live)
    if fake is not None:
        monkeypatch.setattr(impo_live, "default_get", fake)
    at = AppTest.from_file(APP, default_timeout=120)
    at.run()
    assert not at.exception
    return at


def search(at, text, kind="Ley", year=""):
    at.selectbox(key="live_kind").set_value(kind)
    at.text_input(key="live_text").set_value(text)
    at.text_input(key="live_year").set_value(year)
    at.button(key="live_go").click().run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def panel(at):
    return {m.label: m.value for m in at.tabs[1].metric}


def test_precomputed_is_the_default_and_has_the_search_box(monkeypatch, tmp_path):
    at = start(monkeypatch, tmp_path)
    assert at.button(key="live_go") is not None and at.text_input(key="live_text").value == ""
    assert not any("Modo en vivo" in i.value for i in at.info)
    assert panel(at)["Normas en el grafo"] == "80"


def test_live_search_with_year_shows_the_live_graph(monkeypatch, tmp_path):
    fake = FakeIMPO({("leyes", 18331, 2008): small_law(18331, 2008)})
    at = search(start(monkeypatch, tmp_path, fake), "18331", year="2008")
    assert any("Modo en vivo — Ley 18.331/2008" in i.value for i in at.info)
    p = panel(at)
    assert p["Normas en el grafo"] == "3" and p["Aristas (origen → destino → tipo)"] == "2" and p["Relaciones de artículo"] == "2"
    assert "Destinos sin enlace oficial" in p                          # la etiqueta cambia en modo en vivo
    assert len(fake.calls) == 1 and fake.calls[0][0].endswith("/bases/leyes/18331-2008")
    # el resto de la app trabaja con el conjunto en vivo
    assert at.selectbox(key="norm_pick").value == "LEYES-18331-2008"
    assert "Solo destinos con enlace oficial de IMPO" in [c.label for c in at.checkbox]


def test_live_search_without_year_discovers_it(monkeypatch, tmp_path):
    anchors = impo_live.anchors_from_nodes(core.load_data(ROOT / "data")["nodes"]["norm_id"])
    number = 18100
    true_year = impo_live.year_candidates(number, anchors, 2026)[2]
    fake = FakeIMPO({("leyes", number, true_year): small_law(number, true_year)})
    at = search(start(monkeypatch, tmp_path, fake), str(number))
    assert any(f"Ley {number // 1000}.{number % 1000}/{true_year}" in i.value for i in at.info)
    assert len(fake.calls) >= 2                                        # probó varios años


def test_live_search_a_law_that_does_not_exist_keeps_precomputed(monkeypatch, tmp_path):
    at = search(start(monkeypatch, tmp_path, FakeIMPO({})), "18331", year="2008")
    assert any("no entregó esa norma" in e.value for e in at.error)
    assert not any("Modo en vivo" in i.value for i in at.info)
    assert panel(at)["Normas en el grafo"] == "80"


def test_live_search_network_error(monkeypatch, tmp_path):
    at = search(start(monkeypatch, tmp_path, FakeIMPO(raises=ConnectionError("sin red"))), "18331", year="2008")
    assert any("No se pudo conectar" in e.value for e in at.error)
    assert panel(at)["Normas en el grafo"] == "80"


@pytest.mark.parametrize("text,year,fragment", [("", "", "Escribí"), ("decreto 283", "", "año"), ("ley 18331", "20x8", "4 dígitos")])
def test_live_invalid_input_is_explained_without_calling_impo(monkeypatch, tmp_path, text, year, fragment):
    fake = FakeIMPO({})
    kind = "Decreto" if text.startswith("decreto") else "Ley"
    at = search(start(monkeypatch, tmp_path, fake), text, kind=kind, year=year)
    assert any(fragment in e.value for e in at.error) and fake.calls == []


def test_live_law_without_relations_is_explained(monkeypatch, tmp_path):
    empty = json.dumps({"tipoNorma": "Ley", "nroNorma": "18331", "anioNorma": 2008, "fechaPromulgacion": "11/08/2008",
                        "articulos": [{"nroArticulo": "1", "textoArticulo": "<p>Sin citas.</p>"}]})
    at = search(start(monkeypatch, tmp_path, FakeIMPO({("leyes", 18331, 2008): empty})), "18331", year="2008")
    assert any("ninguna relación" in e.value for e in at.error)
    assert panel(at)["Normas en el grafo"] == "80"


def test_back_button_returns_to_precomputed(monkeypatch, tmp_path):
    fake = FakeIMPO({("leyes", 18331, 2008): small_law(18331, 2008)})
    at = search(start(monkeypatch, tmp_path, fake), "18331", year="2008")
    assert panel(at)["Normas en el grafo"] == "3"
    at.button(key="live_back").click().run()
    assert not at.exception
    assert panel(at)["Normas en el grafo"] == "80" and not any("Modo en vivo" in i.value for i in at.info)


def test_second_search_uses_the_saved_copy(monkeypatch, tmp_path):
    fake = FakeIMPO({("leyes", 18331, 2008): small_law(18331, 2008)})
    at = search(start(monkeypatch, tmp_path, fake), "18331", year="2008")
    at.button(key="live_back").click().run()
    search(at, "18331", year="2008")
    assert len(fake.calls) == 1 and any("copia guardada" in i.value for i in at.info)
    at.checkbox(key="live_refresh").set_value(True)
    search(at, "18331", year="2008")
    assert len(fake.calls) == 2


def test_cooldown_between_searches(monkeypatch, tmp_path):
    fake = FakeIMPO({("leyes", 18331, 2008): small_law(18331, 2008)})
    at = search(start(monkeypatch, tmp_path, fake, cooldown="60"), "18331", year="2008")
    search(at, "18331", year="2008")
    assert any("Esperá" in w.value for w in at.warning)


def test_live_can_be_disabled(monkeypatch, tmp_path):
    at = start(monkeypatch, tmp_path, live="0")
    assert not [b for b in at.button if b.key == "live_go"]
    assert panel(at)["Normas en el grafo"] == "80"


def test_end_to_end_with_the_luc_gives_the_same_screen_as_the_precomputed_data(monkeypatch, tmp_path):
    """Ida y vuelta (corpus reconstruido de las filas reales): mismos KPI y mismo simulador que los datos precalculados."""
    fake = FakeIMPO({("leyes", 19889, 2020): CORPUS.read_text(encoding="utf-8")})
    at = start(monkeypatch, tmp_path, fake)
    before = panel(at)
    sim_before = {m.label: m.value for m in at.metric if m.label.startswith(("Pierden", "No determinable", "Dependen"))}
    at = search(at, "ley 19889", year="2020")
    after = panel(at)
    for label in ["Normas en el grafo", "Aristas (origen → destino → tipo)", "Relaciones de artículo"]:
        assert before[label] == after[label]
    assert {m.label: m.value for m in at.metric if m.label.startswith(("Pierden", "No determinable", "Dependen"))} == sim_before
    assert sim_before["Pierden toda su base"] == "20"


def graph_html(at):
    els = at.get("iframe")
    assert len(els) == 1
    return els[0].proto.srcdoc


def test_the_drawn_graph_belongs_to_the_active_dataset(monkeypatch, tmp_path):
    """La figura se guarda en caché con la clave del conjunto de datos: no puede quedar el grafo viejo.

    La ley de prueba tiene actos de 2020 a 2026, igual que los datos precalculados: así tipos, años, filtro y enfoque
    son idénticos y lo único que distingue las dos figuras es el identificador del conjunto.
    """
    fake = FakeIMPO({("leyes", 19999, 2020): small_law(19999, 2020, note="Reglamentado por: Decreto Nº 63/026 de 18/02/2026.")})
    at = start(monkeypatch, tmp_path, fake)
    precomputed_years = at.slider(key="flt_years").value
    precomputed = graph_html(at)
    assert "Ley 19.889/2020" in precomputed and "Ley 19.999/2020" not in precomputed

    at = search(at, "19999", year="2020")
    assert at.slider(key="flt_years").value == precomputed_years           # mismo rango: la clave solo difiere por el conjunto
    live = graph_html(at)
    assert "Ley 19.999/2020" in live and "Decreto 63/2026" in live
    assert "Ley 19.889/2020" not in live                                   # no es el grafo de la LUC

    at.button(key="live_back").click().run()
    assert graph_html(at) == precomputed                                   # y al volver, el de la LUC otra vez
