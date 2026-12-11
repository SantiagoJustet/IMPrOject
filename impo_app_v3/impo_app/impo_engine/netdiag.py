"""
Diagnóstico de red hacia IMPO, por etapas. Sin Streamlit; solo biblioteca estándar (y `requests` para la IP de salida).

Por qué existe: cuando la búsqueda en vivo falla con «ConnectTimeout», el mensaje solo dice que no se pudo abrir la
conexión; no dice DÓNDE se corta. Para cada dirección que devuelve el DNS, esto separa:

    1. DNS       ¿el servidor encuentra las direcciones de IMPO? ¿IPv4, IPv6 o ambas?
    2. TCP       ¿abre una conexión? «TIMEOUT» (nadie contesta: lo típico de un filtro que descarta paquetes) no es lo
                 mismo que «RECHAZADA» (alguien contesta que no) ni que «SIN_RUTA» (el servidor no sabe llegar).
    3. TLS       ¿se completa el cifrado y el certificado es el de IMPO?
    4. HTTP      ¿IMPO contesta? (estado, tipo de contenido, inicio del cuerpo)
    5. Buscador  el MISMO código que usa la búsqueda en vivo (`requests`, reintentos, proxy del entorno).

y lo compara con servidores de control (otro sitio del Estado y uno cualquiera), con el puerto 80 y con la IP de
salida del servidor. No guarda nada. Toda la red pasa por funciones inyectables: las pruebas no salen a Internet.

Esto DIAGNOSTICA; no esquiva nada. Si el resultado es «IMPO_NO_CONTESTA» desde un servidor y no desde otro, la salida
correcta es hablar con IMPO, no rodear el filtro.
"""
from __future__ import annotations

import errno
import os
import platform
import re
import socket
import ssl
import threading
import time
from datetime import datetime, timezone
from typing import Callable, Optional

IMPO_HOST = "www.impo.com.uy"
PROBE = ("leyes", 17040, 1998)          # 2 artículos; el resolutor la confirmó como JSON desde Colab el 04/12/2026
CONTROL_HOSTS = ("www.gub.uy", "www.google.com")
USER_AGENT = "impo-grafo-diagnostico/1.1"
ATTEMPT_TIMEOUT = 6.0                   # segundos por intento de conexión / TLS / HTTP
DEADLINE = 75.0                         # tope de todo el diagnóstico
_FAMILY = {socket.AF_INET: "IPv4", socket.AF_INET6: "IPv6"}


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _secs(started: float) -> float:
    return round(time.monotonic() - started, 2)


def classify_error(exc: BaseException) -> str:
    """Una palabra por tipo de fallo: lo que permite distinguir causas."""
    if isinstance(exc, ssl.SSLCertVerificationError):
        return "CERTIFICADO"
    if isinstance(exc, (socket.timeout, TimeoutError)) or "timed out" in str(exc).lower():
        return "TIMEOUT"
    if isinstance(exc, ConnectionRefusedError):
        return "RECHAZADA"
    if isinstance(exc, ConnectionResetError):
        return "RESET"
    if isinstance(exc, socket.gaierror):
        return "DNS"
    if isinstance(exc, ssl.SSLError):
        return "TLS"
    if isinstance(exc, OSError) and getattr(exc, "errno", None) in (errno.ENETUNREACH, errno.EHOSTUNREACH):
        return "SIN_RUTA"
    return type(exc).__name__


def _close(sock) -> None:
    try:
        sock.close()
    except Exception:
        pass


def _connect(family, sockaddr, timeout):
    sock = socket.socket(family, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(sockaddr)
    except BaseException:
        sock.close()
        raise
    return sock


# ----------------------------------------------------------------------------
# Etapas
# ----------------------------------------------------------------------------

def _resolve(host, port, resolver):
    started = time.monotonic()
    try:
        infos = resolver(host, port, 0, socket.SOCK_STREAM)
    except OSError as exc:
        return [], {"ok": False, "seconds": _secs(started), "error": classify_error(exc), "detail": str(exc)[:120]}
    seen, addrs = set(), []
    for family, _t, _p, _c, sockaddr in infos:
        if (family, sockaddr[0]) not in seen:
            seen.add((family, sockaddr[0]))
            addrs.append((family, sockaddr))
    return addrs, {"ok": True, "seconds": _secs(started),
                   "addresses": [f"{_FAMILY.get(f, f)} {sa[0]}" for f, sa in addrs]}


def _tls(sock, host, timeout, context):
    started = time.monotonic()
    try:
        sock.settimeout(timeout)
        conn = (context or ssl.create_default_context()).wrap_socket(sock, server_hostname=host)
    except Exception as exc:
        return None, {"ok": False, "seconds": _secs(started), "error": classify_error(exc), "detail": str(exc)[:160]}
    cert = conn.getpeercert() or {}

    def pick(field, *names):
        flat = {k: v for part in cert.get(field, ()) for k, v in part}
        return next((flat[n] for n in names if n in flat), None)

    return conn, {"ok": True, "seconds": _secs(started), "version": conn.version(),
                  "subject": pick("subject", "commonName"), "issuer": pick("issuer", "organizationName", "commonName"),
                  "expires": cert.get("notAfter")}


def _http(conn, host, path, timeout):
    started = time.monotonic()
    request = (f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUser-Agent: {USER_AGENT}\r\nAccept: application/json\r\n"
               "Accept-Encoding: identity\r\nConnection: close\r\n\r\n").encode("ascii")
    data = b""
    try:
        conn.settimeout(timeout)
        conn.sendall(request)
        while True:                                   # encabezados completos y un poco de cuerpo
            end = data.find(b"\r\n\r\n")
            if (end >= 0 and len(data) - end >= 300) or len(data) > 16384:
                break
            chunk = conn.recv(4096)
            if not chunk:
                break
            data += chunk
    except Exception as exc:
        return {"ok": False, "seconds": _secs(started), "error": classify_error(exc), "detail": str(exc)[:160]}
    head, _, body = data.partition(b"\r\n\r\n")
    lines = head.decode("latin-1", "replace").split("\r\n")
    m = re.match(r"HTTP/\d(?:\.\d)? (\d{3})", lines[0] if lines else "")
    headers = {k.strip().lower(): v.strip() for k, v in (ln.split(":", 1) for ln in lines[1:] if ":" in ln)}
    start = re.sub(r"\s+", " ", body[:400].decode("latin-1", "replace")).strip()[:160]
    status = int(m.group(1)) if m else None
    return {"ok": status == 200 and start.startswith("{"), "status": status, "seconds": _secs(started),
            "content_type": headers.get("content-type"), "server": headers.get("server"),
            "location": headers.get("location"), "body_start": start,
            "pagina_de_acceso": bool(re.search(r"Ingreso\s*-\s*IMPO", start))}


def probe_host(host: str, port: int = 443, *, tls: bool = True, http_path: Optional[str] = None, attempts: int = 2,
               timeout: float = ATTEMPT_TIMEOUT, resolver: Callable = socket.getaddrinfo,
               connector: Callable = _connect, context=None) -> dict:
    """DNS -> TCP (cada dirección, `attempts` veces) -> TLS -> HTTP, sobre la primera conexión lograda de cada dirección."""
    out: dict = {"host": host, "port": port}
    addrs, out["dns"] = _resolve(host, port, resolver)
    out["addresses"] = []
    for family, sockaddr in addrs:
        entry = {"family": _FAMILY.get(family, str(family)), "ip": sockaddr[0], "tcp": []}
        kept = None
        for _ in range(attempts):
            started = time.monotonic()
            try:
                sock = connector(family, sockaddr, timeout)
            except Exception as exc:
                entry["tcp"].append({"ok": False, "seconds": _secs(started), "error": classify_error(exc),
                                     "detail": str(exc)[:120]})
                continue
            entry["tcp"].append({"ok": True, "seconds": _secs(started)})
            if kept is None:
                kept = sock
            else:
                _close(sock)
        if kept is not None:
            conn = kept
            if tls:
                conn, entry["tls"] = _tls(kept, host, timeout, context)
                if conn is None:
                    _close(kept)
            if conn is not None and http_path:
                entry["http"] = _http(conn, host, http_path, timeout)
            if conn is not None:
                _close(conn)
        out["addresses"].append(entry)
    return out


def egress_info(get: Optional[Callable] = None, timeout: float = 6.0) -> dict:
    """IP con la que el servidor sale a Internet (y su red), para comparar con otros entornos (por ejemplo Colab)."""
    try:
        import requests
    except ImportError:
        return {"error": "requests no está instalado"}
    get = get or requests.get
    last = ""
    for url in ("https://ipinfo.io/json", "https://api.ipify.org?format=json"):
        try:
            data = get(url, timeout=timeout, headers={"User-Agent": USER_AGENT}).json()
            return {"source": url, **{k: data[k] for k in ("ip", "city", "region", "country", "org") if data.get(k)}}
        except Exception as exc:
            last = f"{type(exc).__name__}: {str(exc)[:100]}"
    return {"error": last}


def environment() -> dict:
    redact = lambda v: re.sub(r"//[^/@\s]*@", "//***@", v)
    proxies = {k: redact(v) for k, v in os.environ.items() if k.lower() in ("http_proxy", "https_proxy", "all_proxy", "no_proxy")}
    info = {"python": platform.python_version(), "sistema": platform.platform(), "proxy_en_el_entorno": proxies or "ninguno"}
    for name in ("requests", "urllib3"):
        try:
            info[name] = __import__(name).__version__
        except Exception:
            info[name] = None
    return info


def search_path_stage(fetch: Optional[Callable] = None) -> dict:
    """El mismo código que usa la búsqueda en vivo, sin caché."""
    if fetch is None:
        from . import live
        fetch = lambda: live.fetch_law(*PROBE)
    started = time.monotonic()
    res = fetch()
    return {"ok": res.ok, "kind": res.kind, "status": res.status, "seconds": _secs(started), "error": res.error}


# ----------------------------------------------------------------------------
# Veredicto
# ----------------------------------------------------------------------------

def _reached(host_report: dict) -> list:
    return [e for e in host_report.get("addresses", []) if any(a["ok"] for a in e["tcp"])]


def summarize(report: dict) -> tuple[str, list]:
    """(veredicto, líneas). La primera línea es el titular; el resto, el detalle que lo respalda."""
    impo = report["impo_443"]
    controls = [v for k, v in report.items() if k.startswith("control_") and "host" in v]
    good_controls = ", ".join(c["host"] for c in controls if _reached(c))
    egress = report.get("salida", {})
    where = f"{egress.get('ip', 'IP desconocida')}" + (f" · {egress['org']}" if egress.get("org") else "") \
        + (f" · {egress['country']}" if egress.get("country") else "")
    search = report.get("buscador", {})
    tail = [f"IP de salida del servidor: {where}.",
            f"Buscador (el código real de la app, Ley 17.040): {search.get('kind', '?')}"
            f"{' en ' + str(search['seconds']) + ' s' if search.get('seconds') is not None else ''}"
            f"{' — ' + search['error'] if search.get('error') else ''}."]

    if "error" in impo:
        return "INCOMPLETO", [f"El diagnóstico de IMPO no terminó: {impo['error']}."] + tail

    addrs = impo["addresses"]
    reached = _reached(impo)
    names = ", ".join(f"{e['ip']}" for e in addrs)
    p80 = report.get("impo_80", {})
    p80_text = ("puerto 80: conecta" if _reached(p80) else "puerto 80: tampoco conecta") if "addresses" in p80 else ""

    if not impo["dns"]["ok"]:
        if good_controls:
            return "DNS_DE_IMPO_FALLA", [f"El servidor no logra resolver {IMPO_HOST} ({impo['dns'].get('detail', '')}), "
                                         f"pero sí abre conexiones con {good_controls}."] + tail
        return "SIN_SALIDA_A_INTERNET", ["El servidor no resuelve ni IMPO ni los sitios de control: el problema es de la "
                                         "salida a Internet de este servidor, no de IMPO."] + tail

    if not reached:
        kinds = sorted({a["error"] for e in addrs for a in e["tcp"] if not a["ok"]})
        if not good_controls:
            return "SIN_SALIDA_A_INTERNET", ["El servidor no logra abrir conexiones ni con IMPO ni con los sitios de control: "
                                             "el problema es de la salida a Internet de este servidor, no de IMPO."] + tail
        if kinds == ["TIMEOUT"]:
            head = (f"Ninguna de las {len(addrs)} dirección(es) de IMPO ({names}) contestó al intento de conexión (se agotó el "
                    f"tiempo: los paquetes se pierden sin respuesta), mientras que con {good_controls} sí se conecta.")
            return "IMPO_NO_CONTESTA", [head,
                    "Es lo que se ve cuando algo descarta el tráfico que sale de esa IP hacia IMPO (un filtro, en IMPO o en el "
                    "camino) o cuando IMPO no atiende. No depende de la norma buscada ni del código de la app.", p80_text] + tail
        if "RECHAZADA" in kinds:
            return "IMPO_RECHAZA", [f"IMPO ({names}) rechazó activamente la conexión (RST) mientras que con {good_controls} "
                                    "sí se conecta: alguien en el destino cierra el puerto a esta IP.", p80_text] + tail
        return "IMPO_INALCANZABLE", [f"No se logra abrir conexión con IMPO ({names}): {', '.join(kinds)}; con {good_controls} sí.",
                                     p80_text] + tail

    v4_ok = any(e["family"] == "IPv4" for e in reached)
    v6 = [e for e in addrs if e["family"] == "IPv6"]
    if v4_ok and v6 and not any(e["family"] == "IPv6" for e in reached):
        return "IPV6_ROTO_IPV4_OK", [f"Las direcciones IPv4 de IMPO conectan pero las IPv6 ({', '.join(e['ip'] for e in v6)}) no: "
                                     "cada pedido puede perder el tiempo de espera en IPv6 antes de pasar a IPv4. "
                                     "Forzar IPv4 lo evita."] + tail

    flaky = [e for e in reached if not all(a["ok"] for a in e["tcp"])]
    if flaky:
        bad = sum(1 for e in flaky for a in e["tcp"] if not a["ok"])
        total = sum(len(e["tcp"]) for e in flaky)
        return "INTERMITENTE", [f"La conexión con IMPO funciona a veces: {bad} de {total} intentos fallaron en "
                                f"{', '.join(e['ip'] for e in flaky)}. Repetí el diagnóstico; si el patrón sigue, IMPO o la red "
                                "de este servidor están inestables."] + tail

    entry = sorted(reached, key=lambda e: e["family"] != "IPv4")[0]
    tls, http = entry.get("tls"), entry.get("http")
    if tls and not tls["ok"]:
        extra = (" Algo en el camino está reemplazando el certificado de IMPO." if tls["error"] == "CERTIFICADO" else "")
        return "TLS_FALLA", [f"Se abre la conexión con {entry['ip']} pero falla el cifrado (TLS): {tls['error']} "
                             f"({tls.get('detail', '')}).{extra}"] + tail
    if http and not http["ok"]:
        if "error" in http:
            return "HTTP_SIN_RESPUESTA", [f"Conecta y cifra bien, pero IMPO no contesta el pedido HTTP: {http['error']}."] + tail
        if http.get("pagina_de_acceso"):
            return "HTTP_PAGINA_DE_ACCESO", ["IMPO contesta, pero con la página «Ingreso - IMPO» en vez del JSON de una norma "
                                             "que sí existe."] + tail
        return f"HTTP_{http['status']}", [f"IMPO contesta HTTP {http['status']} (tipo {http.get('content_type')}, servidor "
                                          f"{http.get('server')}); inicio de la respuesta: «{http.get('body_start')}»."] + tail

    if search and not search.get("ok"):
        proxies = report.get("environment", {}).get("proxy_en_el_entorno")
        return "FALLA_SOLO_EN_EL_BUSCADOR", ["Las etapas manuales (DNS, conexión, TLS, HTTP) andan, pero el código de la "
                                             f"búsqueda falla ({search.get('kind')}). Revisar proxy del entorno ({proxies}), "
                                             "reintentos y certificados."] + tail
    return "TODO_OK", [f"IMPO responde bien desde este servidor: DNS, conexión, TLS y HTTP andan"
                       f"{' (' + http['content_type'] + ')' if http and http.get('content_type') else ''} y el buscador leyó "
                       "la norma de prueba."] + tail


# ----------------------------------------------------------------------------
# Todo junto
# ----------------------------------------------------------------------------

def run_diagnostic(*, resolver: Callable = socket.getaddrinfo, connector: Callable = _connect, context=None,
                   fetch: Optional[Callable] = None, egress: Optional[Callable] = None,
                   timeout: float = ATTEMPT_TIMEOUT, deadline: float = DEADLINE) -> dict:
    """Corre todas las etapas en paralelo (cada una con su tope) y devuelve el informe con veredicto."""
    route, number, year = PROBE
    kw = dict(timeout=timeout, resolver=resolver, connector=connector, context=context)
    jobs = {
        "impo_443": lambda: probe_host(IMPO_HOST, 443, http_path=f"/bases/{route}/{number}-{year}?json=true", **kw),
        "impo_80": lambda: probe_host(IMPO_HOST, 80, tls=False, attempts=1, **kw),
        "buscador": lambda: search_path_stage(fetch),
        "salida": lambda: (egress or egress_info)(),
    }
    for host in CONTROL_HOSTS:
        jobs[f"control_{host}"] = lambda host=host: probe_host(host, 443, attempts=1, **kw)

    results: dict = {}

    def runner(name, fn):
        try:
            results[name] = fn()
        except Exception as exc:
            results[name] = {"error": f"{type(exc).__name__}: {str(exc)[:160]}"}

    threads = [threading.Thread(target=runner, args=item, daemon=True) for item in jobs.items()]
    started = time.monotonic()
    for t in threads:
        t.start()
    for t in threads:
        t.join(max(0.0, deadline - (time.monotonic() - started)))
    for name in jobs:
        results.setdefault(name, {"error": f"sin terminar a los {deadline:.0f} s"})

    report = {"when_utc": _utc_now(), "environment": environment(), **results}
    report["verdict"], report["summary"] = summarize(report)
    report["summary"] = [line for line in report["summary"] if line]
    return report
