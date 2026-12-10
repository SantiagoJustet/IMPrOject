"""Extracción de candidatos desde textoArticulo, notas y referencias del JSON.

Generado por tools/port_notebook.py a partir de impoengine_v2_2_5.ipynb (celda 5).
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


def scan_text_citations(text):
    """Devuelve las citas ordenadas por posición."""

    hits = []

    for m in NORM_RE.finditer(text):
        hits.append(("NORM", m))

    for m in CODE_RE.finditer(text):
        hits.append(("CODE", m))

    for m in INTERNAL_RE.finditer(text):
        hits.append(("INTERNAL", m))

    hits.sort(key=lambda h: h[1].start())

    return hits


class Extractor:
    """Una instancia por norma de origen (ctx)."""

    def __init__(self, ctx):
        self.ctx = ctx
        self.rows = []

    def add_candidate(
        self,
        article_number,
        source_field,
        scope,
        text,
        start,
        end,
        detection_method,
        target_type=None,
        target_number=None,
        target_year=None,
        target_norm_id=None,
        target_route=None,
        target_article=None,
        target_article_expression=None,
        article_position=None,
        target_url=None,
        target_date=None,
        reference_text=None,
        year_source=None,
        flags=None,
        internal=False
    ):

        if text:
            relation, direction, context, clause = classify_relation(
                text, start, end, own_text=source_field == TEXT_FIELD
            )
        else:
            relation, direction, context, clause = (
                "REFERENCIA", "CITA_ORIGEN_A_DESTINO", "", -1
            )

        flags = list(flags or [])

        if not context:
            flags.append("SIN_CONTEXTO")

        norm_key = (
            f"{target_number}-{target_year}"
            if target_number and target_year else None
        )

        if internal or norm_key == self.ctx.source_key:

            internal = True
            direction = "INTERNA"
            target_norm_id = self.ctx.source_norm_id
            norm_key = self.ctx.source_key

            if relation == "REFERENCIA":
                relation = "REFERENCIA_INTERNA"

        self.rows.append({
            "source_norm_id": self.ctx.source_norm_id,
            "source_article": article_number,

            "target_norm_id": target_norm_id,
            "target_norm_key": norm_key,
            "target_article": target_article,

            "target_type": target_type,
            "target_number": target_number,
            "target_year": target_year,
            "target_route": target_route,
            "target_url": target_url,
            "target_date": target_date,

            "target_article_expression": target_article_expression,
            "article_position": article_position,

            "relationship_type": relation,
            "direction_status": direction,

            "target_reference_text": (
                reference_text if reference_text is not None
                else (text[start:end] if text else "")
            ),
            "evidence_text": context,

            "source_field": source_field,
            "detection_method": detection_method,
            "clause_id": f"{article_number}|{scope}|{clause}",

            "year_resolution_source": year_source,
            "review_flags": "|".join(dict.fromkeys(flags)),

            "validation_status": "CANDIDATE_NOT_VALIDATED"
        })



    def process_text_citations(self, article_number, field, scope, text):

        hits = scan_text_citations(text)

        for i, (kind, m) in enumerate(hits):

            limit = hits[i + 1][1].start() if i + 1 < len(hits) else len(text)

            flags = []

            # ---------------- Referencia interna ----------------
            if kind == "INTERNAL":

                art = normalize_article(m.group("expr"))

                self.add_candidate(
                    article_number, field, scope, text, m.start(), m.end(),
                    "TEXT_INTERNAL_REF",
                    target_type=self.ctx.norm_type,
                    target_number=self.ctx.norm_number,
                    target_year=self.ctx.norm_year,
                    target_article=art,
                    target_article_expression=m.group("expr"),
                    article_position="DESPUES",
                    internal=True
                )

                continue

            # ---------------- Código ----------------------------
            if kind == "CODE":

                # Aposición de la norma anterior: no es una cita nueva.
                if (
                    i > 0
                    and hits[i - 1][0] == "NORM"
                    and APPOSITION_RE.match(text[hits[i - 1][1].end():m.start()])
                ):
                    continue

                ck = code_key_from_name(m.group("name"))
                cat = CODE_CATALOG.get(ck)

                number = (
                    normalize_number(m.group("number"))
                    if m.group("number") else None
                )

                year, ysrc = extract_year(text, m, limit)

                tdate = extract_date(text, m, limit)

                norm_id = None

                if cat and cat.get("requires_year") and year is None:
                    flags.append("CODIGO_AMBIGUO_SIN_AÑO")
                    cat = None

                if cat:

                    if number and number != cat["number"]:
                        flags.append("NUMERO_NO_COINCIDE_CATALOGO")

                    if year and year != cat["year"]:
                        flags.append("AÑO_NO_COINCIDE_CATALOGO")

                    if flags:
                        norm_id = None
                    else:
                        number = cat["number"]

                        if year is None:
                            year = cat["year"]
                            ysrc = "CATALOGO_CODIGOS"

                        norm_id = cat["norm_id"]

                else:
                    flags.append("CODIGO_SIN_CATALOGO")

                    if number and year:
                        norm_id = (
                            "CODIGO-"
                            + normalize_text(m.group("name")).upper().replace(" ", "-")
                            + f"-{number}-{year}"
                        )

                if ysrc in {"SUFIJO_3_DIGITOS", "FECHA_3_DIGITOS"}:
                    flags.append("AÑO_INFERIDO_CONVENCION_IMPO")

                articles_list, expr, pos = extract_target_articles(
                    text, m.start(), m.end(), limit
                )

                if TITLE_ASIDE_RE.search(text[max(0, m.start() - 300):m.start()]):
                    flags.append("ADEMAS_TITULO_SIN_EXPANDIR")

                for art in articles_list:

                    self.add_candidate(
                        article_number, field, scope, text, m.start(), m.end(),
                        "TEXT_CODE_CITATION",
                        target_type="CODIGO",
                        target_number=number,
                        target_year=year,
                        target_norm_id=norm_id,
                        target_article=art,
                        target_article_expression=expr,
                        article_position=pos,
                        target_date=tdate,
                        year_source=ysrc,
                        flags=flags
                    )

                continue

            # ---------------- Ley / Decreto / Decreto-Ley -------
            kind_text = normalize_text(m.group("kind"))

            if "decreto" in kind_text and "ley" in kind_text:
                target_type = "DECRETO-LEY"
            elif kind_text == "decreto":
                target_type = "DECRETO"
            else:
                target_type = "LEY"

            number = normalize_number(m.group("number"))

            year, ysrc = extract_year(text, m, limit)

            tdate = extract_date(text, m, limit)

            if year is None:
                flags.append("SIN_AÑO")

                # Mismo número que la norma de origen: se señala, no se infiere.
                if target_type == self.ctx.norm_type and number == self.ctx.norm_number:
                    flags.append("POSIBLE_AUTORREFERENCIA")

            if ysrc in {"SUFIJO_3_DIGITOS", "FECHA_3_DIGITOS"}:
                flags.append("AÑO_INFERIDO_CONVENCION_IMPO")

            articles_list, expr, pos = extract_target_articles(
                text, m.start(), m.end(), limit
            )

            if TITLE_ASIDE_RE.search(text[max(0, m.start() - 300):m.start()]):
                flags.append("ADEMAS_TITULO_SIN_EXPANDIR")

            for art in articles_list:

                self.add_candidate(
                    article_number, field, scope, text, m.start(), m.end(),
                    "TEXT_NORM_CITATION",
                    target_type=target_type,
                    target_number=number,
                    target_year=year,
                    target_norm_id=(
                        f"{TYPE_PREFIX[target_type]}-{number}-{year}"
                        if year else None
                    ),
                    target_article=art,
                    target_article_expression=expr,
                    article_position=pos,
                    target_date=tdate,
                    year_source=ysrc,
                    flags=flags
                )



    def process_links(self, article_number, field, scope, text, links, info):

        for link in links:

            parsed = parse_impo_url(link["href"], base=self.ctx.source_url)

            if parsed is None:
                continue

            if parsed["kind"] == "OTRA_PAGINA_IMPO":

                if field in REF_FIELDS:
                    info["references_page_url"] = urljoin(self.ctx.source_url, str(link["href"]).strip())  # v2.2.4: conserva ?verreferencias=

                continue

            is_self = parsed["norm_key"] == self.ctx.source_key

            # En los campos de referencias, un enlace a la propia norma
            # suele ser la página de referencias del artículo.
            if field in REF_FIELDS and is_self:
                info["references_page_url"] = urljoin(self.ctx.source_url, str(link["href"]).strip())  # v2.2.4: conserva ?verreferencias=
                continue

            prefix = parsed["norm_id"].rsplit("-", 2)[0]

            flags = []

            if not parsed["route_known"]:
                flags.append("RUTA_IMPO_NO_CATALOGADA")

            self.add_candidate(
                article_number, field, scope, text,
                link["start"], link["end"],
                "IMPO_HREF",
                target_type=PREFIX_TO_TYPE.get(prefix, prefix),
                target_number=parsed["number"],
                target_year=parsed["year"],
                target_norm_id=parsed["norm_id"],
                target_route=parsed["route"],
                target_article=parsed["article"],
                target_url=parsed["url"],
                reference_text=link["text"],
                year_source="URL_OFICIAL",
                flags=flags
            )



    def run(self, articles):
        article_info = {}
        fields_seen = defaultdict(set)

        for article in articles:

            art_no = normalize_article(article.get("nroArticulo"))

            info = {
                "source_article": art_no,
                "has_note_json": False,
                "has_asterisk_marker": False,
                "references_page_url": None
            }

            article_info[art_no] = info

            for field in ALL_FIELDS:

                for k, fragment in enumerate(to_fragments(article.get(field))):

                    text, links = parse_fragment(fragment)

                    if not text and not links:
                        continue

                    fields_seen[field].add(art_no)

                    if field == TEXT_FIELD and "(*)" in text:
                        info["has_asterisk_marker"] = True

                    if field in NOTE_FIELDS:
                        info["has_note_json"] = True

                    scope = f"{field}#{k}"

                    self.process_links(art_no, field, scope, text, links, info)

                    if text:
                        self.process_text_citations(art_no, field, scope, text)



        return article_info, fields_seen
