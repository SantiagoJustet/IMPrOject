"""
Genera el paquete impo_engine/ a partir de impoengine_v2_2_5.ipynb.

Copia el código de las celdas 3, 4, 5 y 7 del notebook y aplica SOLO sustituciones mecánicas:
las variables globales de la norma (SOURCE_KEY, SOURCE_NORM_ID, NORM_NUMBER, NORM_YEAR, SOURCE_URL,
candidate_rows) pasan a ser un contexto (`ctx`) y la celda 7, que era un script, queda dentro de una función.
La lógica no se reescribe. tests/test_engine_differential.py comprueba que el módulo y el notebook dan
resultados idénticos.

Uso:  python tools/port_notebook.py ruta/al/impoengine_v2_2_5.ipynb [ruta/al/impoengine_grafo_v1_1.ipynb]

Con el segundo argumento también genera impo_engine/graph.py (celda 2 del notebook del grafo).
"""
import json
import re
import sys
from pathlib import Path

NB = Path(sys.argv[1])
NB_GRAFO = Path(sys.argv[2]) if len(sys.argv) > 2 else None
OUT = Path(__file__).resolve().parents[1] / "impo_engine"
OUT.mkdir(exist_ok=True)

nb = json.load(open(NB, encoding="utf-8"))


def cell(i):
    return "\n".join(l for l in "".join(nb["cells"][i]["source"]).splitlines() if not l.strip().startswith("!")) + "\n"


def indent(text, n):
    pad = " " * n
    return "".join((pad + l if l.strip() else l) for l in text.splitlines(True))


def drop_prints(text, prefixes):
    """Quita las líneas print("...") de cierre de celda (mensajes de 'cargado')."""
    return "".join(l for l in text.splitlines(True) if not any(l.startswith(f'print("{p}') for p in prefixes))


HEADER = '''import hashlib
import json
import re
import time
import unicodedata
from collections import defaultdict
from urllib.parse import unquote, urljoin, urlparse

import pandas as pd
from bs4 import BeautifulSoup, NavigableString
'''

BANNER = '"""{what}\n\nGenerado por tools/port_notebook.py a partir de impoengine_v2_2_5.ipynb ({cells}).\nNo editar a mano: cambiar el notebook (o el script) y volver a generar; luego correr los tests.\n"""\n'

# ---------------- text.py (celda 3) ----------------
c3 = drop_prints(cell(3), ["Utilidades de lectura"])
c3 = c3.replace("def parse_impo_url(href, base=SOURCE_URL):", "def parse_impo_url(href, base=BASE_IMPO):")
assert "base=BASE_IMPO" in c3
(OUT / "text.py").write_text(
    BANNER.format(what="Utilidades de lectura: HTML, enlaces con posición, URLs de IMPO.", cells="celda 3")
    + HEADER + '\nBASE_IMPO = "https://www.impo.com.uy"\n\n' + c3, encoding="utf-8")

# ---------------- rules.py (celda 4 + constantes de las celdas 1 y 5) ----------------
c4 = drop_prints(cell(4), ["Catálogos, patrones"])
CONSTS = '''
# --- constantes de las celdas 1 y 5 del notebook ---
TEXT_FIELD = "textoArticulo"
NOTE_FIELDS = ["notasArticulo", "notasDelArticulo"]
REF_FIELDS = ["urlReferenciasArticulo", "referenciasAlArticulo"]
ALL_FIELDS = [TEXT_FIELD] + NOTE_FIELDS + REF_FIELDS

PREFIX_TO_TYPE = {
    "LEYES": "LEY",
    "DECRETOS": "DECRETO",
    "DECRETOS-LEYES": "DECRETO-LEY",
    "CODIGO-PENAL": "CODIGO",
}

'''
(OUT / "rules.py").write_text(
    BANNER.format(what="Catálogos, patrones y clasificador de relaciones.", cells="celda 4")
    + HEADER + "\nfrom .text import *  # noqa: F401,F403\n" + CONSTS + c4, encoding="utf-8")

# ---------------- extract.py (celda 5 -> clase Extractor) ----------------
c5 = cell(5)


def block(src, start_pat, end_pat):
    s = re.search(start_pat, src, re.M).start()
    e = re.search(end_pat, src[s + 1:], re.M).start() + s + 1 if end_pat else len(src)
    return src[s:e]


scan_fn = block(c5, r"^def scan_text_citations\(", r"^def process_text_citations\(")
add_fn = block(c5, r"^def add_candidate\(", r"^def scan_text_citations\(")
ptc_fn = block(c5, r"^def process_text_citations\(", r"^def process_links\(")
pl_fn = block(c5, r"^def process_links\(", r"^# -{20,}\n# RECORRIDO")
driver = block(c5, r"^article_info = \{\}", r"^df_article_info = ")


def methodize(code):
    code = re.sub(r"\bcandidate_rows\.append\(", "self.rows.append(", code)
    code = re.sub(r"\bSOURCE_NORM_ID\b", "self.ctx.source_norm_id", code)
    code = re.sub(r"\bSOURCE_KEY\b", "self.ctx.source_key", code)
    code = re.sub(r"\bNORM_NUMBER\b", "self.ctx.norm_number", code)
    code = re.sub(r"\bNORM_YEAR\b", "self.ctx.norm_year", code)
    code = re.sub(r"\bSOURCE_URL\b", "self.ctx.source_url", code)
    for name in ("add_candidate", "process_text_citations", "process_links"):
        code = re.sub(rf"(?<!def )(?<![\w.]){name}\(", f"self.{name}(", code)
    code = code.replace('parse_impo_url(link["href"])', 'parse_impo_url(link["href"], base=self.ctx.source_url)')
    return code


add_fn = add_fn.replace("def add_candidate(\n", "def add_candidate(\n    self,\n", 1)
ptc_fn = ptc_fn.replace("def process_text_citations(", "def process_text_citations(self, ", 1)
pl_fn = pl_fn.replace("def process_links(", "def process_links(self, ", 1)

# generalizar "LEY" -> tipo de la norma de origen (idéntico para leyes)
old_internal = '                target_type="LEY",\n                target_number=NORM_NUMBER,'
assert old_internal in ptc_fn, "bloque INTERNAL no encontrado"
ptc_fn = ptc_fn.replace(old_internal, '                target_type=self.ctx.norm_type,\n                target_number=NORM_NUMBER,')
old_self = 'if target_type == "LEY" and number == NORM_NUMBER:'
assert old_self in ptc_fn
ptc_fn = ptc_fn.replace(old_self, "if target_type == self.ctx.norm_type and number == NORM_NUMBER:")

driver = driver.replace('for article in tqdm(articles, desc="Extrayendo candidatos del JSON"):', "for article in articles:")
assert "tqdm" not in driver

methods = "".join(indent(methodize(m), 4) + "\n" for m in (add_fn, ptc_fn, pl_fn))
run_method = "    def run(self, articles):\n" + indent(methodize(driver), 8) + "\n        return article_info, fields_seen\n"

extract_py = (
    BANNER.format(what="Extracción de candidatos desde textoArticulo, notas y referencias del JSON.", cells="celda 5")
    + HEADER + "\nfrom .rules import *  # noqa: F401,F403\nfrom .text import *  # noqa: F401,F403\n\n\n"
    + scan_fn.rstrip() + "\n\n\nclass Extractor:\n"
    + '    """Una instancia por norma de origen (ctx)."""\n\n    def __init__(self, ctx):\n        self.ctx = ctx\n        self.rows = []\n\n'
    + methods + run_method
)
(OUT / "extract.py").write_text(extract_py, encoding="utf-8")

# ---------------- consolidate.py (celda 7 -> función) ----------------
c7 = cell(7)
cut = re.search(r"^# -{20,}\n# 6\. PANEL DE RESULTADOS", c7, re.M).start()
body = c7[:cut]
body = re.sub(r"\bprint\(", "log(", body)
body = re.sub(r"\bSOURCE_NORM_ID\b", "ctx.source_norm_id", body)
body = re.sub(r"\bSOURCE_KEY\b", "ctx.source_key", body)
body = re.sub(r"\bNORM_YEAR\b", "ctx.norm_year", body)
assert "display(" not in body and "tqdm" not in body
cons = (
    BANNER.format(what="Consolidación, dirección, calidad y tipo de grafo de los candidatos.", cells="celda 7, secciones 1 a 5")
    + HEADER + "\nfrom .rules import *  # noqa: F401,F403\nfrom .text import *  # noqa: F401,F403\n\n\n"
    + "def consolidate(candidate_rows, ctx, law, log=None):\n"
    + '    """Devuelve (df_candidates_v22, df_id_aliases). `law` es el JSON de la norma (usa fechaPromulgacion)."""\n'
    + "    log = log or (lambda *a, **k: None)\n"
    + indent(body, 4) + "\n    return df_candidates_v22, df_id_aliases\n"
)
(OUT / "consolidate.py").write_text(cons, encoding="utf-8")
print("generado:", sorted(p.name for p in OUT.glob("*.py")))


# ---------------- graph.py (notebook del grafo v1.1, celda 2) ----------------
if NB_GRAFO is not None:
    gnb = json.load(open(NB_GRAFO, encoding="utf-8"))
    g2 = "\n".join(l for l in "".join(gnb["cells"][2]["source"]).splitlines() if not l.strip().startswith("!")) + "\n"
    g2 = g2[g2.index("GRAPH_TYPES = "):]
    g2 = g2[: g2.index('print("Nodos:"')]

    def take(src, name):
        m = re.search(rf"^def {name}\(.*?(?=^\S)", src, re.M | re.S)
        assert m, name
        return m.group(0), src.replace(m.group(0), "", 1)

    helpers = ""
    for fn in ("parse_day", "year_of", "norm_url"):
        code, g2 = take(g2, fn)
        helpers += code.rstrip() + "\n\n\n"
    types_line = re.search(r"^GRAPH_TYPES = .*$", g2, re.M).group(0)
    g2 = g2.replace(types_line + "\n", "", 1)

    # --- extensiones explícitas (no cambian el resultado del notebook con sus mismas entradas) ---
    g2 = g2.replace('res = resolution.set_index("target_norm_key")',
                    'if resolution is None:\n    resolution = pd.DataFrame(columns=RESOLUTION_COLUMNS)\nres = resolution.set_index("target_norm_key")', 1)
    old = 'elif not verified and pd.isna(r["target_url"]):'
    assert old in g2
    g2 = g2.replace(old, 'elif not include_unverified and not verified and pd.isna(r["target_url"]):', 1)
    assert "df_evidence = pd.DataFrame(rows)" in g2 and "df_nodes = pd.DataFrame(nodes).astype(" in g2
    g2 = g2.replace("df_evidence = pd.DataFrame(rows)", "df_evidence = pd.DataFrame(rows, columns=EVIDENCE_COLUMNS)", 1)
    g2 = g2.replace("df_nodes = pd.DataFrame(nodes).astype(", "df_nodes = pd.DataFrame(nodes, columns=NODE_COLUMNS).astype(", 1)
    g2 = re.sub(r"\bSOURCE_NORM_ID\b", "ctx.source_norm_id", g2)
    g2 = re.sub(r"\bSOURCE_URL\b", "ctx.source_url", g2)

    graph_py = (
        '"""Tablas del grafo (nodos, aristas, evidencia, pendientes) a partir de los candidatos.\n\nGenerado por tools/port_notebook.py a partir de impoengine_grafo_v1_1.ipynb (celda 2).\nNo editar a mano: cambiar el notebook (o el script) y volver a generar; luego correr los tests.\n"""\n'
        + "import io\nimport re\nfrom datetime import datetime\nfrom typing import NamedTuple\n\nimport pandas as pd\n\n"
        + types_line + "\n\n"
        + 'EVIDENCE_COLUMNS = [\n    "relationship_id", "source_id", "target_id", "relationship_type", "relationship_type_detail",\n'
        + '    "actor_article", "affected_article", "promulgation_date", "publication_date", "date_source", "target_verified",\n'
        + '    "quality_status", "review_flags", "evidence_text", "source_field", "detection_method", "validation_status",\n]\n'
        + 'NODE_COLUMNS = ["norm_id", "title", "year", "thematic_category", "is_active", "url"]\n'
        + 'RESOLUTION_COLUMNS = [\n    "target_norm_key", "target_norm_id", "target_title", "resolved_url", "target_resolution_status",\n'
        + '    "target_promulgation_date", "target_publication_date",\n]\n\n\n'
        + helpers
        + "class GraphTables(NamedTuple):\n    nodes: pd.DataFrame\n    edges: pd.DataFrame\n    evidence: pd.DataFrame\n    pending: pd.DataFrame\n\n\n"
        + "def empty_tables():\n"
        + '    """Tablas vacías con sus columnas y tipos (norma sin relaciones operativas)."""\n'
        + '    nodes = pd.DataFrame(columns=NODE_COLUMNS).astype({"year": "Int32", "is_active": "boolean"})\n'
        + '    nodes["thematic_category"] = pd.Categorical(nodes["thematic_category"], categories=pd.Index([], dtype="string"))\n'
        + '    edges = pd.DataFrame(columns=["source_id", "target_id", "relationship_type", "promulgation_date"])\n'
        + '    edges["relationship_type"] = pd.Categorical(edges["relationship_type"], categories=GRAPH_TYPES)\n'
        + "    return GraphTables(nodes, edges, pd.DataFrame(columns=EVIDENCE_COLUMNS), pd.DataFrame(columns=[\"motivo\"]))\n\n\n"
        + "def build_graph_tables(candidates, law, ctx, resolution=None, include_unverified=False):\n"
        + '    """Candidatos consolidados -> nodos, aristas, evidencia y pendientes (contrato de fuentes.json).\n\n'
        + "    `resolution`: salida del resolutor (target_resolution_v1) o None. Sin resolutor ningún destino queda\n"
        + "    verificado: solo entran las relaciones con enlace oficial de IMPO, salvo `include_unverified=True`, que\n"
        + "    también deja pasar (marcadas target_verified=False) las que solo tienen identificador deducido del texto.\n"
        + "    Una norma sin relaciones operativas devuelve tablas vacías con sus columnas.\n"
        + '    """\n'
        + "    if candidates is None or len(candidates) == 0:\n        return empty_tables()\n\n"
        + "    # Mismas entradas que el notebook: todo texto, NaN para lo que falta (lectura de un CSV).\n"
        + "    edges = pd.read_csv(io.StringIO(candidates.to_csv(index=False)), dtype=str)\n"
        + indent(g2, 4) + "\n    return GraphTables(df_nodes, df_edges, df_evidence, df_pending)\n"
    )
    (OUT / "graph.py").write_text(graph_py, encoding="utf-8")
    print("generado también: graph.py")
