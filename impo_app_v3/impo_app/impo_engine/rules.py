"""Catálogos, patrones y clasificador de relaciones.

Generado por tools/port_notebook.py a partir de impoengine_v2_2_5.ipynb (celda 4).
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

from .text import *  # noqa: F401,F403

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

# ============================================================
# IMPO ENGINE v2.2.4 — CELDA 4/10: CATÁLOGOS, PATRONES Y CLASIFICACIÓN
#
# Novedades frente a v2.1:
#  - Reconoce códigos (Código Penal, etc.).
#  - Reconoce el artículo ANTES y DESPUÉS de la norma.
#  - Reconoce años escritos al estilo IMPO (/996, 27.12.006).
#  - Clasifica solo con la cláusula que contiene la cita
#    (v2.1 usaba una ventana fija que mezclaba notas vecinas).
#  - Detecta la dirección: "dio nueva redacción a" (la norma actúa)
#    frente a "Redacción dada por" (la norma de destino actúa).
# ============================================================

# ------------------------------------------------------------
# 1. TIPOS DE NORMA
# ------------------------------------------------------------

TYPE_PREFIX = {
    "LEY": "LEYES",
    "DECRETO": "DECRETOS",
    "DECRETO-LEY": "DECRETOS-LEYES"
}

# Rutas candidatas para que el resolutor las pruebe en orden
# cuando la cita viene del texto y no de un enlace oficial.
ROUTE_CANDIDATES = {
    "LEYES": ["leyes"],
    "DECRETOS": ["decretos"],
    "DECRETOS-LEYES": ["decretos-ley", "decretos-leyes-originales"]
}

# Años verificados manualmente en IMPO durante v2.1.1.
# Solo se usan si el texto no trae el año. Quedan marcados.
NORM_YEAR_CATALOG = {
    ("DECRETO-LEY", "14294"): "1974",
    ("LEY", "16707"): "1995",
    ("LEY", "17823"): "2004",
    ("LEY", "19210"): "2014",
    ("LEY", "17598"): "2002"
}

# Códigos. Solo se listan los verificados; para el resto el
# candidato se conserva SIN identificador (nunca se descarta).
CODE_CATALOG = {
    "PENAL": {
        "label": "Código Penal",
        "norm_id": "CODIGO-PENAL-9155-1933",
        "number": "9155",
        "year": "1933",
        "status": "VERIFICADO_EN_IMPO"
    },
    "NINEZ": {
        "label": "Código de la Niñez y la Adolescencia",
        "norm_id": "LEYES-17823-2004",
        "number": "17823",
        "year": "2004",
        "status": "CATALOGO_V211"
    },
    # El texto de la propia Ley 19.889 (art. 19) dice:
    # "Ley N° 19.293, de 19 de diciembre de 2014 (Código del Proceso Penal)".
    # Existe otro Código del Proceso Penal anterior, por eso solo se
    # asocia cuando el texto trae el año (requires_year).
    "PROCESO_PENAL": {
        "label": "Código del Proceso Penal (Ley 19.293)",
        "norm_id": "LEYES-19293-2014",
        "number": "19293",
        "year": "2014",
        "status": "EVIDENCIA_EN_TEXTO_LEY_19889",
        "requires_year": True
    }
}

# ------------------------------------------------------------
# 2. EXPRESIONES REGULARES
# ------------------------------------------------------------

NORM_RE = re.compile(
    r"\b(?P<kind>decreto\s*[-‑–]?\s*ley|ley|decreto)\s*"
    r"(?:(?:n(?:ro|[úu]m(?:ero)?)?\.?\s*)|(?:n\s*[º°o]\s*)|(?:[º°]\s*))?"
    r"(?P<number>\d{1,2}(?:\.\d{3})+|\d{1,5})"
    r"(?P<suffix>\s*(?:/\s*\d{2,4}|-\s*(?:18|19|20)\d{2}))?",
    re.IGNORECASE
)

CODE_RE = re.compile(
    r"\bc[oó]digo\s+"
    r"(?P<name>"
    r"penal|civil|rural|tributario|aduanero|de\s+comercio|de\s+aguas|"
    r"general\s+del\s+proceso|del\s+proceso\s+penal|de\s+procedimiento\s+penal|"
    r"de\s+la\s+ni[ñn]ez\s+y\s+(?:de\s+)?la\s+adolescencia"
    r")"
    r"(?:\s*n(?:ro|[úu]m(?:ero)?)?\.?\s*[º°o]?\.?\s*"
    r"(?P<number>\d{1,2}(?:\.\d{3})+|\d{1,5}))?",
    re.IGNORECASE
)

INTERNAL_RE = re.compile(
    r"\ben\s+esta\s+norma\s*,?\s*art[ií]culos?\s*:?\s*"
    r"(?P<expr>\d{1,4}(?:\s*[-–]\s*(?:bis|ter|quater))?)",
    re.IGNORECASE
)

# v2.2.5: "36 BIS" (sin guion) hacía perder la lista entera (art. 224)
_ART_NUM  = r"\d{1,4}(?:\s*[º°])?(?:(?:\s*[-–]\s*|\s+)(?:bis|ter|quater|quinquies)\b)?"
_ART_LIST = rf"{_ART_NUM}(?:\s*(?:,|;|y|e|a|al|hasta)\s*{_ART_NUM})*"

_DATE_PHRASE = (
    r"(?:de|del)\s+(?:"
    r"\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}"
    r"|\d{1,2}\s+de\s+[a-záéíóúñ]+\s+de\s+\d{4})"
)

# v2.2.5: frase intercalada entre la lista y la norma (art. 206):
# "..., así como todas las disposiciones incluidas en el Título VI \"...\" de la Ley"
_TITLE_ASIDE = (
    r"\s*,\s*as[ií]\s+como\s+(?:todas\s+)?las\s+disposiciones\s+(?:incluidas|contenidas)\s+"
    r"en\s+el\s+(?:t[ií]tulo|cap[ií]tulo)\s+[IVXLC]+(?:\s+[\"“][^\"”]*[\"”])?"
)
TITLE_ASIDE_RE = re.compile(_TITLE_ASIDE + r"\s+(?:de|del)\s+(?:la\s+|el\s+)?$", re.IGNORECASE)

ARTICLE_BEFORE_RE = re.compile(
    rf"\b(?:arts?\.?|art(?:í|i)culos?\.?)\s*(?P<expr>{_ART_LIST})"
    rf"(?:{_TITLE_ASIDE})?"
    r"\s+(?:(?:de|del)\s+(?:la\s+|el\s+|los\s+)?)?$",
    re.IGNORECASE
)

ARTICLE_AFTER_RE = re.compile(
    rf"\s*(?:(?:18|19|20)\d{{2}}\b)?\s*(?:{_DATE_PHRASE})?\s*[,;(]?\s*(?:y\s+)?(?:(?:el|los)\s+)?"
    rf"(?:arts?\.?|art(?:í|i)culos?)\s*(?P<expr>{_ART_LIST})",
    re.IGNORECASE
)

DATE_YEAR_PATTERNS = [
    # 12 de marzo de 2015
    (re.compile(r"\b\d{1,2}\s+de\s+[a-záéíóúñ]+\s+de\s+((?:18|19|20)\d{2})\b", re.I), "FECHA_TEXTO"),
    # 19/12/2015  |  19.12.2015
    (re.compile(r"\b\d{1,2}[/.\-]\d{1,2}[/.\-]((?:18|19|20)\d{2})\b"), "FECHA_NUMERICA"),
    # 27.12.006  (año de 3 dígitos, convención IMPO)
    (re.compile(r"\b\d{1,2}[/.\-]\d{1,2}[/.\-]([089]\d{2})\b"), "FECHA_3_DIGITOS"),
]


def expand_three_digit_year(digits):
    """
    IMPO escribe años de 3 dígitos sin el primer dígito del siglo:
    '996' -> 1996, '006' -> 2006, '020' -> 2020.
    Solo se acepta si empieza en 8, 9 o 0. El resolutor lo confirma luego.
    """

    if not re.fullmatch(r"\d{3}", str(digits)):
        return None

    if digits[0] in "89":
        return "1" + digits

    if digits[0] == "0":
        return "2" + digits

    return None


def extract_year(text, match, limit):
    """Devuelve (año, fuente). Nunca adivina: si no hay evidencia, None."""

    suffix = match.groupdict().get("suffix") or ""

    m = re.search(r"(?:/|-)\s*((?:18|19|20)\d{2})\b", suffix)
    if m:
        return m.group(1), "SUFIJO_4_DIGITOS"

    m = re.search(r"/\s*(\d{3})\b", suffix)
    if m:
        year = expand_three_digit_year(m.group(1))
        if year:
            return year, "SUFIJO_3_DIGITOS"

    tail = text[match.end():min(limit, match.end() + 90)]

    for pattern, source in DATE_YEAR_PATTERNS:
        m = pattern.search(tail)
        if m:
            if source == "FECHA_3_DIGITOS":
                year = expand_three_digit_year(m.group(1))
                if year:
                    return year, source
            else:
                return m.group(1), source

    return None, None


def expand_articles(expression):
    """'30° a 32°' -> ['30','31','32'] ; '5 y 7-BIS' -> ['5','7-BIS']."""

    r = re.search(r"(\d+)\s*[º°]?\s*(?:a|al|hasta)\s*(\d+)", expression, re.I)

    if r:
        a, b = int(r.group(1)), int(r.group(2))
        if a <= b and b - a <= 50:
            return [str(n) for n in range(a, b + 1)]

    tokens = re.findall(
        r"\d{1,4}(?:(?:\s*[-–]\s*|\s+)(?:bis|ter|quater|quinquies)\b)?",
        expression,
        re.I
    )

    return list(dict.fromkeys(normalize_article(t) for t in tokens))


def extract_target_articles(text, start, end, limit):
    """
    Busca el artículo de destino ANTES ('artículo 23 de la Ley ...')
    o DESPUÉS ('Ley ... de 19/12/2015 artículo 24').
    Devuelve (lista_de_artículos, expresión, posición).
    """

    before = ARTICLE_BEFORE_RE.search(text[max(0, start - 300):start])

    if before:
        expr = before.group("expr")
        return expand_articles(expr), expr, "ANTES"

    after = ARTICLE_AFTER_RE.match(text[end:limit])

    if after:

        # '... Decreto 338/996, arts. 30° a 32° del Decreto-Ley 15.000':
        # si tras los artículos solo queda 'de/del', pertenecen a la
        # norma siguiente, no a la anterior.
        rest = text[end + after.end():limit]

        if re.fullmatch(r"\s*(?:de|del)\s+(?:la\s+|el\s+|los\s+)?", rest, re.I):
            return [None], None, None

        expr = after.group("expr")
        return expand_articles(expr), expr, "DESPUES"

    return [None], None, None


# ------------------------------------------------------------
# 3. CLASIFICACIÓN Y DIRECCIÓN
# ------------------------------------------------------------

RELATION_PATTERNS = [
    ("DEROGA",      r"\bderog\w*"),
    ("SUSTITUYE",   r"\bsustituy\w*|\bsustituid\w*"),
    ("AGREGA",      r"\bagreg\w*|\bincorpor\w*|\badicion\w*"),
    ("MODIFICA",    r"\bmodific\w*|nueva redaccion|redaccion dada"),
    # v2.2.4: estos cuatro tipos solo se aceptan con formas performativas
    # (\"Reglaméntase\", \"Prorróganse\"...) o de nota oficial (\"Reglamentado por\").
    # La v2.2.1 los activaba con sustantivos: \"reglamento\", \"prórroga\",
    # \"disposiciones complementarias\", \"intérpretes\" (9 de 10 eran falsos).
    ("REGLAMENTA",  r"\breglamentase\b|\breglamentanse\b|\breglamentad[oa]s? por\b"
                    r"|\breglamentan? (?:a|al|el|la|los|las|lo)\b"),
    # v2.2.4: se quitó la alternativa \"prorrogan? (a|el|la...)\": el sustantivo
    # \"la prórroga el comparecer\" (CGP art. 86) daba un PRORROGA falso.
    ("PRORROGA",    r"\bprorrog(?:ase|anse)\b|\bprorrogad[oa]s? por\b"),
    ("SUSPENDE",    r"\bsuspend\w*|\bsuspendid\w*"),
    ("INTERPRETA",  r"\binterpretase\b|\binterpretanse\b|\binterpretad[oa]s? por\b"
                    r"|\binterpretativ[oa]s?\b"),
    ("RATIFICA",    r"\bratific\w*"),
    ("COMPLEMENTA", r"\bcomplementase\b|\bcomplementanse\b|\bcomplementad[oa]s? por\b"),
]

REVERSE_RE = re.compile(
    r"redaccion dada por|texto dado por|"
    r"\b(?:modificad|derogad|agregad|sustituid|reglamentad|prorrogad|"
    r"suspendid|interpretad|ratificad|complementad|incorporad)[oa]s?\s+por\b"
)

SENT_BREAK = re.compile(
    r"(?:(?<=[.;])\s+(?=[A-ZÁÉÍÓÚÑ(])|\(\*\))"
)


def clause_bounds(text, start, end):
    """Límites de la cláusula que contiene la cita (hasta 300 car. después)."""

    cs = 0

    for m in SENT_BREAK.finditer(text, 0, start):
        cs = m.end()

    ce = len(text)

    m = SENT_BREAK.search(text, end)

    if m:
        ce = m.start()

    return cs, min(ce, end + 300)


# v2.2.5: en el TEXTO del artículo estas frases solo describen a otra norma
# ("el art. 81 de la Ley 18.362, en la redacción dada por la Ley 18.996").
# En las NOTAS de IMPO, "Redacción dada por:" sí es una relación.
_PARTICIPLES = (
    r"(?:modificad|derogad|agregad|sustituid|reglamentad|prorrogad|"
    r"suspendid|interpretad|ratificad|complementad|incorporad)[oa]s?"
)
DESCRIPTIVE_RE = re.compile(
    rf"\bredaccion (?:dada|actual)\b|\btexto dado\b|\b{_PARTICIPLES} por\b"
)
_UP_TO_CITATION = r"(?: (?:el|los) art(?:iculo)?s?\.? [\dº°o ,y\-]+?(?: bis| ter)? (?:de|del))?(?: la| el)?\s*$"
DESCRIBED_RE = re.compile(rf"(?:{DESCRIPTIVE_RE.pattern})(?: por)?" + _UP_TO_CITATION)
DESCRIBED_CHAIN_RE = re.compile(r"\by por" + _UP_TO_CITATION)

# En el texto del artículo, MODIFICA exige una forma que actúe.
OWN_TEXT_MODIFICA = r"\bmodificase\b|\bmodificanse\b|nueva redaccion|\bquedan? modificad[oa]s?\b"


def classify_relation(text, start, end, own_text=False):
    """
    Devuelve (relación, dirección, contexto, id_de_cláusula).

    Direcciones (siempre CANDIDATAS, nunca validadas):
      ORIGEN_A_DESTINO       la norma de origen actúa sobre el destino
      DESTINO_A_ORIGEN       el destino actuó sobre la norma de origen
      CITA_ORIGEN_A_DESTINO  simple referencia del origen hacia el destino
    """

    cs, ce = clause_bounds(text, start, end)

    before = normalize_text(text[cs:end])
    whole = normalize_text(text[cs:ce])

    patterns = RELATION_PATTERNS

    if own_text:

        lead = normalize_text(text[cs:start])

        # La cita que sigue a la frase descriptiva es solo una mención.
        if DESCRIBED_RE.search(lead) or (
            DESCRIPTIVE_RE.search(lead) and DESCRIBED_CHAIN_RE.search(lead)
        ):
            return "REFERENCIA", "CITA_ORIGEN_A_DESTINO", text[cs:ce].strip(), cs

        before = DESCRIPTIVE_RE.sub(" ", before)
        whole = DESCRIPTIVE_RE.sub(" ", whole)

        patterns = [
            (name, OWN_TEXT_MODIFICA if name == "MODIFICA" else pattern)
            for name, pattern in RELATION_PATTERNS
        ]

    relation = None

    for source in (before, whole):

        for name, pattern in patterns:

            if re.search(pattern, source):
                relation = name
                break

        if relation:
            break

    if relation is None:
        return "REFERENCIA", "CITA_ORIGEN_A_DESTINO", text[cs:ce].strip(), cs

    direction = (
        "DESTINO_A_ORIGEN"
        if not own_text and REVERSE_RE.search(before)
        else "ORIGEN_A_DESTINO"
    )

    return relation, direction, text[cs:ce].strip(), cs


def code_key_from_name(name):

    n = normalize_text(name)

    if n == "penal":
        return "PENAL"

    if n.startswith("de la ninez"):
        return "NINEZ"

    if n == "del proceso penal":
        return "PROCESO_PENAL"

    return None




# Aposición: "Ley N° 19.293, de 19 de diciembre de 2014 (Código del Proceso Penal)"
# El código nombrado entre paréntesis o tras una coma es la MISMA norma
# que la cita anterior, no una cita nueva.
APPOSITION_RE = re.compile(
    r"^\s*(?:,\s*)?"
    r"(?:(?:de|del)\s+(?:\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}"
    r"|\d{1,2}\s+de\s+[a-záéíóúñ]+\s+de\s+\d{4}))?"
    r"\s*[,(]?\s*$",
    re.IGNORECASE
)


# ------------------------------------------------------------
# (v2.2.4) FECHAS COMPLETAS
# Cuando origen y destino son del mismo año, el año no alcanza para saber
# cuál es posterior. Se extrae la fecha completa que IMPO escribe junto a
# la norma citada ("Ley Nº 19.924 de 18/12/2020") y se compara con la
# fecha de promulgación de la norma de origen.
# ------------------------------------------------------------
from datetime import date as _date, datetime as _datetime, timezone as _tz

SPANISH_MONTHS = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6,
    "julio": 7, "agosto": 8, "setiembre": 9, "septiembre": 9, "octubre": 10,
    "noviembre": 11, "diciembre": 12,
}

_DATE_NUM = re.compile(r"\b(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{3,4})\b")
_DATE_TXT = re.compile(r"\b(\d{1,2})\s+de\s+([a-záéíóúñ]+)\s+de\s+(\d{4})\b", re.IGNORECASE)


def _safe_date(y, m, d):
    try:
        return _date(int(y), int(m), int(d))
    except (TypeError, ValueError):
        return None


def extract_date(text, match, limit):
    """Primera fecha completa tras la cita (<= 90 car.). Devuelve 'AAAA-MM-DD' o None."""

    tail = text[match.end():min(limit, match.end() + 90)]

    found = []

    m = _DATE_NUM.search(tail)
    if m:
        year = m.group(3)
        if len(year) == 3:
            year = expand_three_digit_year(year)
        d = _safe_date(year, m.group(2), m.group(1)) if year else None
        if d:
            found.append((m.start(), d))

    m = _DATE_TXT.search(tail)
    if m:
        month = SPANISH_MONTHS.get(normalize_text(m.group(2)))
        d = _safe_date(m.group(3), month, m.group(1)) if month else None
        if d:
            found.append((m.start(), d))

    return min(found)[1].isoformat() if found else None


def parse_date_any(value):
    """Acepta 'AAAA-MM-DD[...]', 'dd/mm/aaaa' o epoch (s / ms). None si no puede."""

    if is_blank(value):
        return None

    v = str(value).strip()

    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", v)
    if m:
        return _safe_date(*m.groups())

    m = re.match(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})", v)
    if m:
        return _safe_date(m.group(3), m.group(2), m.group(1))

    if re.fullmatch(r"\d{10,13}", v):
        ts = int(v) / (1000 if len(v) > 10 else 1)
        try:
            return _datetime.fromtimestamp(ts, _tz.utc).date()
        except (OverflowError, OSError, ValueError):
            return None

    return None
