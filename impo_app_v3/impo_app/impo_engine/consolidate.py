"""Consolidación, dirección, calidad y tipo de grafo de los candidatos.

Generado por tools/port_notebook.py a partir de impoengine_v2_2_5.ipynb (celda 7, secciones 1 a 5).
No editar a mano: cambiar el notebook (o el script) y volver a generar; luego correr los tests.
"""
import hashlib
import json
import re
import time
import unicodedata
from collections import defaultdict
from urllib.parse import unquote, urljoin, urlparse

import pandas as pd
from bs4 import BeautifulSoup, NavigableString

from .rules import *  # noqa: F401,F403
from .text import *  # noqa: F401,F403


def consolidate(candidate_rows, ctx, law, log=None):
    """Devuelve (df_candidates_v22, df_id_aliases). `law` es el JSON de la norma (usa fechaPromulgacion)."""
    log = log or (lambda *a, **k: None)
    # ============================================================
    # IMPO ENGINE v2.2.4 — CELDA 7/10: CONSOLIDACIÓN Y CONTROL DE CALIDAD
    #
    # - Completa años faltantes SOLO desde el catálogo verificado y lo marca.
    # - Elimina candidatos sin artículo cuando la misma cláusula ya tiene
    #   uno con artículo (enlace oficial + texto de la misma nota).
    # - Orienta la arista solo cuando la dirección es explícita.
    # - Conserva evidencia, método y campo de origen de cada candidato.
    # ============================================================

    df = pd.DataFrame(candidate_rows).copy()

    if df.empty:
        raise RuntimeError("No hay candidatos. Revisar la celda 2 (campos del JSON).")

    # ------------------------------------------------------------
    # 1. COMPLETAR AÑOS DESDE CATÁLOGO (marcado)
    # ------------------------------------------------------------

    for idx, row in df.iterrows():

        if not is_blank(row["target_year"]) or is_blank(row["target_number"]):
            continue

        year = NORM_YEAR_CATALOG.get(
            (str(row["target_type"]), str(row["target_number"]))
        )

        if not year:
            continue

        prefix = TYPE_PREFIX.get(str(row["target_type"]))

        df.at[idx, "target_year"] = year
        df.at[idx, "target_norm_key"] = f'{row["target_number"]}-{year}'
        df.at[idx, "year_resolution_source"] = "CATALOGO_V211"

        if prefix:
            df.at[idx, "target_norm_id"] = f'{prefix}-{row["target_number"]}-{year}'

        flags = [f for f in str(row["review_flags"] or "").split("|") if f and f != "SIN_AÑO"]
        flags.append("AÑO_DE_CATALOGO")
        df.at[idx, "review_flags"] = "|".join(dict.fromkeys(flags))

    # Autorreferencias que solo se identificaron después del catálogo.
    self_mask = (df["target_norm_key"] == ctx.source_key) & (df["direction_status"] != "INTERNA")

    df.loc[self_mask, "direction_status"] = "INTERNA"
    df.loc[self_mask, "target_norm_id"] = ctx.source_norm_id

    # ------------------------------------------------------------
    # 1b. UN SOLO IDENTIFICADOR POR NORMA (nodo del grafo)
    # Un enlace oficial puede dar CODIGO-NINEZ-ADOLESCENCIA-17823-2004 y el
    # texto LEYES-17823-2004: es la misma norma (mismo número y año).
    # Se adopta el identificador derivado de la URL oficial más frecuente.
    # ------------------------------------------------------------

    official = df[
        df["detection_method"].isin(["IMPO_HREF", "HTML_PAGE_LINK"])
        & df["target_norm_key"].notna()
        & (df["target_norm_key"] != ctx.source_key)
    ]

    canonical_ids = (
        official.groupby("target_norm_key")["target_norm_id"]
        .agg(lambda s: s.value_counts().index[0])
    )

    alias_rows = []

    for key, canon in canonical_ids.items():

        mask = (df["target_norm_key"] == key) & (df["direction_status"] != "INTERNA")

        ids_seen = sorted(set(df.loc[mask, "target_norm_id"].dropna()))

        if len(ids_seen) > 1:
            alias_rows.append({
                "target_norm_key": key,
                "id_canonico": canon,
                "ids_observados": " | ".join(ids_seen),
                "filas": int(mask.sum())
            })

        df.loc[mask, "target_norm_id"] = canon

    df_id_aliases = pd.DataFrame(alias_rows)

    log("Normas con más de un identificador unificado:", len(df_id_aliases))

    # ------------------------------------------------------------
    # 1c. (v2.2.4) CÓDIGOS: ID APRENDIDO DE LOS ENLACES OFICIALES
    # Si IMPO enlazó /bases/codigo-rural/10024-1941/... en esta misma norma,
    # la cita de texto "Código Rural" (sin número) es esa misma norma.
    # Solo se aprende si la ruta tiene UNA sola norma en esta corrida.
    # Queda marcado ID_APRENDIDO_DE_HREF y nunca se considera validado.
    # El Código del Proceso Penal NO está aquí: hay dos y el texto debe traer el año.
    # ------------------------------------------------------------

    ROUTE_TO_CODE_NAME = {
        "codigo-civil": "codigo civil",
        "codigo-comercio": "codigo de comercio",
        "codigo-rural": "codigo rural",
        "codigo-general-proceso": "codigo general del proceso",
        "codigo-penal": "codigo penal",
        "codigo-tributario": "codigo tributario",
        "codigo-aduanero": "codigo aduanero",
        "codigo-aguas": "codigo de aguas",
    }

    official_now = df[
        df["detection_method"].isin(["IMPO_HREF", "HTML_PAGE_LINK"])
        & df["target_norm_key"].notna()
        & (df["target_norm_key"] != ctx.source_key)
    ]

    learned_codes = {}

    for route, code_name in ROUTE_TO_CODE_NAME.items():

        sub = official_now[official_now["target_route"] == route]
        keys = sub["target_norm_key"].unique()

        if len(keys) == 1:
            number, year = keys[0].split("-")
            learned_codes[code_name] = {
                "norm_id": sub["target_norm_id"].iloc[0],
                "key": keys[0], "number": number, "year": year, "route": route,
            }


    def _set_flags(index, add=(), remove=()):
        current = [f for f in str(df.at[index, "review_flags"] or "").split("|") if f and f not in remove]
        df.at[index, "review_flags"] = "|".join(dict.fromkeys(current + list(add)))


    learned_rows = 0

    code_names = df["target_reference_text"].map(normalize_text)

    for idx in df.index[(df["target_type"] == "CODIGO") & df["target_norm_id"].isna()]:

        info = learned_codes.get(code_names[idx])

        if not info:
            continue

        own_year = df.at[idx, "target_year"]

        if not is_blank(own_year) and str(own_year) != info["year"]:
            _set_flags(idx, add=["AÑO_TEXTO_DIFIERE_DE_HREF"])
            continue

        df.at[idx, "target_norm_id"] = info["norm_id"]
        df.at[idx, "target_norm_key"] = info["key"]
        df.at[idx, "target_number"] = info["number"]
        df.at[idx, "target_year"] = info["year"]
        df.at[idx, "target_route"] = info["route"]
        df.at[idx, "year_resolution_source"] = "HREF_OFICIAL_MISMA_NORMA"
        _set_flags(idx, add=["ID_APRENDIDO_DE_HREF"], remove=["CODIGO_SIN_CATALOGO"])
        learned_rows += 1

    log("Códigos aprendidos de enlaces oficiales:", sorted(learned_codes))
    log("Filas de texto resueltas con ese catálogo:", learned_rows)

    # ------------------------------------------------------------
    # 2. CLAVE DE REFERENCIA Y ABSORCIÓN DE CANDIDATOS SIN ARTÍCULO
    # ------------------------------------------------------------

    def make_ref_key(row):

        if not is_blank(row["target_norm_key"]):
            return row["target_norm_key"]

        return "SIN_ID::" + "|".join([
            str(row["target_type"]),
            str(row["target_number"]),
            normalize_text(row["target_reference_text"])
        ])


    df["ref_key"] = df.apply(make_ref_key, axis=1)

    df["_has_article"] = df["target_article"].notna()

    same_clause_has_article = df.groupby(
        ["source_article", "clause_id", "ref_key"],
        dropna=False
    )["_has_article"].transform("any")

    absorbed = (~df["_has_article"]) & same_clause_has_article

    log("Candidatos sin artículo absorbidos por otro de la misma cláusula:", int(absorbed.sum()))

    df = df[~absorbed].copy()

    # (v2.2.4) Una cita de texto y un enlace oficial de la MISMA cláusula, con
    # un solo candidato de cada tipo y distinto artículo (ej.: enlace .../176_A
    # con texto "artículo 176"): es la misma cita. Se conserva el artículo del
    # enlace oficial y el del texto queda en target_article_expression + bandera.
    folded = 0

    for _, grp in df.groupby(["source_article", "clause_id", "ref_key"], dropna=False):

        href_rows = grp[grp["detection_method"] == "IMPO_HREF"]
        text_rows = grp[grp["detection_method"].isin(["TEXT_CODE_CITATION", "TEXT_NORM_CITATION"])]

        if len(href_rows) != 1 or len(text_rows) != 1:
            continue

        href_article = href_rows["target_article"].iloc[0]
        t_idx = text_rows.index[0]
        text_article = df.at[t_idx, "target_article"]

        if is_blank(href_article) or is_blank(text_article) or href_article == text_article:
            continue

        df.at[t_idx, "target_article"] = href_article
        _set_flags(t_idx, add=["ARTICULO_HREF_DIFIERE_DEL_TEXTO"])
        folded += 1

    log("Citas de texto unidas a su enlace oficial (artículo distinto):", folded)

    # ------------------------------------------------------------
    # 2b. UNIFICAR CITAS DE UNA MISMA NORMA Y ARTÍCULO
    #  a) Un candidato sin artículo se une al único artículo que otra
    #     mención de la misma norma tiene en el mismo artículo de origen
    #     (ej.: "Agrégase al Código Penal..." + "artículo 89" en la nota).
    #     Si hay varios artículos posibles NO se adivina.
    #  b) Una simple REFERENCIA hereda tipo y dirección de otra mención
    #     operativa (MODIFICA, DEROGA...) de la misma norma y artículo.
    # ------------------------------------------------------------

    REL_PRIORITY = [
        "DEROGA", "SUSTITUYE", "AGREGA", "MODIFICA", "REGLAMENTA", "PRORROGA",
        "SUSPENDE", "INTERPRETA", "RATIFICA", "COMPLEMENTA",
        "REFERENCIA", "REFERENCIA_INTERNA"
    ]

    REL_RANK = {name: i for i, name in enumerate(REL_PRIORITY)}

    OPERATIVE = set(REL_PRIORITY[:10])

    expanded = 0
    kept_separate = 0

    for (src, ref), grp in df[~df["ref_key"].str.startswith("SIN_ID::")].groupby(["source_article", "ref_key"], dropna=False):

        articles_here = grp["target_article"].dropna().unique()

        if len(articles_here) == 1:

            types_with_article = set(grp.loc[grp["target_article"].notna(), "relationship_type"])

            for idx in grp.index[grp["target_article"].isna()]:

                rel = df.at[idx, "relationship_type"]

                # v2.2.4: solo se une si el tipo es compatible. En v2.2.1 el
                # "Sustitúyese el nombre del Capítulo II ... de la Ley 19.293"
                # (sin artículo) se pegaba al "agregó a: ... artículo 295-BIS".
                if rel == "REFERENCIA" or rel in types_with_article:
                    df.at[idx, "target_article"] = articles_here[0]
                    expanded += 1
                else:
                    kept_separate += 1


    def _best_operative(operative):
        # La nota oficial de IMPO manda sobre el verbo detectado en el texto.
        ranked = operative.assign(
            _note=(~operative["source_field"].isin(NOTE_FIELDS)).astype(int),
            _rank=operative["relationship_type"].map(REL_RANK)
        ).sort_values(["_note", "_rank"], kind="stable")
        return ranked.iloc[0]


    for _, grp in df.groupby(["source_article", "ref_key", "target_article"], dropna=False):

        operative = grp[grp["relationship_type"].isin(OPERATIVE)]

        if operative.empty:
            continue

        best = _best_operative(operative)

        weak = grp.index[grp["relationship_type"] == "REFERENCIA"]

        df.loc[weak, "relationship_type"] = best["relationship_type"]
        df.loc[weak, "direction_status"] = best["direction_status"]

    log("Candidatos sin artículo unidos a su artículo:", expanded)
    log("Candidatos sin artículo que NO se unieron (tipo distinto):", kept_separate)

    # ------------------------------------------------------------
    # 2c. (v2.2.4) CRONOLOGÍA
    # Una norma de 2020 no puede "citar hacia adelante" a una ley de 2026.
    # - Nota de IMPO + norma posterior: la norma posterior es la que actúa o
    #   cita -> DESTINO_A_ORIGEN (DIRECCION_POR_CRONOLOGIA).
    # - Texto del artículo + norma posterior: anacronismo -> revisar.
    # - Nota + mismo año: no se puede decidir solo con el año -> bandera.
    # ------------------------------------------------------------

    SRC_YEAR = int(ctx.norm_year)


    def _year_int(value):
        try:
            return int(str(value)[:4])
        except (TypeError, ValueError):
            return None


    target_years = df["target_year"].map(_year_int)

    acts_from_source = df["direction_status"].isin(["ORIGEN_A_DESTINO", "CITA_ORIGEN_A_DESTINO"])
    from_note = df["source_field"].isin(NOTE_FIELDS + REF_FIELDS)

    later = target_years.notna() & (target_years > SRC_YEAR) & acts_from_source
    reoriented_mask = later & from_note
    anachronism_mask = later & ~from_note
    same_year_mask = target_years.notna() & (target_years == SRC_YEAR) & acts_from_source & from_note

    for idx in df.index[reoriented_mask]:
        df.at[idx, "direction_status"] = "DESTINO_A_ORIGEN"
        _set_flags(idx, add=["DIRECCION_POR_CRONOLOGIA"])

    for idx in df.index[anachronism_mask]:
        _set_flags(idx, add=["ANACRONISMO_REVISAR"])

    # (v2.2.4) Mismo año: se decide con la fecha completa si se puede.
    # La fecha se toma de la propia fila o de otra mención de la misma norma
    # en el mismo artículo (el enlace oficial no trae fecha; el texto de la nota sí).
    SRC_DATE = parse_date_any(law.get("fechaPromulgacion"))

    log("Fecha de promulgación del origen (JSON):", repr(law.get("fechaPromulgacion")), "->", SRC_DATE)

    date_by_ref = {}

    for _i in df.index[df["target_date"].notna()]:
        date_by_ref.setdefault((df.at[_i, "source_article"], df.at[_i, "ref_key"]), df.at[_i, "target_date"])

    by_date_later = by_date_earlier = by_date_unknown = 0

    for idx in df.index[same_year_mask]:

        d = parse_date_any(df.at[idx, "target_date"]) or parse_date_any(
            date_by_ref.get((df.at[idx, "source_article"], df.at[idx, "ref_key"]))
        )

        if SRC_DATE and d and d > SRC_DATE:
            df.at[idx, "direction_status"] = "DESTINO_A_ORIGEN"
            _set_flags(idx, add=["DIRECCION_POR_FECHA"])
            by_date_later += 1
        elif SRC_DATE and d and d < SRC_DATE:
            _set_flags(idx, add=["DIRECCION_CONFIRMADA_POR_FECHA"])
            by_date_earlier += 1
        else:
            _set_flags(idx, add=["MISMO_AÑO_REVISAR_DIRECCION"])
            by_date_unknown += 1

    log("  Mismo año resueltos por fecha: destino posterior (reorientadas):", by_date_later,
          "| destino anterior (dirección confirmada):", by_date_earlier,
          "| sin resolver:", by_date_unknown)

    log("Filas reorientadas por cronología        :", int(reoriented_mask.sum()))
    log("Filas con anacronismo (texto)            :", int(anachronism_mask.sum()))
    log("Filas de nota del mismo año              :", int(same_year_mask.sum()))

    # (v2.2.5) Control: una norma ANTERIOR no puede actuar sobre la de origen.
    impossible = 0

    for idx in df.index[df["direction_status"] == "DESTINO_A_ORIGEN"]:

        year = _year_int(df.at[idx, "target_year"])
        d = parse_date_any(df.at[idx, "target_date"])

        if (year is not None and year < SRC_YEAR) or (d and SRC_DATE and d < SRC_DATE):
            _set_flags(idx, add=["DIRECCION_IMPOSIBLE_REVISAR"])
            impossible += 1

    log("Direcciones imposibles por fecha          :", impossible)

    # ------------------------------------------------------------
    # 3. CONSOLIDACIÓN
    # ------------------------------------------------------------

    METHOD_PRIORITY = {"IMPO_HREF": 0, "HTML_PAGE_LINK": 1}

    df["_priority"] = df["detection_method"].map(METHOD_PRIORITY).fillna(2)

    df = df.sort_values(["_priority"], kind="stable")

    df["_rt_src"] = df["relationship_type"].astype(str) + "@" + df["source_field"].astype(str)

    LOGICAL_KEY = [
        "source_norm_id", "source_article", "ref_key",
        "target_article", "direction_status"
    ]


    def first_valid(series):
        return next((v for v in series if not is_blank(v)), None)


    def join_unique(series, sep=" || "):
        return sep.join(dict.fromkeys(str(v) for v in series if not is_blank(v)))


    def join_flags(series):
        flags = []
        for value in series:
            flags.extend(f for f in str(value or "").split("|") if f)
        return "|".join(dict.fromkeys(flags))


    def best_relation(series):
        """Recibe 'TIPO@campo'. Si hay un tipo operativo desde una nota oficial, manda ese."""

        items = [s.rsplit("@", 1) for s in series]

        from_notes = [t for t, f in items if f in NOTE_FIELDS and t in OPERATIVE]

        pool = from_notes or [t for t, _ in items]

        return min(pool, key=lambda r: REL_RANK.get(r, 99))


    def all_relations(series):
        return " | ".join(sorted(set(series), key=lambda r: REL_RANK.get(r, 99)))


    df_candidates_v22 = (
        df.groupby(LOGICAL_KEY, dropna=False, sort=False)
        .agg(
            relationship_type=("_rt_src", best_relation),
            relationship_types_all=("relationship_type", all_relations),
            target_norm_id=("target_norm_id", first_valid),
            target_norm_key=("target_norm_key", first_valid),
            target_type=("target_type", first_valid),
            target_number=("target_number", first_valid),
            target_year=("target_year", first_valid),
            target_route=("target_route", first_valid),
            target_url=("target_url", first_valid),
            target_date=("target_date", first_valid),
            target_article_expression=("target_article_expression", first_valid),
            target_reference_text=("target_reference_text", lambda s: join_unique(s, " | ")),
            evidence_text=("evidence_text", join_unique),
            source_field=("source_field", lambda s: join_unique(s, " | ")),
            detection_method=("detection_method", lambda s: join_unique(sorted(set(s)), " | ")),
            year_resolution_source=("year_resolution_source", first_valid),
            review_flags=("review_flags", join_flags),
            validation_status=("validation_status", "first"),
        )
        .reset_index()
    )

    df_candidates_v22["relationship_id"] = df_candidates_v22.apply(
        lambda r: "IMPO22-" + hashlib.sha256(
            "|".join(str(r[k]) for k in LOGICAL_KEY + ["relationship_type"]).encode("utf-8")
        ).hexdigest()[:12],
        axis=1
    )

    # ------------------------------------------------------------
    # 3b. (v2.2.4) EL ENLACE OFICIAL CONFIRMA EL AÑO
    # Si una cita de texto sin año tomó el año del catálogo (o lo infirió por
    # convención) y el MISMO destino/artículo tiene un enlace oficial de IMPO,
    # el año ya viene en la URL: la bandera de inferencia deja de aplicar.
    # (v2.2.4 dejaba la fila en ID_INFERIDO_REVISAR aunque tuviera URL oficial.)
    # ------------------------------------------------------------

    YEAR_INFERENCE_FLAGS = {"AÑO_INFERIDO_CONVENCION_IMPO", "AÑO_DE_CATALOGO"}

    has_official = df_candidates_v22["detection_method"].str.contains(
        "IMPO_HREF|HTML_PAGE_LINK", na=False
    )

    confirmed_by_href = 0

    for idx in df_candidates_v22.index[has_official]:

        flags = [f for f in str(df_candidates_v22.at[idx, "review_flags"] or "").split("|") if f]

        if YEAR_INFERENCE_FLAGS & set(flags):
            flags = [f for f in flags if f not in YEAR_INFERENCE_FLAGS] + ["HREF_CONFIRMA_AÑO"]
            df_candidates_v22.at[idx, "review_flags"] = "|".join(dict.fromkeys(flags))
            df_candidates_v22.at[idx, "year_resolution_source"] = "URL_OFICIAL"
            confirmed_by_href += 1

    log("Filas cuyo año quedó confirmado por enlace oficial:", confirmed_by_href)

    # ------------------------------------------------------------
    # 4. ORIENTACIÓN DE LA ARISTA (solo si la dirección es explícita)
    # ------------------------------------------------------------

    def orient(row):

        target = row["target_norm_id"]

        if is_blank(target):
            return pd.Series([None, None])

        d = row["direction_status"]

        if d in {"ORIGEN_A_DESTINO", "CITA_ORIGEN_A_DESTINO"}:
            return pd.Series([row["source_norm_id"], target])

        if d == "DESTINO_A_ORIGEN":
            return pd.Series([target, row["source_norm_id"]])

        return pd.Series([None, None])   # INTERNA


    df_candidates_v22[["edge_from_id", "edge_to_id"]] = df_candidates_v22.apply(orient, axis=1)

    # ------------------------------------------------------------
    # 5. ESTADO DE CALIDAD (detección ≠ validación)
    # ------------------------------------------------------------

    def quality(row):

        flags = str(row["review_flags"] or "")

        if row["direction_status"] == "INTERNA":
            return "INTERNA"

        if is_blank(row["target_norm_id"]):
            return "DESTINO_PENDIENTE"

        if "NO_COINCIDE" in flags or "ANACRONISMO_REVISAR" in flags or "DIRECCION_IMPOSIBLE" in flags:
            return "REVISAR_CONFLICTO"

        if "AÑO_INFERIDO" in flags or "AÑO_DE_CATALOGO" in flags:
            return "ID_INFERIDO_REVISAR"

        if not is_blank(row["target_url"]):
            return "ID_Y_URL_OFICIAL"

        if "ID_APRENDIDO_DE_HREF" in flags:
            return "ID_APRENDIDO_DE_ENLACE"

        return "ID_COMPLETO_SIN_URL"


    df_candidates_v22["quality_status"] = df_candidates_v22.apply(quality, axis=1)

    # Forma del artículo tal como aparece en las URLs de IMPO (173_BIS)
    df_candidates_v22["target_article_slug"] = df_candidates_v22["target_article"].map(article_slug)

    # Tipo para el grafo (el informe original solo admite DEROGA / MODIFICA /
    # REGLAMENTA). El tipo fino se conserva en relationship_type.
    GRAPH_TYPE_MAP = {
        "DEROGA": "DEROGA",
        "MODIFICA": "MODIFICA", "SUSTITUYE": "MODIFICA", "AGREGA": "MODIFICA",
        "PRORROGA": "MODIFICA", "SUSPENDE": "MODIFICA",
        "REGLAMENTA": "REGLAMENTA",
        "REFERENCIA": "CITA", "INTERPRETA": "CITA", "COMPLEMENTA": "CITA",
        "RATIFICA": "CITA", "REFERENCIA_INTERNA": "INTERNA",
    }

    df_candidates_v22["graph_relationship_type"] = df_candidates_v22["relationship_type"].map(GRAPH_TYPE_MAP)

    def article_sort_key(value):

        m = re.match(r"\d+", str(value))

        return (0, int(m.group()), str(value)) if m else (1, 0, str(value))


    df_candidates_v22 = (
        df_candidates_v22
        .assign(_k=df_candidates_v22["source_article"].map(article_sort_key))
        .sort_values("_k", kind="stable")
        .drop(columns="_k")
        .reset_index(drop=True)
    )


    return df_candidates_v22, df_id_aliases
