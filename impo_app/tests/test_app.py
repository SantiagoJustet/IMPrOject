"""Prueba funcional de la interfaz con el marco de pruebas de Streamlit (sin navegador)."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parents[1] / "app.py")


def run():
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    return at


def test_app_loads_without_exceptions():
    at = run()
    assert not at.exception, [e.value for e in at.exception]
    assert len(at.tabs) == 5
    assert [m.label for m in at.tabs[1].metric][:4] == [
        "Normas en el grafo", "Aristas (origen → destino → tipo)", "Relaciones de artículo", "Destinos sin verificar"]
    assert [m.value for m in at.tabs[1].metric][:4] == ["80", "91", "420", "1"]


def test_domino_whole_luc_shows_20_decrees():
    at = run()
    values = {m.label: m.value for m in at.metric}
    assert values["Pierden toda su base"] == "20"
    assert values["Pierden parte"] == "0"


def test_domino_single_article():
    at = run()
    at.radio(key="sim_mode").set_value("Solo algunos artículos").run()
    assert not at.exception
    at.multiselect(key="sim_articles").set_value(["56"]).run()
    assert not at.exception
    values = {m.label: m.value for m in at.metric}
    assert values["Pierden toda su base"] == "1"


def test_domino_requires_an_article():
    at = run()
    at.radio(key="sim_mode").set_value("Solo algunos artículos").run()
    at.multiselect(key="sim_articles").set_value([]).run()
    assert not at.exception
    assert any("al menos un artículo" in i.value for i in at.info)


def test_filters_empty_state_does_not_crash():
    at = run()
    at.multiselect(key="flt_types").set_value([]).run()
    assert not at.exception
    assert any("ninguna relación" in i.value for i in at.info)


def test_verified_only_changes_counts():
    at = run()
    at.checkbox(key="flt_verified").set_value(True).run()
    assert not at.exception
    assert [m.value for m in at.tabs[1].metric][3] == "0"


def test_explore_norm_and_search():
    at = run()
    at.selectbox(key="norm_pick").set_value("CODIGO-PENAL-9155-1933").run()
    assert not at.exception
    at.text_input(key="search_query").set_value("Reglamentado por decreto 63/021").run()
    assert not at.exception


def test_graph_focus_and_type_filter():
    at = run()
    at.selectbox(key="graph_focus").set_value("CODIGO-PENAL-9155-1933").run()
    assert not at.exception
    assert at.selectbox(key="graph_focus").value == "CODIGO-PENAL-9155-1933"
    # al filtrar solo REGLAMENTA esa norma deja de estar en el grafo: la lista cambia, el enfoque vuelve a "(todas)"
    at.multiselect(key="flt_types").set_value(["REGLAMENTA"]).run()
    assert not at.exception
    assert at.selectbox(key="graph_focus").value == "(todas)"


def test_year_slider_narrows_data():
    at = run()
    at.slider(key="flt_years").set_range(2021, 2026).run()
    assert not at.exception
    ev_count = [m.value for m in at.tabs[1].metric][2]
    assert int(ev_count) < 420


def test_probe_button_reports_success_and_failure(monkeypatch):
    import core
    ok = {"url": "u", "ok": True, "http_status": 200, "seconds": 1.5, "bytes": 2_500_000,
          "content_type": "application/json", "is_json": True, "articles": 476, "error": ""}
    monkeypatch.setattr(core, "probe_impo", lambda *a, **k: ok)
    at = run()
    at.button(key="probe_impo_btn").click().run()
    assert not at.exception
    assert any("476 artículos" in s.value and "HTTP 200" in s.value for s in at.success)

    bad = dict(ok, ok=False, http_status=None, articles=None, error="TimeoutError: x")
    monkeypatch.setattr(core, "probe_impo", lambda *a, **k: bad)
    at = run()
    at.button(key="probe_impo_btn").click().run()
    assert not at.exception
    assert any("No se pudo leer" in e.value and "TimeoutError" in e.value for e in at.error)


def test_about_tab_credits_the_source():
    at = run()
    text = " ".join(m.value for m in at.tabs[4].markdown)
    assert "IMPO" in text and "datos abiertos" in text and "no está afiliado" in text
