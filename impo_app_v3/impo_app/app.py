"""
IMPO — Telaraña normativa (Etapa 2 de la arquitectura: lectura liviana de artefactos precalculados).

Ejecutar:  streamlit run app.py
Los datos salen de la carpeta data/ (los genera impoengine_grafo_v1_1.ipynb).
"""
import os
import tempfile
import time
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

import core
import live_data
from impo_engine import live as impo_live
from impo_engine import netdiag

DATA_DIR = Path(__file__).resolve().parent / "data"
CACHE_DIR = Path(os.environ.get("IMPO_CACHE_DIR", Path(tempfile.gettempdir()) / "impo_cache"))
LUC = "LEYES-19889-2020"

# Búsqueda en vivo: se puede apagar con IMPO_LIVE=0 (por ejemplo, hasta confirmar las condiciones de uso de IMPO).
LIVE_ENABLED = os.environ.get("IMPO_LIVE", "1") != "0"
try:
    SEARCH_COOLDOWN = float(os.environ.get("IMPO_SEARCH_COOLDOWN", "2"))
except ValueError:
    SEARCH_COOLDOWN = 2.0

st.set_page_config(page_title="IMPO · Telaraña normativa", page_icon="🕸️", layout="wide")


# ----------------------------------------------------------------------------
# Datos (caché: se leen una sola vez por sesión del servidor)
# ----------------------------------------------------------------------------

@st.cache_data(show_spinner=False)
def get_precomputed():
    return core.load_data(DATA_DIR)


@st.cache_resource(show_spinner=False)
def get_disk_cache(directory: str):
    """Una caché por carpeta (la carpeta entra en la clave de st.cache_resource)."""
    return impo_live.DiskCache(directory)


@st.cache_data(show_spinner=False, max_entries=24)
def get_network_html(dataset_id, types, years, verified_only, focus, _data):
    """`_data` no entra en la clave de la caché: la identifica `dataset_id`."""
    import viz

    ev = core.filter_evidence(_data["evidence"], types=list(types), years=years, verified_only=verified_only)
    G = core.build_graph(_data["nodes"], core.edges_from_evidence(ev))
    if focus:
        G = core.ego_subgraph(G, focus)
    if G.number_of_nodes() == 0:
        return None
    return viz.network_html(G, _data["metrics"], focus=focus)


def show_html(html: str, height: int) -> None:
    """Incrusta HTML propio (el grafo). `st.components.v1.html` está en desuso: se usa `st.iframe`."""
    if hasattr(st, "iframe"):
        st.iframe(html, height=height)
    else:                                                    # Streamlit antiguo
        import streamlit.components.v1 as components
        components.html(html, height=height, scrolling=False)


def when(iso: str | None) -> str:
    try:
        return datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").strftime("%d/%m/%Y %H:%M UTC")
    except (TypeError, ValueError):
        return "fecha desconocida"


try:
    precomputed = get_precomputed()
except Exception as exc:                                    # datos ausentes o mal formados
    st.error(f"No se pudieron cargar los datos de `data/`: {exc}")
    st.stop()


# ----------------------------------------------------------------------------
# Buscar otra ley (modo en vivo)
# ----------------------------------------------------------------------------

if LIVE_ENABLED:
    with st.sidebar:
        st.header("Buscar otra ley")
        kind_label = st.selectbox("Tipo de norma", ["Ley", "Decreto-Ley", "Decreto"], key="live_kind")
        live_text = st.text_input("Número o enlace de IMPO", key="live_text",
                                  placeholder="ej.: 18331 o 283/2020")
        live_year = st.text_input("Año (opcional en leyes)", key="live_year", max_chars=4,
                                  help="Si lo dejás vacío en una ley, se prueba con los años más probables. "
                                       "Un decreto siempre necesita año.")
        live_refresh = st.checkbox("Volver a descargar (ignorar la copia guardada)", key="live_refresh")
        if st.button("Construir grafo", key="live_go", type="primary"):
            if time.time() - st.session_state.get("live_last", 0.0) < SEARCH_COOLDOWN:
                st.warning("Esperá un par de segundos entre búsquedas.")
            else:
                st.session_state["live_last"] = time.time()
                anchors = impo_live.anchors_from_nodes(precomputed["nodes"]["norm_id"])
                with st.spinner("Consultando IMPO y armando el grafo…"):
                    try:
                        st.session_state["live"] = live_data.search_and_build(
                            live_text, kind_label.lower().replace(" ", "-"), live_year, anchors,
                            cache=get_disk_cache(str(CACHE_DIR)), refresh=live_refresh)
                        st.session_state.pop("live_error", None)
                    except live_data.LiveError as exc:
                        st.session_state["live_error"] = {"message": exc.message, "tries": exc.tries, "kind": exc.kind}
        err = st.session_state.get("live_error")
        if err:
            st.error(err["message"])
            if err["tries"]:
                with st.expander("Qué se consultó"):
                    st.dataframe(pd.DataFrame(err["tries"]), hide_index=True)

live = st.session_state.get("live") if LIVE_ENABLED else None
data = live["data"] if live else precomputed
live_mode = live is not None
dataset_id = (f"live:{live['meta']['route']}:{live['meta']['number']}-{live['meta']['year']}:{live['meta']['fetched_at']}"
              if live_mode else "precomputed")
HOME = live["meta"]["source_norm_id"] if live_mode else LUC

nodes, evidence, metrics = data["nodes"], data["evidence"], data["metrics"]
labels = nodes.set_index("norm_id")["label"]
titles = nodes.set_index("norm_id")["title"]
urls = nodes.set_index("norm_id")["url"]

VERIFIED_NAME = "enlace oficial de IMPO" if live_mode else "destino confirmado en IMPO"


def pretty(norm_id: str) -> str:
    """'Ley 18.437/2008 — LEY GENERAL DE EDUCACION' (para listas desplegables)."""
    t = titles.get(norm_id, "")
    return f"{labels.get(norm_id, norm_id)} — {t[:70]}" if t and not t.startswith("APROBADO POR") else labels.get(norm_id, norm_id)


# ----------------------------------------------------------------------------
# Encabezado y filtros
# ----------------------------------------------------------------------------

st.title("🕸️ Telaraña normativa — IMPO Uruguay")
st.warning(
    "**Relaciones candidatas.** Se detectaron automáticamente en las notas oficiales de IMPO y nadie las validó "
    "jurídicamente. El grafo registra **actos** (qué norma modificó, derogó o reglamentó a cuál), "
    "**no vigencia**: una norma puede haber sido modificada y luego repuesta.",
    icon="⚠️",
)

if live_mode:
    m = live["meta"]
    st.info(
        f"**Modo en vivo — {m['label']}.** Consultado en IMPO el {when(m['fetched_at'])}"
        f"{' (copia guardada)' if m['from_cache'] else ''}. Se muestra esta norma y las que se relacionan directamente con "
        "ella según sus propias notas. Las normas vecinas figuran por su identificador (no se consultó IMPO por cada una) "
        "y «verificado» significa que la nota oficial enlaza el destino.",
        icon="🔎",
    )
    if st.button("Volver a la Ley 19.889 (datos precalculados)", key="live_back"):
        st.session_state.pop("live", None)
        st.rerun()

with st.sidebar:
    st.header("Filtros")
    types = st.multiselect("Tipo de relación", core.GRAPH_TYPES, default=core.GRAPH_TYPES, key="flt_types",
                           help="Quién actúa sobre quién: DEROGA, MODIFICA (incluye agrega, sustituye y prorroga) o REGLAMENTA.")
    years_all = evidence["promulgation_date"].dt.year.dropna().astype(int)
    if years_all.empty:
        lo = hi = int(nodes["year"].max())
    else:
        lo, hi = int(years_all.min()), int(years_all.max())
    years = st.slider("Año de promulgación del acto", lo, hi, (lo, hi), key="flt_years") if lo < hi else (lo, hi)
    verified_only = st.checkbox(f"Solo destinos con {VERIFIED_NAME}" if live_mode else "Solo destinos confirmados en IMPO",
                                value=False, key="flt_verified",
                                help=("Deja afuera las relaciones cuyo destino solo se dedujo del texto, sin enlace oficial."
                                      if live_mode else "Deja afuera las relaciones cuyo destino el resolutor no pudo verificar."))
    st.divider()
    st.caption(f"Datos: {len(nodes)} normas · {len(data['edges'])} aristas · {len(evidence)} relaciones de artículo.")

ev = core.filter_evidence(evidence, types=types, years=years, verified_only=verified_only)
edge_rows = core.edges_from_evidence(ev)

tab_graph, tab_panel, tab_norm, tab_search, tab_about = st.tabs(
    ["Telaraña", "Radiografía legislativa", "Explorar una norma", "Buscar", "Acerca de los datos"]
)

# ----------------------------------------------------------------------------
# 1. Telaraña
# ----------------------------------------------------------------------------
with tab_graph:
    if ev.empty:
        st.info("Con estos filtros no queda ninguna relación. Ampliá los tipos o el rango de años.")
    else:
        present = sorted(set(edge_rows["source_id"]) | set(edge_rows["target_id"]), key=lambda n: labels.get(n, n))
        focus_pick = st.selectbox("Enfocar una norma (muestra solo ella y sus vecinas directas)",
                                  ["(todas)"] + present, format_func=lambda n: n if n == "(todas)" else pretty(n), key="graph_focus")
        focus = None if focus_pick == "(todas)" else focus_pick
        html = get_network_html(dataset_id, tuple(types), tuple(years), verified_only, focus, data)
        if html is None:
            st.info("Esa norma no tiene relaciones con los filtros actuales.")
        else:
            show_html(html, 700)
        st.caption(
            "Flecha: de la norma que **actúa** a la **afectada**. Color de la flecha: "
            "🔴 deroga · ⚪ modifica · 🟢 reglamenta. Color del nodo: 🔵 ley · 🟠 decreto · 🟣 decreto-ley · 🟢 código. "
            "El **área** del nodo es proporcional a su PageRank. Pasá el mouse para ver el detalle; arrastrá para mover."
        )
        st.caption(
            "Con una sola ley de origen el grafo es una estrella (la norma y sus vecinas directas): el PageRank describe "
            "esa forma, no la importancia jurídica relativa de las demás normas."
        )

# ----------------------------------------------------------------------------
# 2. Radiografía + simulador
# ----------------------------------------------------------------------------
with tab_panel:
    if ev.empty:
        st.info("Con estos filtros no queda ninguna relación.")
    else:
        k = core.kpis(nodes, edge_rows, ev)
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Normas en el grafo", k["normas"])
        c2.metric("Aristas (origen → destino → tipo)", k["aristas"])
        c3.metric("Relaciones de artículo", k["relaciones"])
        c4.metric("Destinos sin enlace oficial" if live_mode else "Destinos sin verificar", k["sin_verificar"])

        left, right = st.columns(2)
        with left:
            st.subheader("Normas más modificadas o derogadas")
            top = core.top_affected(ev, nodes, 10)
            if top.empty:
                st.caption("No hay modificaciones ni derogaciones con estos filtros.")
            else:
                import viz
                st.plotly_chart(viz.top_affected_figure(top), width="stretch")
                st.caption("Artículos distintos de cada norma que otras normas modifican o derogan.")
        with right:
            st.subheader("Actividad por año")
            import viz
            st.plotly_chart(viz.activity_figure(core.activity_by_year(ev)), width="stretch")
            st.caption("Año de promulgación de la norma que actúa.")

    st.divider()
    st.subheader("Simulador «efecto dominó»")
    st.caption(
        "**Hipótesis, no pronóstico.** Si se derogara una norma (o algunos artículos), ¿qué normas que la reglamentan "
        "quedarían sin su base? Usa todos los datos, sin los filtros de la barra lateral."
    )

    bases = sorted({n for n in evidence.loc[evidence["relationship_type"] == "REGLAMENTA", "target_id"]},
                   key=lambda n: labels.get(n, n))
    if not bases:
        st.info("No hay relaciones REGLAMENTA en los datos.")
    else:
        sim_norm = st.selectbox("Norma que se derogaría", bases, index=bases.index(HOME) if HOME in bases else 0,
                                format_func=pretty, key="sim_norm")
        mode = st.radio("Alcance", ["La norma completa", "Solo algunos artículos"], horizontal=True, key="sim_mode")
        picked = None
        if mode == "Solo algunos artículos":
            options = core.regulated_articles(evidence, sim_norm)
            picked = st.multiselect("Artículos que se derogarían (los que alguien reglamenta)", options,
                                    default=options[:1], key="sim_articles")
        if picked is not None and not picked:
            st.info("Elegí al menos un artículo.")
        else:
            res = core.domino(evidence, sim_norm, picked)
            a, b, c, e = st.columns(4)
            a.metric("Pierden toda su base", res["n_total"])
            b.metric("Pierden parte", res["n_partial"])
            c.metric("No determinable", res["n_undetermined"])
            e.metric("Dependen de las anteriores", res["n_chain"])
            if res["table"].empty:
                st.success(f"Ninguna norma registrada reglamenta {labels.get(sim_norm, sim_norm)} ({res['scope']}).")
            else:
                t = res["table"]
                shown = pd.DataFrame({
                    "Nivel": t["nivel"],
                    "Norma": t["norma"].map(lambda n: labels.get(n, n)),
                    "Título": t["norma"].map(lambda n: titles.get(n, "")),
                    "Grado": t["grado"],
                    "Artículos que reglamenta": t["articulos_que_reglamenta"],
                    "Artículos derogados que reglamenta": t["articulos_derogados_que_reglamenta"],
                    "Promulgación": t["fecha"].dt.strftime("%d/%m/%Y"),
                    "IMPO": t["norma"].map(lambda n: urls.get(n)),
                })
                st.dataframe(shown, hide_index=True, width="stretch",
                             column_config={
                                 "IMPO": st.column_config.LinkColumn("IMPO", display_text="abrir"),
                                 "Título": st.column_config.TextColumn("Título", width="large"),
                                 "Nivel": st.column_config.NumberColumn("Nivel", width="small"),
                                 "Grado": st.column_config.TextColumn("Grado", width="small"),
                             })
                st.download_button("Descargar tabla (CSV)", shown.to_csv(index=False).encode("utf-8-sig"),
                                   file_name=f"efecto_domino_{sim_norm}.csv", mime="text/csv")
            with st.expander("Cómo leer este resultado"):
                st.markdown(
                    "- **TOTAL**: todo lo que esa norma reglamenta de la derogada estaría dentro de lo derogado.\n"
                    "- **PARCIAL**: reglamenta además otros artículos que seguirían en pie.\n"
                    "- **NO DETERMINABLE**: reglamenta la norma sin indicar artículos; no se puede acotar.\n"
                    "- **CADENA**: reglamenta a una de las anteriores (nivel 2, 3…).\n"
                    "- Solo cuenta la relación REGLAMENTA registrada. No evalúa derogaciones tácitas, jurisprudencia "
                    "ni normas que no estén en el grafo."
                )

# ----------------------------------------------------------------------------
# 3. Explorar una norma
# ----------------------------------------------------------------------------
with tab_norm:
    options = sorted(nodes["norm_id"], key=lambda n: labels.get(n, n))
    pick = st.selectbox("Norma", options, index=options.index(HOME) if HOME in options else 0,
                        format_func=pretty, key="norm_pick")
    row = nodes.set_index("norm_id").loc[pick]
    m = metrics.set_index("norm_id").loc[pick]
    st.markdown(f"### {row['label']}")
    st.write(row["title"] or "(sin título)")
    cols = st.columns(4)
    cols[0].metric("Año", int(row["year"]))
    cols[1].metric("Actúan sobre ella", int(m["in_degree"]))
    cols[2].metric("Actúa sobre", int(m["out_degree"]))
    cols[3].metric("PageRank (posición)", f"{m['pagerank']:.3f} (#{int(m['pagerank_rank'])})")
    if isinstance(row["url"], str):
        st.link_button("Abrir en IMPO", row["url"])

    def relation_table(frame: pd.DataFrame, other: str) -> pd.DataFrame:
        return pd.DataFrame({
            "Norma": frame[other].map(lambda n: labels.get(n, n)),
            "Tipo": frame["relationship_type_detail"],
            "Artículo de quien actúa": frame["actor_article"],
            "Artículo afectado": frame["affected_article"],
            "Fecha": frame["promulgation_date"].dt.strftime("%d/%m/%Y"),
            ("Enlace oficial" if live_mode else "Destino verificado"): frame["target_verified"].map({True: "sí", False: "no"}),
            "Evidencia": frame["evidence_text"].map(lambda t: " ".join(str(t).split())[:300]),
        }).reset_index(drop=True)

    st.caption("Se aplican los filtros de la barra lateral.")
    acts = ev[ev["source_id"] == pick]
    received = ev[ev["target_id"] == pick]
    st.markdown(f"**{row['label']} actúa sobre otras normas** ({len(acts)} relaciones)")
    if acts.empty:
        st.caption("Ninguna con los filtros actuales.")
    else:
        st.dataframe(relation_table(acts.assign(_k=acts["affected_article"].map(core.article_sort_key))
                                    .sort_values(["target_id", "_k"]), "target_id"),
                     hide_index=True, width="stretch")
    st.markdown(f"**Otras normas actúan sobre {row['label']}** ({len(received)} relaciones)")
    if received.empty:
        st.caption("Ninguna con los filtros actuales.")
    else:
        st.dataframe(relation_table(received.assign(_k=received["affected_article"].map(core.article_sort_key))
                                    .sort_values(["source_id", "_k"]), "source_id"),
                     hide_index=True, width="stretch")

# ----------------------------------------------------------------------------
# 4. Buscar
# ----------------------------------------------------------------------------
with tab_search:
    st.caption(
        "Búsqueda por palabras en las notas oficiales que respaldan cada relación y en los nombres de las normas. "
        "Todavía **no** es la búsqueda semántica del proyecto: no busca en el texto de los artículos."
    )
    query = st.text_input("Buscar", key="search_query", placeholder="ej.: código penal · reglamentado por decreto · deróganse")
    if query.strip():
        found = core.search_evidence(evidence, nodes, query)
        if found.empty:
            st.info("Sin resultados. Probá con menos palabras.")
        else:
            st.write(f"{len(found)} resultado(s)" + (" (se muestran los 100 con más coincidencias)" if len(found) == 100 else ""))
            st.dataframe(pd.DataFrame({
                "Actúa": found["source_id"].map(lambda n: labels.get(n, n)),
                "Sobre": found["target_id"].map(lambda n: labels.get(n, n)),
                "Tipo": found["relationship_type_detail"],
                "Art. que actúa": found["actor_article"],
                "Art. afectado": found["affected_article"],
                "Evidencia": found["evidence_text"].map(lambda t: " ".join(str(t).split())[:300]),
            }).reset_index(drop=True), hide_index=True, width="stretch")

# ----------------------------------------------------------------------------
# 5. Acerca de
# ----------------------------------------------------------------------------
with tab_about:
    if live_mode:
        _m = live["meta"]
        about_scope = (f"Esta vista se construyó **en vivo** para la norma que buscaste ({_m['label']}, {_m['articles']} artículos): "
                       "se descargó su texto de IMPO y se leyeron sus notas oficiales y las citas de su texto. "
                       "No se consultó IMPO por cada norma vecina, por eso aparecen sin título.")
        about_unverified = "sin enlace oficial de IMPO"
    else:
        about_scope = ("Los datos precalculados cubren **una sola ley de origen** (la Ley 19.889, «LUC», 476 artículos) y las "
                       "normas que la modifican, la derogan o la reglamentan, o sobre las que ella actúa. Con la barra lateral "
                       "podés buscar otra ley.")
        about_unverified = "con destino sin verificar"
    st.markdown(
        f"""
**Qué es.** Un mapa de las relaciones entre normas uruguayas, reconstruido a partir de las notas oficiales
del banco de datos jurídico de IMPO. {about_scope}

**Qué contiene ahora.** {len(nodes)} normas, {len(data['edges'])} aristas y {len(evidence)} relaciones de artículo
({int((~evidence['target_verified']).sum())} {about_unverified}).

**Cómo leerlo**
- Una arista `DEROGA` o `MODIFICA` entre dos normas significa que afecta **algún artículo**, no la norma entera.
  El detalle por artículo está en «Explorar una norma».
- `MODIFICA` incluye agregar, sustituir y prorrogar. El tipo exacto figura en la columna «Tipo».
- La fecha es la de **promulgación** de la norma que actúa (decisión provisoria del proyecto).
- Si el texto deroga «el literal G) del artículo 21», figura afectado el artículo 21; el literal está en la evidencia.
- El grafo no sabe de **vigencia**. IMPO la anota artículo por artículo (por ejemplo «Derogado/s por…» o
  «Ver vigencia»), pero esta versión todavía no la procesa: una norma pudo ser modificada y luego derogada o repuesta.
- `thematic_category` e `is_active` están vacíos: ninguna fuente procesada los da.

**Qué no hace todavía.** Búsqueda semántica en el texto de los artículos, más normas de origen, vigencia, categorías temáticas.

**Código y datos abiertos:** el código de extracción y los notebooks están en el repositorio del proyecto.

**Fuente de los datos.** IMPO (Centro de Información Oficial), Banco de Datos Jurídico Normativo, publicado por IMPO como datos
abiertos (<https://www.impo.com.uy/datos-abiertos/>). Proyecto independiente: no está afiliado a IMPO ni cuenta con su aval.
Las normas oficiales son las que figuran en impo.com.uy; este mapa es una herramienta de exploración.

**Licencia y condiciones de uso.** La [Licencia de Datos Abiertos de Uruguay](https://www.gub.uy/agencia-gobierno-electronico-sociedad-informacion-conocimiento/comunicacion/publicaciones/licencia-datos-abiertos-uruguay-0)
es la que corresponde a los datos abiertos del Estado. Este proyecto **todavía no confirmó** con IMPO qué condiciones aplican
exactamente a este uso (las «Condiciones de Uso» de su sitio web son más restrictivas que la licencia de datos abiertos).
Hasta aclararlo, se cita siempre la fuente, se conserva el sentido de las notas y la búsqueda en vivo hace pocas consultas,
con copia guardada y un ritmo mínimo entre pedidos.
"""
    )

    with st.expander("Diagnóstico: ¿responde IMPO desde este servidor?"):
        st.caption(
            "Prueba por etapas (nombre → conexión → cifrado → pedido → el mismo código que usa la búsqueda) y lo compara con "
            "otros sitios y con la IP de salida de este servidor. Puede tardar hasta un minuto si IMPO no contesta. No guarda "
            "nada. Si falla, copiá el resultado completo (el bloque de abajo) y pasáselo a quien mantiene el proyecto."
        )
        if st.button("Probar conexión con IMPO", key="probe_impo_btn"):
            with st.spinner("Probando la conexión con IMPO…"):
                report = netdiag.run_diagnostic()
            headline, *details = report["summary"]
            (st.success if report["verdict"] == "TODO_OK" else st.error)(f"**{report['verdict']}** — {headline}")
            for line in details:
                st.write("• " + line)
            import json
            st.code(json.dumps(report, ensure_ascii=False, indent=2), language="json")
