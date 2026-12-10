"""Utilidades de lectura: HTML, enlaces con posición, URLs de IMPO.

Generado por tools/port_notebook.py a partir de impoengine_v2_2_5.ipynb (celda 3).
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

BASE_IMPO = "https://www.impo.com.uy"

# ============================================================
# IMPO ENGINE v2.2.4 — CELDA 3/10: UTILIDADES DE LECTURA
# - Normaliza campos que pueden venir como texto, HTML, lista o dict.
# - Conserva la posición de cada enlace dentro del texto limpio.
# - Interpreta URLs de IMPO (norma, artículo, códigos).
# ============================================================

def is_blank(value):

    if value is None:
        return True

    if isinstance(value, (list, tuple, dict, set)):
        return len(value) == 0

    try:
        if pd.isna(value):
            return True
    except (TypeError, ValueError):
        pass

    return str(value).strip().lower() in {"", "nan", "none", "null", "<na>"}


def normalize_text(value):
    """Minúsculas y sin tildes. Solo para comparar; no usar para posiciones."""

    value = unicodedata.normalize("NFKD", str(value or "").lower())

    value = "".join(c for c in value if not unicodedata.combining(c))

    return re.sub(r"\s+", " ", value).strip()


def normalize_number(value):
    return re.sub(r"\D", "", str(value))


def normalize_article(value):
    """
    '35 - BIS' -> '35-BIS' ; '26º' -> '26' ; '173_BIS' -> '173-BIS'.
    Los enlaces de IMPO usan guion bajo (…/173_BIS); aquí se unifica
    a guion. Para construir URLs usar article_slug().
    """

    if is_blank(value):
        return None

    v = str(value).strip().upper()
    v = re.sub(r"[º°ª]", "", v)
    v = v.replace("–", "-").replace("—", "-").replace("_", "-")
    v = re.sub(r"\s*-\s*", "-", v)
    v = re.sub(r"\s+", "-", v)

    return v.strip("-. ") or None


def article_slug(article):
    """'173-BIS' -> '173_BIS' (forma observada en las URLs de IMPO)."""

    return None if is_blank(article) else str(article).replace("-", "_")


def to_fragments(value):
    """Convierte str / lista / dict en una lista plana de cadenas."""

    if is_blank(value):
        return []

    if isinstance(value, str):
        return [value]

    if isinstance(value, dict):
        out = []
        for item in value.values():
            out.extend(to_fragments(item))
        return out

    if isinstance(value, (list, tuple, set)):
        out = []
        for item in value:
            out.extend(to_fragments(item))
        return out

    return [str(value)]


URL_ONLY_RE = re.compile(r"^\s*(?:https?://|/)[^\s<>\"']+\s*$", re.IGNORECASE)


def parse_fragment(fragment):
    """
    Devuelve (texto_limpio, enlaces).
    Cada enlace: {href, text, start, end}, con start/end sobre texto_limpio.
    Si el fragmento es solo una URL, devuelve texto vacío y un enlace.
    """

    fragment = str(fragment)

    if URL_ONLY_RE.match(fragment):
        return "", [{"href": fragment.strip(), "text": "", "start": 0, "end": 0}]

    soup = BeautifulSoup(fragment, "html.parser")

    hrefs = {}

    for i, anchor in enumerate(soup.find_all("a", href=True)):

        hrefs[i] = anchor["href"].strip()

        label = anchor.get_text(" ", strip=True)

        anchor.replace_with(
            NavigableString(f"\ue000{i}\ue001{label}\ue002")
        )

    raw = re.sub(r"\s+", " ", soup.get_text(" "))

    lead = len(raw) - len(raw.lstrip())

    raw = raw.strip()

    clean = ""
    links = []
    pos = 0

    for m in re.finditer(r"\ue000(\d+)\ue001(.*?)\ue002", raw):

        clean += raw[pos:m.start()]

        start = len(clean)

        clean += m.group(2)

        links.append({
            "href": hrefs[int(m.group(1))],
            "text": m.group(2),
            "start": start,
            "end": len(clean)
        })

        pos = m.end()

    clean += raw[pos:]

    return clean, links


# ------------------------------------------------------------
# URLs DE IMPO
# ------------------------------------------------------------

ROUTE_PREFIX = {
    "leyes": "LEYES",
    "leyes-originales": "LEYES",
    "decretos": "DECRETOS",
    "decretos-originales": "DECRETOS",
    "decretos-ley": "DECRETOS-LEYES",
    "decretos-leyes": "DECRETOS-LEYES",
    "decretos-leyes-originales": "DECRETOS-LEYES",
    "resoluciones": "RESOLUCIONES",
    "codigo-penal": "CODIGO-PENAL",
    # v2.2.4: rutas vistas en enlaces oficiales de la Ley 19.889 (celda 9).
    # El identificador ya se derivaba de la ruta; esto solo las cataloga.
    "codigo-proceso-penal-2017": "CODIGO-PROCESO-PENAL-2017",
    "codigo-civil": "CODIGO-CIVIL",
    "codigo-ninez-adolescencia": "CODIGO-NINEZ-ADOLESCENCIA",
    "codigo-general-proceso": "CODIGO-GENERAL-PROCESO",
    "codigo-comercio": "CODIGO-COMERCIO",
    "codigo-rural": "CODIGO-RURAL",
    "tocaf2012": "TOCAF2012",
    "todgi1996": "TODGI1996",
}


def parse_impo_url(href, base=BASE_IMPO):
    """
    Interpreta /bases/<ruta>/<numero>-<año>[/<artículo>].
    Devuelve None si no es un enlace a IMPO.
    El identificador se deriva de la URL real; no se adivina.
    """

    absolute = urljoin(base, str(href).strip())

    parsed = urlparse(absolute)

    if parsed.netloc.lower() not in {"impo.com.uy", "www.impo.com.uy"}:
        return None

    parts = [unquote(p) for p in parsed.path.strip("/").split("/") if p]

    clean_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"

    if len(parts) < 3 or parts[0] != "bases":
        return {"kind": "OTRA_PAGINA_IMPO", "url": clean_url}

    route, slug = parts[1], parts[2]

    m = re.fullmatch(r"(\d+)-(\d{4})", slug)

    if not m:
        return {"kind": "OTRA_PAGINA_IMPO", "url": clean_url}

    number, year = m.group(1), m.group(2)

    article = normalize_article(parts[3]) if len(parts) > 3 else None

    prefix = ROUTE_PREFIX.get(route, route.upper())

    return {
        "kind": "NORMA_ARTICULO" if article else "NORMA",
        "route": route,
        "route_known": route in ROUTE_PREFIX,
        "number": number,
        "year": year,
        "article": article,
        "norm_id": f"{prefix}-{number}-{year}",
        "norm_key": f"{number}-{year}",
        "url": clean_url
    }


