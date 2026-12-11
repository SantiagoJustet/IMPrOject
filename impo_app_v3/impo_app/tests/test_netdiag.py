"""Diagnóstico por etapas y tiempos de espera de la búsqueda en vivo. Nada sale a Internet: la red es simulada o es la
interfaz local (127.0.0.1), incluido un puerto que no contesta."""
import errno
import socket
import ssl
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from impo_engine import live, netdiag

V4, V6 = "200.40.1.1", "2800:a0::1"
GOOD = (b"HTTP/1.1 200 OK\r\nContent-Type: application/json; charset=ISO-8859-1\r\nServer: nginx\r\n\r\n"
        b'{"tipoNorma":"Ley","nroNorma":"17040","anioNorma":1998,"articulos":[]}' + b" " * 300)
EGRESS = {"ip": "34.1.2.3", "org": "AS15169 Google LLC", "country": "US"}


class FakeSock:
    """Hace de socket y de socket TLS."""

    def __init__(self, reply=b""):
        self.reply, self.sent, self.closed = reply, b"", False

    def settimeout(self, t): pass
    def sendall(self, data): self.sent += data
    def close(self): self.closed = True
    def version(self): return "TLSv1.3"

    def recv(self, n):
        out, self.reply = self.reply[:n], self.reply[n:]
        return out

    def getpeercert(self):
        return {"subject": ((("commonName", "www.impo.com.uy"),),), "issuer": ((("organizationName", "CA de prueba"),),),
                "notAfter": "Jan  1 00:00:00 2030 GMT"}


class Net:
    """Red simulada. `behavior` por IP: ok | timeout | refused | unreach | flaky (ok, timeout, ok, timeout…)."""

    def __init__(self, impo=None, controls="ok", dns_fail=(), reply=GOOD, tls_error=None, fetch_ok=True):
        impo = impo or {V4: "ok"}
        self.hosts = {"www.impo.com.uy": [(socket.AF_INET6 if ":" in ip else socket.AF_INET, ip) for ip in impo],
                      "www.gub.uy": [(socket.AF_INET, "190.1.1.1")], "www.google.com": [(socket.AF_INET, "142.250.1.1")]}
        self.behavior = {**impo, "190.1.1.1": controls, "142.250.1.1": controls}
        self.dns_fail, self.reply, self.tls_error, self.fetch_ok, self.count = set(dns_fail), reply, tls_error, fetch_ok, {}

    def resolver(self, host, port, flags, kind):
        if host in self.dns_fail or host not in self.hosts:
            raise socket.gaierror(-2, "Name or service not known")
        return [(f, socket.SOCK_STREAM, 6, "", (ip, port)) for f, ip in self.hosts[host]]

    def connector(self, family, sockaddr, timeout):
        ip = sockaddr[0]
        self.count[ip] = n = self.count.get(ip, 0) + 1
        mode = self.behavior.get(ip, "ok")
        if mode == "flaky":
            mode = "ok" if n % 2 else "timeout"
        if mode == "timeout":
            raise socket.timeout("timed out")
        if mode == "refused":
            raise ConnectionRefusedError(errno.ECONNREFUSED, "Connection refused")
        if mode == "unreach":
            raise OSError(errno.ENETUNREACH, "Network is unreachable")
        return FakeSock(self.reply)

    def fetch(self):
        return SimpleNamespace(ok=self.fetch_ok, kind="JSON" if self.fetch_ok else "RED", status=200 if self.fetch_ok else None,
                               error="" if self.fetch_ok else "ConnectTimeout: no se pudo abrir la conexión")

    def run(self, **kw):
        net = self

        class Ctx:
            def wrap_socket(self, sock, server_hostname=None):
                if net.tls_error:
                    raise net.tls_error
                return sock

        return netdiag.run_diagnostic(resolver=self.resolver, connector=self.connector, context=Ctx(), fetch=self.fetch,
                                      egress=lambda: EGRESS, timeout=0.1, deadline=5, **kw)


# ----------------------------------------------------------------------------
# Veredictos (red simulada)
# ----------------------------------------------------------------------------

def test_everything_works():
    r = Net().run()
    assert r["verdict"] == "TODO_OK"
    entry = r["impo_443"]["addresses"][0]
    assert entry["tls"]["version"] == "TLSv1.3" and entry["http"]["status"] == 200 and r["salida"]["ip"] == "34.1.2.3"


def test_no_answer_from_impo_while_controls_connect():
    r = Net(impo={V4: "timeout"}).run()
    assert r["verdict"] == "IMPO_NO_CONTESTA"
    text = " ".join(r["summary"])
    assert "34.1.2.3" in text and "www.gub.uy" in text and "puerto 80" in text
    assert [a["error"] for a in r["impo_443"]["addresses"][0]["tcp"]] == ["TIMEOUT", "TIMEOUT"]


def test_refused_unreachable_and_no_internet():
    assert Net(impo={V4: "refused"}).run()["verdict"] == "IMPO_RECHAZA"
    assert Net(impo={V4: "unreach"}).run()["verdict"] == "IMPO_INALCANZABLE"
    assert Net(impo={V4: "timeout"}, controls="timeout").run()["verdict"] == "SIN_SALIDA_A_INTERNET"


def test_dns_failure_only_for_impo():
    r = Net(dns_fail={"www.impo.com.uy"}).run()
    assert r["verdict"] == "DNS_DE_IMPO_FALLA" and r["impo_443"]["dns"]["error"] == "DNS"


def test_broken_ipv6_with_working_ipv4():
    r = Net(impo={V6: "timeout", V4: "ok"}).run()
    assert r["verdict"] == "IPV6_ROTO_IPV4_OK" and "IPv4" in r["summary"][0]


def test_intermittent_connection():
    r = Net(impo={V4: "flaky"}).run()
    assert r["verdict"] == "INTERMITENTE" and "1 de 2" in r["summary"][0]


def test_tls_certificate_and_http_failures():
    r = Net(tls_error=ssl.SSLCertVerificationError("certificate verify failed")).run()
    assert r["verdict"] == "TLS_FALLA" and "reemplazando" in r["summary"][0]
    forbidden = b"HTTP/1.1 403 Forbidden\r\nServer: waf\r\n\r\n<html>Forbidden</html>"
    r = Net(reply=forbidden).run()
    assert r["verdict"] == "HTTP_403" and "waf" in r["summary"][0]
    access = b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n\r\n<html><head><title>Ingreso - IMPO</title></head>"
    assert Net(reply=access).run()["verdict"] == "HTTP_PAGINA_DE_ACCESO"


def test_manual_stages_work_but_the_search_code_fails():
    r = Net(fetch_ok=False).run()
    assert r["verdict"] == "FALLA_SOLO_EN_EL_BUSCADOR" and "ConnectTimeout" in " ".join(r["summary"])


def test_a_stage_that_never_finishes_does_not_hang_the_report():
    net = Net()
    slow = lambda *a: (time.sleep(1.5), net.connector(*a))[1]
    started = time.monotonic()
    r = netdiag.run_diagnostic(resolver=net.resolver, connector=slow, context=None, fetch=net.fetch,
                               egress=lambda: EGRESS, timeout=0.1, deadline=0.3)
    assert time.monotonic() - started < 1.2
    assert r["verdict"] == "INCOMPLETO" and "sin terminar" in r["impo_443"]["error"]


def test_a_failing_stage_is_reported_not_raised():
    net = Net()
    r = netdiag.run_diagnostic(resolver=net.resolver, connector=net.connector, context=None, fetch=net.fetch,
                               egress=lambda: 1 / 0, timeout=0.1, deadline=5)
    assert "ZeroDivisionError" in r["salida"]["error"] and r["verdict"]


def test_classify_error():
    assert netdiag.classify_error(socket.timeout("timed out")) == "TIMEOUT"
    assert netdiag.classify_error(ssl.SSLError("The handshake operation timed out")) == "TIMEOUT"
    assert netdiag.classify_error(ConnectionRefusedError()) == "RECHAZADA"
    assert netdiag.classify_error(ConnectionResetError()) == "RESET"
    assert netdiag.classify_error(socket.gaierror(-2, "x")) == "DNS"
    assert netdiag.classify_error(OSError(errno.EHOSTUNREACH, "x")) == "SIN_RUTA"
    assert netdiag.classify_error(ssl.SSLCertVerificationError("x")) == "CERTIFICADO"
    assert netdiag.classify_error(ssl.SSLError("bad record mac")) == "TLS"


def test_the_environment_report_hides_proxy_credentials(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://user:secreto@proxy.local:3128")
    env = netdiag.environment()
    assert "secreto" not in str(env) and "proxy.local" in str(env)


# ----------------------------------------------------------------------------
# Mensaje de error de la búsqueda
# ----------------------------------------------------------------------------

def test_describe_network_error_keeps_the_real_cause():
    import requests
    from urllib3.exceptions import ConnectTimeoutError, MaxRetryError
    inner = ConnectTimeoutError(None, "Connection to www.impo.com.uy timed out. (connect timeout=10.0)")
    err = requests.exceptions.ConnectTimeout(MaxRetryError(None, "/bases/leyes/20132-2022?json=true", inner))
    text = live.describe_network_error(err)
    assert text.startswith("ConnectTimeout: no se pudo abrir la conexión") and "connect timeout=10.0" in text
    assert live.describe_network_error(TimeoutError("lento")) == "TimeoutError: falló la conexión [lento]"
    assert live.describe_network_error(ConnectionError("sin red")).startswith("ConnectionError: no se pudo abrir la conexión")


# ----------------------------------------------------------------------------
# Sockets locales reales
# ----------------------------------------------------------------------------

def test_probe_host_against_a_real_local_http_server():
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = b'{"articulos": []}' + b" " * 400
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a): pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        out = netdiag.probe_host("127.0.0.1", server.server_port, tls=False, http_path="/x", attempts=1, timeout=3)
    finally:
        server.shutdown()
    entry = out["addresses"][0]
    assert out["dns"]["ok"] and entry["tcp"][0]["ok"] and entry["http"]["status"] == 200 and entry["http"]["ok"]


@pytest.fixture
def blackhole():
    """Puerto local con la cola de conexiones llena: los nuevos intentos no reciben respuesta (como un filtro que descarta)."""
    if not sys.platform.startswith("linux"):
        pytest.skip("usa el comportamiento de la cola de conexiones de Linux")
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(0)
    port, fillers = srv.getsockname()[1], []
    for _ in range(8):
        c = socket.socket()
        c.settimeout(0.5)
        try:
            c.connect(("127.0.0.1", port))
            fillers.append(c)
        except OSError:
            c.close()
            break
    probe = socket.socket()
    probe.settimeout(0.3)
    try:
        probe.connect(("127.0.0.1", port))
        pytest.skip("este sistema no deja el puerto sin respuesta")
    except OSError:
        pass
    finally:
        probe.close()
    yield port
    for c in fillers + [srv]:
        c.close()


def test_probe_host_sees_a_port_that_never_answers_as_timeout(blackhole):
    out = netdiag.probe_host("127.0.0.1", blackhole, tls=False, attempts=1, timeout=0.4)
    assert out["addresses"][0]["tcp"][0]["error"] == "TIMEOUT"


def test_search_request_gives_up_after_two_short_connection_attempts(blackhole, monkeypatch):
    """Antes: tres intentos de 30 s (~90 s). Ahora: dos de CONNECT_TIMEOUT (aquí 0,4 s en vez de 10 s)."""
    import requests
    monkeypatch.setattr(live, "CONNECT_TIMEOUT", 0.4)
    monkeypatch.setattr(live, "_SESSION", None)
    monkeypatch.setattr(live, "_THROTTLE", live.Throttle(0.0))
    monkeypatch.setattr(live, "_BUDGET", live.RequestBudget(1000))
    started = time.monotonic()
    with pytest.raises(requests.exceptions.ConnectTimeout) as caught:
        live.default_get(f"https://127.0.0.1:{blackhole}/x", None, 30.0)
    elapsed = time.monotonic() - started
    assert 0.7 < elapsed < 1.6, elapsed
    text = live.describe_network_error(caught.value)
    assert text.startswith("ConnectTimeout: no se pudo abrir la conexión") and "connect timeout=0.4" in text
