"""Prueba diferencial: el módulo impo_engine debe dar EXACTAMENTE lo mismo que el notebook v2.2.5.

El notebook (reference/impoengine_v2_2_5.ipynb) es la referencia; se ejecuta fuera de Colab con las mismas
entradas. Si un día se cambia el extractor, se cambia el notebook, se regenera el módulo
(tools/port_notebook.py) y esta prueba dice si algo se movió.
"""
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from nbrun import run_notebook_cells  # noqa: E402

from impo_engine import extract_law  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
NB = ROOT / "reference" / "impoengine_v2_2_5.ipynb"
CORPUS = ROOT / "tests" / "fixtures" / "ley_19889_corpus.json"

pytestmark = pytest.mark.skipif(not NB.exists(), reason="falta el notebook de referencia")


def run_reference(tmp_path, law, number="19889", year="2020"):
    (tmp_path / f"ley_{number}.json").write_text(json.dumps(law, ensure_ascii=False), encoding="utf-8")
    patches = {}
    if (number, year) != ("19889", "2020"):
        patches = {1: [('NORM_NUMBER = "19889"', f'NORM_NUMBER = "{number}"'), ('NORM_YEAR   = "2020"', f'NORM_YEAR   = "{year}"')]}
    return run_notebook_cells(NB, tmp_path, cells=[1, 2, 3, 4, 5, 6, 7],
                              overrides_after={1: {"USE_HTML_FALLBACK": False}}, patches=patches)


def assert_same(ns, result):
    for name, a, b in [
        ("candidatos", ns["df_candidates_v22"], result.candidates),
        ("alias", ns["df_id_aliases"], result.aliases),
        ("info por artículo", ns["df_article_info"], result.article_info),
    ]:
        pd.testing.assert_frame_equal(a.reset_index(drop=True), b.reset_index(drop=True), check_dtype=True, obj=name)
    assert len(ns["candidate_rows"]) == result.raw_candidates


def note(verb, body):
    return f'<b><font color="#0000FF">{verb}</font></b> {body}\r\n'


def link(path, label):
    return f'<a class="linkFicha" href="{path}" >\r\n{label}</a>'


# Casos a mano para las rutas que el corpus de la 19.889 no activa (banderas y direcciones).
EDGE = [
    {"nroArticulo": "1", "textoArticulo": "<p>Modifícase el artículo 5 del Código Penal de 04/12/1934.</p>"},
    {"nroArticulo": "2", "textoArticulo": "<p>Sustitúyese el artículo 7 del Código Penal Nº 9999.</p>"},
    {"nroArticulo": "3", "textoArticulo": "<p>Texto. (*)</p>",
     "notasArticulo": note("Este artículo dio nueva redacción a:",
                           "Código Rural de 14/06/1941 artículo " + link("/bases/codigo-rural/10024-1941/176", "176") + ".")},
    {"nroArticulo": "4", "textoArticulo": "<p>Modifícase el artículo 180 del Código Rural de 20/01/1950.</p>"},
    {"nroArticulo": "5", "textoArticulo": "<p>Texto. (*)</p>", "notasArticulo": "Ver: Ley Nº 19.800 de 05/01/2020 artículo 3.\r\n"},
    {"nroArticulo": "6", "textoArticulo": "<p>Texto. (*)</p>", "notasArticulo": "Ver: Ley Nº 19.924 de 18/12/2020 artículo 291.\r\n"},
    {"nroArticulo": "7", "textoArticulo": "<p>Texto. (*)</p>",
     "notasArticulo": "Ver: " + link("/bases/leyes/19900-2020/3", "Ley Nº 19.900 artículo 3") + ".\r\n"},
    {"nroArticulo": "8", "textoArticulo": "<p>Texto. (*)</p>", "notasArticulo": note("Redacción dada por:", "Ley Nº 18.000 de 01/01/2007 artículo 5.")},
    {"nroArticulo": "9", "textoArticulo": "<p>De acuerdo con la Ley Nº 19.889, se aplicará lo dispuesto.</p>"},
    {"nroArticulo": "10", "textoArticulo": "<p>Texto. (*)</p>",
     "notasArticulo": "Ver: " + link("/bases/base-inventada/150-2012/19_T1", "Norma de una base nueva") + ".\r\n"},
    {"nroArticulo": "11", "textoArticulo": "<p>Según la Ley Nº 20.446 de 16/12/2025 artículo 4, se dispone.</p>"},
    {"nroArticulo": "12", "textoArticulo": "<p>Texto.</p>", "urlReferenciasArticulo": "/bases/leyes/19000-2012/5"},
    {"nroArticulo": "13", "secArticulo": "BIS", "textoArticulo": "<p>Derógase el artículo 36 BIS de la Ley Nº 18.437, de 12 de diciembre de 2008.</p>"},
    {"nroArticulo": "14", "textoArticulo": "<p>Conforme al Decreto Nº 338/996 artículo 5 y a la Ley Nº 18.083 de 27.12.006, arts. 30° a 32°.</p>"},
    {"nroArticulo": "15", "textoArticulo": "<p>Deróganse los artículos 55 y 56 de la Ley N° 19.293, de 19 de diciembre de 2014 (Código del Proceso Penal).</p>"},
    {"nroArticulo": "16", "textoArticulo": "<p>Texto. (*)</p>",
     "notasArticulo": note("Reglamentado por:", "Decreto Nº 63/021 de 18/02/2021.") + note("Derogado/s por:", "Ley Nº 20.446 de 16/12/2025 artículo 24 .")},
    {"nroArticulo": "17", "textoArticulo": "<p>Ver en esta norma. (*)</p>", "notasArticulo": "Ver en esta norma, artículo: 7 (vigencia).\r\n"},
    {"nroArticulo": "18", "textoArticulo": "<p>Texto sin ninguna cita.</p>"},
    {"nroArticulo": "19", "textoArticulo": "<p>Prorróganse los plazos de la Ley Nº 19.043 de 28/12/2012 artículo 32.</p>"},
    {"nroArticulo": "20", "textoArticulo": "<p>Se aplicará el reglamento y la prórroga previstos; el Código del Proceso Penal.</p>"},
]


def edge_law(number="19889", year=2020, promulgation="09/07/2020"):
    return {"tipoNorma": "Ley", "nroNorma": number, "anioNorma": year, "fechaPromulgacion": promulgation,
            "fechaPublicacion": "14/07/2020", "nombreNorma": "NORMA DE PRUEBA", "articulos": [dict(a) for a in EDGE]}


def test_corpus_19889_identico_al_notebook(tmp_path):
    law = json.loads(CORPUS.read_text(encoding="utf-8"))
    assert_same(run_reference(tmp_path, law), extract_law(law, "leyes", 19889, 2020))


def test_casos_a_mano_identicos_al_notebook(tmp_path):
    law = edge_law()
    assert_same(run_reference(tmp_path, law), extract_law(law, "leyes", 19889, 2020))


def test_casos_a_mano_activan_las_rutas_que_el_corpus_no_cubre():
    """Si un caso deja de activar su bandera, la comparación anterior dejaría de proteger esa ruta."""
    res = extract_law(edge_law(), "leyes", 19889, 2020)
    flags = set(res.candidates["review_flags"].str.split("|").explode().dropna()) - {""}
    expected = {
        "AÑO_NO_COINCIDE_CATALOGO", "NUMERO_NO_COINCIDE_CATALOGO", "AÑO_TEXTO_DIFIERE_DE_HREF",
        "DIRECCION_CONFIRMADA_POR_FECHA", "DIRECCION_POR_FECHA", "MISMO_AÑO_REVISAR_DIRECCION",
        "DIRECCION_IMPOSIBLE_REVISAR", "POSIBLE_AUTORREFERENCIA", "RUTA_IMPO_NO_CATALOGADA",
        "ANACRONISMO_REVISAR", "AÑO_INFERIDO_CONVENCION_IMPO", "SIN_CONTEXTO",
    }
    assert expected <= flags, sorted(expected - flags)
    assert {"INTERNA", "REVISAR_CONFLICTO"} <= set(res.candidates["quality_status"])


def test_otra_ley_de_origen_identica_al_notebook(tmp_path):
    """El contexto (número/año/fecha de la norma de origen) viaja bien: autorreferencias de OTRA ley."""
    law = edge_law(number="18331", year=2008, promulgation="11/08/2008")
    law["articulos"] += [
        {"nroArticulo": "21", "textoArticulo": "<p>Conforme a la Ley Nº 18.331 de 11/08/2008 artículo 5, se dispone.</p>"},
        {"nroArticulo": "22", "textoArticulo": "<p>Lo previsto en esta ley y en la Ley Nº 18.331.</p>"},
        {"nroArticulo": "23", "textoArticulo": "<p>Texto. (*)</p>", "notasArticulo": "Ver en esta norma, artículo: 9.\r\n"},
    ]
    assert_same(run_reference(tmp_path, law, "18331", "2008"), extract_law(law, "leyes", 18331, 2008))


def test_corpus_con_orden_de_articulos_alterado_identico_al_notebook(tmp_path):
    law = json.loads(CORPUS.read_text(encoding="utf-8"))
    law["articulos"] = law["articulos"][::-1]
    assert_same(run_reference(tmp_path, law), extract_law(law, "leyes", 19889, 2020))


def test_generated_modules_are_exactly_what_the_generator_produces(tmp_path):
    """Los cinco módulos generados no se editan a mano: se regeneran desde los notebooks y deben coincidir byte a byte."""
    import shutil
    import subprocess

    nb_grafo = ROOT / "reference" / "impoengine_grafo_v1_1.ipynb"
    if not nb_grafo.exists():
        pytest.skip("falta el notebook de referencia del grafo")
    (tmp_path / "tools").mkdir()
    shutil.copy(ROOT / "tools" / "port_notebook.py", tmp_path / "tools" / "port_notebook.py")
    subprocess.run([sys.executable, str(tmp_path / "tools" / "port_notebook.py"), str(NB), str(nb_grafo)],
                   check=True, capture_output=True)
    for name in ("text", "rules", "extract", "consolidate", "graph"):
        fresh = (tmp_path / "impo_engine" / f"{name}.py").read_text(encoding="utf-8")
        assert fresh == (ROOT / "impo_engine" / f"{name}.py").read_text(encoding="utf-8"), f"{name}.py fue editado a mano"
