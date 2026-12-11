"""
Descarga en vivo de UNA norma de IMPO, con caché en disco, ritmo mínimo entre pedidos y búsqueda del año.

Escrito a mano (no sale del notebook). Reglas:
  * Toda la red pasa por una función `get` inyectable: las pruebas no tocan IMPO.
  * La URL se arma SOLO con la lista cerrada de rutas y con número y año numéricos; nunca con texto del usuario
    (no hay forma de apuntar a otro servidor).
  * Un pedido por norma y por visita, con caché; los pedidos de prueba de año se cortan al primer error de red.
  * Lo que no se pudo confirmar se informa con su tipo (`kind`); nunca se rellena.

La lectura del JSON replica la del extractor y del resolutor: IMPO sirve ISO-8859-1 y a veces deja tabulaciones
literales dentro de los textos (json.loads(strict=False)); una norma no disponible devuelve una página HTML
«Ingreso - IMPO» (no un 404).
"""
from __future__ import annotations

import gzip
import json
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, NamedTuple, Optional

from .rules import expand_three_digit_year
from .text import BASE_IMPO, parse_impo_url

# Lista cerrada: lo que el extractor ya sabe tratar. Resoluciones y códigos quedan fuera hasta validarlos.
ROUTES = {"ley": "leyes", "decreto-ley": "decretos-ley", "decreto": "decretos"}
ALLOWED_ROUTES = set(ROUTES.values())
KIND_LABELS = {"leyes": "Ley", "decretos-ley": "Decreto-Ley", "decretos": "Decreto"}

ACCESS_DENIED_RE = re.compile(r"<title>\s*Ingreso\s*-\s*IMPO|servicio\s+vigente\s+que\s+lo\s+habilite", re.I)
USER_AGENT = "impo-grafo-app/1.0 (analisis de redes normativas; datos abiertos)"
MAX_BYTES = 40_000_000
MIN_INTERVAL_SECONDS = 1.0
# Segundos para ABRIR la conexión (la lectura de la respuesta sigue usando `timeout`). Antes era un solo valor de 30 s con
# dos reintentos: si el servidor no llegaba a IMPO, la búsqueda dejaba esperando ~90 s antes de mostrar el error.
CONNECT_TIMEOUT = 10.0
ROUTES_TO_FALLBACK = {"decretos-ley": ["decretos-ley", "decretos-leyes-originales"]}   # el resolutor probaba ambas

# kinds que significan «esta combinación no existe» (se puede probar otro año) frente a los que
# significan «IMPO no responde bien» (se corta: no se insiste).
NOT_THERE = {"ACCESO_NO_VALIDO", "NO_ENCONTRADA", "IDENTIDAD_NO_COINCIDE", "JSON_SIN_ARTICULOS"}


class Response(NamedTuple):
    status: int
    content_type: str
    text: str
    final_url: str


@dataclass
class FetchResult:
    kind: str                     # JSON | ACCESO_NO_VALIDO | NO_ENCONTRADA | IDENTIDAD_NO_COINCIDE | HTML | LIMITADO | ERROR | RED
    url: str
    status: Optional[int] = None
    law: Optional[dict] = None
    from_cache: bool = False
    fetched_at: Optional[str] = None
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.kind == "JSON" and self.law is not None


# ----------------------------------------------------------------------------
# Red
# ----------------------------------------------------------------------------

class Throttle:
    """Espera lo necesario para no pedir más de una vez cada `interval` segundos (entre hilos)."""

    def __init__(self, interval: float = MIN_INTERVAL_SECONDS, clock: Callable = time.monotonic, sleep: Callable = time.sleep):
        self.interval, self.clock, self.sleep = interval, clock, sleep
        self._last = None
        self._lock = threading.Lock()

    def wait(self) -> float:
        with self._lock:
            now = self.clock()
            waited = 0.0
            if self._last is not None and now - self._last < self.interval:
                waited = self.interval - (now - self._last)
                self.sleep(waited)
            self._last = self.clock()
            return waited


class RequestBudget:
    """Tope de pedidos a IMPO por ventana de tiempo, para todo el servidor (varias visitas comparten el tope)."""

    def __init__(self, max_requests: int = 120, window_seconds: float = 3600.0, clock: Callable = time.monotonic):
        self.max_requests, self.window, self.clock = max_requests, window_seconds, clock
        self._stamps: list[float] = []
        self._lock = threading.Lock()

    def check(self) -> None:
        with self._lock:
            now = self.clock()
            self._stamps = [t for t in self._stamps if now - t < self.window]
            if len(self._stamps) >= self.max_requests:
                raise RuntimeError(f"Se alcanzó el máximo de {self.max_requests} consultas por hora a IMPO desde este "
                                   "servidor. Probá más tarde.")
            self._stamps.append(now)


def _budget_from_env() -> RequestBudget:
    import os
    try:
        return RequestBudget(int(os.environ.get("IMPO_MAX_REQUESTS_PER_HOUR", "120")))
    except ValueError:
        return RequestBudget()


_THROTTLE = Throttle()
_BUDGET = _budget_from_env()
_SESSION = None


def default_get(url: str, params: Optional[dict] = None, timeout: float = 30.0) -> Response:
    """Pedido real a IMPO (requests con reintentos). Se importa `requests` aquí para que el resto no lo exija."""
    global _SESSION
    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry

    if _SESSION is None:
        session = requests.Session()
        session.mount("https://", HTTPAdapter(max_retries=Retry(
            total=2, connect=1, backoff_factor=0.7, status_forcelist=[500, 502, 503, 504], allowed_methods=["GET"])))
        session.headers.update({"User-Agent": USER_AGENT})
        _SESSION = session
    _BUDGET.check()
    _THROTTLE.wait()
    r = _SESSION.get(url, params=params, timeout=(min(CONNECT_TIMEOUT, timeout), timeout), allow_redirects=True,
                     stream=True)
    try:
        chunks, size = [], 0
        for chunk in r.iter_content(65536):
            size += len(chunk)
            if size > MAX_BYTES:
                raise ValueError(f"Respuesta de más de {MAX_BYTES // 1_000_000} MB: se descarta.")
            chunks.append(chunk)
    finally:
        r.close()
    body = b"".join(chunks)
    encoding = r.encoding or "latin-1"          # IMPO: ISO-8859-1
    try:
        text = body.decode(encoding)
    except (LookupError, UnicodeDecodeError):
        text = body.decode("latin-1")
    return Response(r.status_code, r.headers.get("Content-Type", ""), text, r.url)


# ----------------------------------------------------------------------------
# Caché en disco
# ----------------------------------------------------------------------------

class DiskCache:
    """Guarda solo respuestas concluyentes (JSON válido y «no existe»); un HTML raro o un error de red se reintenta."""

    def __init__(self, directory, ttl_hours: float = 72, negative_ttl_hours: float = 24, now: Callable = time.time):
        self.dir = Path(directory)
        self.ttl = ttl_hours * 3600
        self.negative_ttl = negative_ttl_hours * 3600
        self.now = now

    def _path(self, key: str) -> Path:
        return self.dir / (re.sub(r"[^0-9A-Za-z._-]", "_", key) + ".json.gz")

    def get(self, key: str) -> Optional[dict]:
        path = self._path(key)
        if not path.exists():
            return None
        try:
            rec = json.loads(gzip.decompress(path.read_bytes()).decode("utf-8"))
        except (OSError, ValueError):
            return None
        ttl = self.ttl if rec.get("kind") == "JSON" else self.negative_ttl
        return rec if self.now() - rec.get("stored_at", 0) <= ttl else None

    def put(self, key: str, kind: str, status: Optional[int], text: str, fetched_at: str) -> None:
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            rec = {"kind": kind, "status": status, "text": text if kind == "JSON" else "",
                   "fetched_at": fetched_at, "stored_at": self.now()}
            self._path(key).write_bytes(gzip.compress(json.dumps(rec, ensure_ascii=False).encode("utf-8")))
        except OSError:
            pass                                         # la caché es una ayuda: si no se puede escribir, se sigue


# ----------------------------------------------------------------------------
# Lectura de la respuesta
# ----------------------------------------------------------------------------

def classify_response(status: int, text: str):
    """(tipo, datos). Replica `parse_body` del resolutor."""
    data = None
    if status == 200:
        try:
            data = json.loads(text, strict=False)
        except ValueError:
            data = None
    if isinstance(data, dict):
        return ("JSON", data) if isinstance(data.get("articulos"), list) else ("JSON_SIN_ARTICULOS", data)
    if status in (200, 401, 403) and ACCESS_DENIED_RE.search(text or ""):
        return "ACCESO_NO_VALIDO", None
    if status in (404, 410):
        return "NO_ENCONTRADA", None
    if status == 429:
        return "LIMITADO", None
    if status == 200 and re.search(r"<!doctype html|<html", (text or "")[:500], re.I):
        return "HTML", None
    return "ERROR", None


def _digits(value) -> str:
    return re.sub(r"\D", "", str(value if value is not None else ""))


def law_url(route: str, number, year) -> str:
    """URL de la norma. Valida todo: no hay forma de que salga de la lista cerrada de rutas."""
    if route not in ALLOWED_ROUTES | {"decretos-leyes-originales"}:
        raise ValueError(f"Ruta no admitida: {route!r}")
    n, y = str(number), str(year)
    if not (n.isdigit() and 1 <= len(n) <= 6 and y.isdigit() and len(y) == 4):
        raise ValueError("El número debe ser numérico y el año de 4 dígitos.")
    return f"{BASE_IMPO}/bases/{route}/{int(n)}-{y}"


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


_NET_LABELS = (
    (("ConnectTimeout", "ConnectTimeoutError"), "no se pudo abrir la conexión: IMPO no contestó a tiempo"),
    (("ReadTimeout", "ReadTimeoutError"), "IMPO abrió la conexión pero no terminó de contestar a tiempo"),
    (("NameResolutionError", "gaierror"), "no se pudo resolver el nombre del servidor de IMPO (DNS)"),
    (("SSLError", "SSLCertVerificationError"), "falló el cifrado o el certificado (TLS)"),
    (("ProxyError",), "falló el proxy de salida del servidor"),
    (("ConnectionResetError", "RemoteDisconnected", "ProtocolError"), "IMPO cortó la conexión"),
    (("NewConnectionError", "ConnectionError"), "no se pudo abrir la conexión"),
)


def describe_network_error(exc: BaseException) -> str:
    """«Clase: qué pasó [detalle técnico]». `requests` envuelve el error real (ConnectTimeout -> MaxRetryError ->
    ConnectTimeoutError) y su texto largo deja lo importante al final, donde antes se cortaba a 160 caracteres."""
    chain, seen, cur = [], set(), exc
    while cur is not None and id(cur) not in seen and len(chain) < 8:
        seen.add(id(cur))
        chain.append(cur)
        nxt = getattr(cur, "reason", None)
        if not isinstance(nxt, BaseException):
            nxt = next((a for a in getattr(cur, "args", ()) if isinstance(a, BaseException)), None)
        cur = nxt or cur.__cause__ or cur.__context__
    names = {type(e).__name__ for e in chain}
    matched = next(((kinds, text) for kinds, text in _NET_LABELS if names & set(kinds)), None)
    label = matched[1] if matched else "falló la conexión"
    # el detalle sale de la excepción que explica la causa (la más profunda que coincide), no de la última de la cadena
    holder = next((e for e in reversed(chain) if matched and type(e).__name__ in matched[0]), chain[-1])
    detail = next((a for a in reversed(getattr(holder, "args", ())) if isinstance(a, str)), str(holder))
    return f"{type(exc).__name__}: {label} [{' '.join(detail.split())[:140]}]"


def _fetch_one(route, number, year, get, cache, refresh, timeout) -> FetchResult:
    url = law_url(route, number, year)
    key = f"{route}_{int(number)}-{year}"

    if cache is not None and not refresh:
        rec = cache.get(key)
        if rec is not None:
            if rec["kind"] == "JSON":
                kind, data = classify_response(200, rec["text"])
                if kind == "JSON":
                    return FetchResult("JSON", url, 200, data, True, rec.get("fetched_at"))
            else:
                return FetchResult(rec["kind"], url, rec.get("status"), None, True, rec.get("fetched_at"))

    try:
        response = get(url, {"json": "true"}, timeout)
    except Exception as exc:                                     # sin red, DNS, tiempo agotado…
        return FetchResult("RED", url, None, error=describe_network_error(exc))

    fetched_at = _utc_now()
    kind, data = classify_response(response.status, response.text)

    if kind == "JSON" and (_digits(data.get("nroNorma")) != str(int(number)) or _digits(data.get("anioNorma")) != str(year)):
        kind = "IDENTIDAD_NO_COINCIDE"
        error = f"IMPO devolvió la norma {data.get('nroNorma')}/{data.get('anioNorma')}"
        return FetchResult(kind, url, response.status, None, False, fetched_at, error)

    result = FetchResult(kind, url, response.status, data if kind == "JSON" else None, False, fetched_at,
                         "" if kind in ("JSON", "ACCESO_NO_VALIDO", "NO_ENCONTRADA") else f"HTTP {response.status}")
    if cache is not None and kind in ("JSON", "ACCESO_NO_VALIDO", "NO_ENCONTRADA"):
        cache.put(key, kind, response.status, response.text if kind == "JSON" else "", fetched_at)
    return result


def fetch_law(route: str, number, year, get: Optional[Callable] = None, cache: Optional[DiskCache] = None,
              refresh: bool = False, timeout: float = 30.0) -> FetchResult:
    """Descarga una norma (ruta, número y año ya conocidos). Para decretos-ley prueba las dos rutas conocidas."""
    get = get or default_get
    routes = ROUTES_TO_FALLBACK.get(route, [route])
    result = None
    for r in routes:
        result = _fetch_one(r, number, year, get, cache, refresh, timeout)
        if result.ok or result.kind not in NOT_THERE:
            break
    return result


# ----------------------------------------------------------------------------
# Año de una norma dada solo por su número
# ----------------------------------------------------------------------------

def year_candidates(number: int, anchors: Iterable, current_year: Optional[int] = None, limit: int = 6) -> list[int]:
    """Años posibles para una ley, ordenados por plausibilidad.

    Las leyes se numeran en orden cronológico (y los decretos-ley siguen la misma secuencia), así que con pares
    (número, año) ya conocidos el año de otra queda entre los de sus vecinas. Dentro del tramo se ordena por
    interpolación. Solo orienta: la confirmación es que IMPO devuelva esa norma.
    """
    current_year = current_year or datetime.now(timezone.utc).year
    pts = sorted({(int(n), int(y)) for n, y in anchors})
    if not pts:
        return [current_year - i for i in range(limit)]
    for n, y in pts:
        if n == number:
            return [y]
    below = [p for p in pts if p[0] < number]
    above = [p for p in pts if p[0] > number]
    if below and above:
        (n0, y0), (n1, y1) = below[-1], above[0]
        estimate = y0 + (number - n0) / (n1 - n0) * (y1 - y0)
        years = range(y0, y1 + 1)
    elif below:                                              # por encima de todo lo conocido
        (n0, y0) = below[-1]
        rate = 250.0                                         # leyes por año, orden de magnitud
        if len(below) >= 2 and below[-1][1] > below[-2][1]:
            rate = (below[-1][0] - below[-2][0]) / (below[-1][1] - below[-2][1])
        estimate = y0 + (number - n0) / max(rate, 1.0)
        years = range(y0, current_year + 1)
    else:                                                    # por debajo de todo lo conocido
        (n1, y1) = above[0]
        rate = 250.0
        if len(above) >= 2 and above[1][1] > above[0][1]:
            rate = (above[1][0] - above[0][0]) / (above[1][1] - above[0][1])
        estimate = y1 - (n1 - number) / max(rate, 1.0)
        years = range(max(y1 - 40, 1830), y1 + 1)
    return sorted(years, key=lambda y: (abs(y - estimate), y))[:limit]


class FindOutcome(NamedTuple):
    result: FetchResult
    year: Optional[int]
    tries: list


def find_law(route: str, number, year=None, anchors: Iterable = (), get: Optional[Callable] = None,
             cache: Optional[DiskCache] = None, max_attempts: int = 6, refresh: bool = False,
             current_year: Optional[int] = None) -> FindOutcome:
    """Con año: una descarga. Sin año (solo leyes y decretos-ley): prueba los años candidatos en orden.

    Se corta en el primer error de red o de límite (no se insiste a un servicio que no responde) y a los
    `max_attempts` pedidos nuevos (los de caché no cuentan).
    """
    if year is not None:
        res = fetch_law(route, number, year, get, cache, refresh)
        return FindOutcome(res, int(year), [{"year": int(year), "kind": res.kind, "from_cache": res.from_cache}])

    if route == "decretos":
        raise ValueError("Para un decreto hay que indicar el año: su número no permite deducirlo.")

    tries, fresh, last = [], 0, None
    # La lista de candidatos NO se recorta con max_attempts: los años ya descartados (en caché) son gratis;
    # lo que se limita son los pedidos nuevos a IMPO.
    for y in year_candidates(int(number), anchors, current_year, limit=40):
        res = fetch_law(route, number, y, get, cache, refresh)
        tries.append({"year": y, "kind": res.kind, "from_cache": res.from_cache})
        last = res
        if not res.from_cache:
            fresh += 1
        if res.ok:
            return FindOutcome(res, y, tries)
        if res.kind not in NOT_THERE or fresh >= max_attempts:
            break
    return FindOutcome(last, None, tries)


# ----------------------------------------------------------------------------
# Lo que escribe el usuario
# ----------------------------------------------------------------------------

@dataclass(frozen=True)
class LawQuery:
    route: str
    number: str
    year: Optional[str] = None


_TYPE_RE = re.compile(r"\b(decreto\s*[-‑–]?\s*ley|ley|decreto)\b", re.I)
_NUMBER_RE = re.compile(r"\d{1,3}(?:\.\d{3})+|\d+")


def parse_query(text: str, kind: Optional[str] = None) -> LawQuery:
    """«Ley 18.331», «ley 18331 de 2008», «decreto 283/020», un enlace de IMPO… -> LawQuery. ValueError con mensaje claro."""
    t = (text or "").strip()
    if not t:
        raise ValueError("Escribí el número de la norma o pegá un enlace de IMPO.")

    if re.match(r"https?://", t, re.I) or t.startswith("/bases/"):
        info = parse_impo_url(t)                              # solo acepta hosts de IMPO
        if not info or info.get("kind") not in {"NORMA", "NORMA_ARTICULO"}:
            raise ValueError("Ese enlace no es de una norma de IMPO (tiene que verse como …/bases/leyes/18331-2008).")
        if info["route"] not in ALLOWED_ROUTES:
            raise ValueError(f"Por ahora solo se admiten leyes, decretos-ley y decretos (el enlace es de «{info['route']}»).")
        return LawQuery(info["route"], str(int(info["number"])), info["year"])

    word = _TYPE_RE.search(t)
    if word:
        kind = re.sub(r"[\s‑–]+", "-", word.group(1).lower())
        kind = "decreto-ley" if kind.startswith("decreto-") else kind
    kind = (kind or "ley").lower()
    if kind not in ROUTES:
        raise ValueError("Tipo de norma no admitido: elegí ley, decreto-ley o decreto.")

    rest = _TYPE_RE.sub(" ", t)
    numbers = _NUMBER_RE.findall(rest)
    if not numbers:
        raise ValueError("No encontré el número de la norma.")
    number = numbers[0].replace(".", "")
    if not (1 <= len(number) <= 6):
        raise ValueError("El número de la norma no es válido.")

    year = None
    after = rest[rest.index(numbers[0]) + len(numbers[0]):]
    m = re.match(r"\s*[/\-]\s*(\d{4}|\d{3}|\d{2})\b", after) or re.search(r"\bde\s+(\d{4})\b", after) \
        or re.search(r"(?<!\d)((?:18|19|20)\d{2})(?!\d)", after)
    if m:
        raw = m.group(1)
        if len(raw) == 4:
            year = raw
        elif len(raw) == 3:
            year = expand_three_digit_year(raw)
            if not year:
                raise ValueError(f"No pude interpretar el año «{raw}»: escribilo con 4 dígitos.")
        else:
            raise ValueError("Escribí el año con 4 dígitos (por ejemplo 2008).")
    elif len(numbers) > 1 and re.fullmatch(r"(?:18|19|20)\d{2}", numbers[1]):
        year = numbers[1]

    if year is not None and not (1830 <= int(year) <= datetime.now(timezone.utc).year + 1):
        raise ValueError("El año no es plausible.")
    return LawQuery(ROUTES[kind], str(int(number)), year)


def anchors_from_nodes(norm_ids: Iterable[str]) -> list[tuple[int, int]]:
    """(número, año) de las leyes y decretos-ley ya conocidos (comparten secuencia de numeración)."""
    out = []
    for norm_id in norm_ids:
        m = re.fullmatch(r"(?:LEYES|DECRETOS-LEYES)-(\d+)-(\d{4})", str(norm_id))
        if m:
            out.append((int(m.group(1)), int(m.group(2))))
    return out
