"""Descarga en vivo: todo con un IMPO simulado (las pruebas nunca tocan la red)."""
import gzip
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fakes import DENIED, FakeIMPO, law_json  # noqa: E402
from impo_engine.live import (DiskCache, RequestBudget, Response, Throttle, anchors_from_nodes,  # noqa: E402
                              classify_response, fetch_law, find_law, law_url, parse_query, year_candidates)

ROOT = Path(__file__).resolve().parents[1]


# ------------------------------------------------------------------ lectura de la respuesta

def test_classify_response():
    assert classify_response(200, law_json(18331, 2008))[0] == "JSON"
    with_tab = law_json(18331, 2008).replace("Texto.", "Texto\tcon tabulación literal.")
    assert classify_response(200, with_tab)[0] == "JSON"                      # strict=False, como el extractor
    assert classify_response(200, DENIED) == ("ACCESO_NO_VALIDO", None)
    assert classify_response(401, DENIED) == ("ACCESO_NO_VALIDO", None)
    assert classify_response(404, "") == ("NO_ENCONTRADA", None)
    assert classify_response(410, "") == ("NO_ENCONTRADA", None)
    assert classify_response(429, "") == ("LIMITADO", None)
    assert classify_response(200, "<!DOCTYPE html><html>mantenimiento</html>") == ("HTML", None)
    assert classify_response(500, "boom") == ("ERROR", None)
    assert classify_response(200, '{"otra": "cosa"}')[0] == "JSON_SIN_ARTICULOS"


def test_law_url_is_closed_to_user_input():
    assert law_url("leyes", "18331", 2008) == "https://www.impo.com.uy/bases/leyes/18331-2008"
    for bad in [("leyes", "18331", 200), ("leyes", "18331/../x", 2008), ("leyes", "-5", 2008),
                ("https://evil.example", "1", 2008), ("../../etc", "1", 2008), ("resoluciones", "1", 2008)]:
        with pytest.raises(ValueError):
            law_url(*bad)


# ------------------------------------------------------------------ descarga, identidad y caché

def test_fetch_ok_and_url():
    get = FakeIMPO({("leyes", 18331, 2008): law_json(18331, 2008, "PROTECCION DE DATOS")})
    r = fetch_law("leyes", 18331, 2008, get=get)
    assert r.ok and r.law["nombreNorma"] == "PROTECCION DE DATOS" and r.fetched_at
    assert get.calls == [("https://www.impo.com.uy/bases/leyes/18331-2008", {"json": "true"})]


def test_fetch_identity_mismatch_is_not_accepted_nor_cached(tmp_path):
    get = FakeIMPO({("leyes", 18331, 2008): law_json(999, 2008)})
    cache = DiskCache(tmp_path)
    r = fetch_law("leyes", 18331, 2008, get=get, cache=cache)
    assert r.kind == "IDENTIDAD_NO_COINCIDE" and not r.ok and "999" in r.error
    assert not list(tmp_path.glob("*"))


def test_network_error_and_unexpected_html_are_not_cached(tmp_path):
    cache = DiskCache(tmp_path)
    r = fetch_law("leyes", 1, 2008, get=FakeIMPO(raises=TimeoutError("lento")), cache=cache)
    assert r.kind == "RED" and "TimeoutError" in r.error
    html = lambda url, params=None, timeout=30: Response(200, "text/html", "<html>mantenimiento</html>", url)  # noqa: E731
    assert fetch_law("leyes", 1, 2008, get=html, cache=cache).kind == "HTML"
    assert not list(tmp_path.glob("*"))


def test_cache_hit_ttl_negative_and_refresh(tmp_path):
    clock = [1_000_000.0]
    cache = DiskCache(tmp_path, ttl_hours=72, negative_ttl_hours=24, now=lambda: clock[0])
    get = FakeIMPO({("leyes", 18331, 2008): law_json(18331, 2008)})

    assert not fetch_law("leyes", 18331, 2008, get=get, cache=cache).from_cache
    assert fetch_law("leyes", 18331, 2008, get=get, cache=cache).from_cache and len(get.calls) == 1

    assert fetch_law("leyes", 18331, 2008, get=get, cache=cache, refresh=True).from_cache is False
    assert len(get.calls) == 2

    clock[0] += 71 * 3600                                         # dentro del TTL
    assert fetch_law("leyes", 18331, 2008, get=get, cache=cache).from_cache
    clock[0] += 2 * 3600                                          # vencido
    assert not fetch_law("leyes", 18331, 2008, get=get, cache=cache).from_cache

    # «no existe» se recuerda menos tiempo
    fetch_law("leyes", 18331, 2007, get=get, cache=cache)
    n = len(get.calls)
    assert fetch_law("leyes", 18331, 2007, get=get, cache=cache).from_cache and len(get.calls) == n
    clock[0] += 25 * 3600
    assert not fetch_law("leyes", 18331, 2007, get=get, cache=cache).from_cache


def test_corrupt_cache_file_is_ignored(tmp_path):
    cache = DiskCache(tmp_path)
    (tmp_path / "leyes_18331-2008.json.gz").write_bytes(b"no es gzip")
    get = FakeIMPO({("leyes", 18331, 2008): law_json(18331, 2008)})
    assert fetch_law("leyes", 18331, 2008, get=get, cache=cache).ok and len(get.calls) == 1
    stored = json.loads(gzip.decompress((tmp_path / "leyes_18331-2008.json.gz").read_bytes()))
    assert stored["kind"] == "JSON"


def test_decreto_ley_tries_both_known_routes():
    get = FakeIMPO({("decretos-leyes-originales", 14294, 1974): law_json(14294, 1974)})
    r = fetch_law("decretos-ley", 14294, 1974, get=get)
    assert r.ok and [c[0].split("/bases/")[1] for c in get.calls] == ["decretos-ley/14294-1974", "decretos-leyes-originales/14294-1974"]


# ------------------------------------------------------------------ año de una norma dada por su número

ANCHORS = [(17823, 2004), (18437, 2008), (19210, 2014), (19889, 2020)]


def test_year_candidates():
    assert year_candidates(18437, ANCHORS, 2026) == [2008]                    # ancla exacta
    c = year_candidates(18331, ANCHORS, 2026)
    assert 2008 in c[:2] and set(c) <= set(range(2004, 2009))                 # entre sus vecinas
    assert year_candidates(20500, ANCHORS, 2026)[0] >= 2021                   # por encima de lo conocido
    assert max(year_candidates(10000, ANCHORS, 2026)) <= 2004                 # por debajo
    assert year_candidates(18331, [], 2026) == [2026, 2025, 2024, 2023, 2022, 2021]
    assert len(year_candidates(18331, ANCHORS, 2026, limit=3)) == 3


def test_year_candidates_with_the_real_known_laws():
    nodes = pd.read_parquet(ROOT / "data" / "nodes_metadata.parquet")
    anchors = anchors_from_nodes(nodes["norm_id"])
    assert len(anchors) > 30
    assert year_candidates(9155, anchors, 2026)[:6].count(1933) == 1          # el Código Penal (Ley 9.155, 1933)


def test_anchors_from_nodes_only_laws_and_decree_laws():
    ids = ["LEYES-18437-2008", "DECRETOS-LEYES-14294-1974", "DECRETOS-283-2020", "CODIGO-PENAL-9155-1933", "TOCAF2012-150-2012"]
    assert sorted(anchors_from_nodes(ids)) == [(14294, 1974), (18437, 2008)]


def test_find_law_with_year_is_one_request():
    get = FakeIMPO({("leyes", 18331, 2008): law_json(18331, 2008)})
    out = find_law("leyes", 18331, 2008, get=get)
    assert out.result.ok and out.year == 2008 and len(get.calls) == 1


def test_find_law_discovers_the_year():
    get = FakeIMPO({("leyes", 18331, 2008): law_json(18331, 2008)})
    out = find_law("leyes", 18331, None, anchors=[(17823, 2004), (18437, 2008)], get=get)
    assert out.result.ok and out.year == 2008
    assert [t["year"] for t in out.tries][-1] == 2008 and len(get.calls) <= 3
    assert all(t["kind"] == "ACCESO_NO_VALIDO" for t in out.tries[:-1])


def test_find_law_gives_up_after_max_attempts_and_reports_it():
    get = FakeIMPO({})
    out = find_law("leyes", 18331, None, anchors=[(17823, 2004), (19889, 2020)], get=get, max_attempts=3)
    assert not out.result.ok and out.year is None and len(get.calls) == 3
    assert out.result.kind == "ACCESO_NO_VALIDO"


def test_find_law_stops_at_the_first_network_error():
    get = FakeIMPO(raises=ConnectionError("sin red"))
    out = find_law("leyes", 18331, None, anchors=ANCHORS, get=get)
    assert out.result.kind == "RED" and len(get.calls) == 1 and out.year is None


def test_find_law_stops_when_rate_limited():
    out = find_law("leyes", 18331, None, anchors=ANCHORS, get=FakeIMPO(status=429))
    assert out.result.kind in {"LIMITADO", "ACCESO_NO_VALIDO"}       # 429 con la página de acceso se lee como acceso; sin ella, LIMITADO


def test_cached_probes_do_not_count_as_new_requests(tmp_path):
    """Los años ya descartados (en caché) no gastan el cupo de pedidos nuevos."""
    cache = DiskCache(tmp_path)
    anchors = [(17823, 2004), (18437, 2008)]
    get = FakeIMPO({("leyes", 18331, 2005): law_json(18331, 2005)})            # año poco probable: aparece 4.º
    first = find_law("leyes", 18331, None, anchors=anchors, get=get, cache=cache, max_attempts=6)
    assert first.result.ok and first.year == 2005 and len(first.tries) == 4
    (tmp_path / "leyes_18331-2005.json.gz").unlink()                          # que el año correcto vuelva a pedirse
    before = len(get.calls)
    again = find_law("leyes", 18331, None, anchors=anchors, get=get, cache=cache, max_attempts=1)
    assert again.result.ok and again.year == 2005
    assert len(get.calls) - before == 1                                       # 3 descartes de caché + 1 pedido nuevo
    assert [t["from_cache"] for t in again.tries] == [True, True, True, False]


def test_decreto_needs_a_year():
    with pytest.raises(ValueError, match="año"):
        find_law("decretos", 283, None, get=FakeIMPO())


# ------------------------------------------------------------------ lo que escribe el usuario

@pytest.mark.parametrize("text,expected", [
    ("Ley 18.331", ("leyes", "18331", None)),
    ("ley N° 18.331", ("leyes", "18331", None)),
    ("18331", ("leyes", "18331", None)),
    ("ley 18331 de 2008", ("leyes", "18331", "2008")),
    ("Ley 18331/2008", ("leyes", "18331", "2008")),
    ("ley 18331-2008", ("leyes", "18331", "2008")),
    ("Ley Nº 19.889 de 09/07/2020", ("leyes", "19889", "2020")),
    ("decreto 283/020", ("decretos", "283", "2020")),
    ("Decreto N° 500/991", ("decretos", "500", "1991")),
    ("decreto 283/2020", ("decretos", "283", "2020")),
    ("Decreto-Ley 14.294", ("decretos-ley", "14294", None)),
    ("decreto ley 14294 de 1974", ("decretos-ley", "14294", "1974")),
    ("https://www.impo.com.uy/bases/leyes/18331-2008", ("leyes", "18331", "2008")),
    ("https://impo.com.uy/bases/decretos/283-2020/5?json=true", ("decretos", "283", "2020")),
    ("/bases/leyes/18437-2008", ("leyes", "18437", "2008")),
])
def test_parse_query_ok(text, expected):
    q = parse_query(text)
    assert (q.route, q.number, q.year) == expected


def test_parse_query_kind_from_selector():
    assert parse_query("283/2020", kind="decreto").route == "decretos"
    assert parse_query("decreto 283/2020", kind="ley").route == "decretos"      # lo escrito manda sobre el selector


@pytest.mark.parametrize("text,fragment", [
    ("", "Escribí"), ("   ", "Escribí"), ("ley", "número"), ("decreto 283/20", "4 dígitos"),
    ("https://evil.example/bases/leyes/18331-2008", "no es de una norma de IMPO"),
    ("https://www.impo.com.uy/", "no es de una norma de IMPO"),
    ("https://www.impo.com.uy/bases/resoluciones/22-2025", "solo se admiten"),
    ("https://www.impo.com.uy/bases/codigo-penal/9155-1933", "solo se admiten"),
    ("ley 18331 de 1500", "plausible"), ("ley 1234567", "no es válido"),
])
def test_parse_query_errors(text, fragment):
    with pytest.raises(ValueError, match=fragment):
        parse_query(text)


def test_parse_query_never_builds_a_foreign_url():
    """Cualquier cosa que salga de parse_query produce una URL de IMPO o falla."""
    for text in ["ley 1", "http://localhost:8501/bases/leyes/1-2000", "ley 18331/../../x", "ley 18331\n http://evil", "decreto 1/999"]:
        try:
            q = parse_query(text)
        except ValueError:
            continue
        if q.year:
            assert law_url(q.route, q.number, q.year).startswith("https://www.impo.com.uy/bases/")


# ------------------------------------------------------------------ ritmo

def test_throttle_waits_only_the_remaining_time():
    now, slept = [100.0], []
    th = Throttle(1.0, clock=lambda: now[0], sleep=lambda s: (slept.append(round(s, 3)), now.__setitem__(0, now[0] + s)))
    assert th.wait() == 0.0                       # primera vez: no espera
    now[0] += 0.4
    assert th.wait() == pytest.approx(0.6)        # pasaron 0.4 s: espera lo que falta
    now[0] += 5
    assert th.wait() == 0.0                       # pasó de sobra
    assert slept == [0.6]


def test_request_budget_caps_requests_per_window():
    now = [0.0]
    budget = RequestBudget(max_requests=3, window_seconds=100, clock=lambda: now[0])
    for _ in range(3):
        budget.check()
    with pytest.raises(RuntimeError, match="máximo de 3 consultas"):
        budget.check()
    now[0] += 101                                   # pasó la ventana
    budget.check()


def test_budget_error_is_reported_as_network_kind_not_raised():
    def exhausted(url, params=None, timeout=30):
        raise RuntimeError("Se alcanzó el máximo de 3 consultas por hora a IMPO desde este servidor. Probá más tarde.")
    r = fetch_law("leyes", 18331, 2008, get=exhausted)
    assert r.kind == "RED" and "máximo" in r.error
