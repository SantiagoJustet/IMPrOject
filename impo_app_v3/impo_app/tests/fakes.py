"""IMPO simulado para las pruebas: JSON si la norma existe, página «Ingreso - IMPO» si no."""
import json
import re

from impo_engine.live import Response

DENIED = ("<html><head><title>Ingreso - IMPO</title></head><body>No existe un servicio vigente que lo habilite."
          "</body></html>")


def law_json(number, year, title="NORMA", extra_text=""):
    return json.dumps({"tipoNorma": "Ley", "nroNorma": str(number), "anioNorma": int(year), "nombreNorma": title,
                       "fechaPromulgacion": f"11/08/{year}", "fechaPublicacion": f"20/08/{year}",
                       "articulos": [{"nroArticulo": "1", "textoArticulo": "<p>Texto.</p>" + extra_text}]}, ensure_ascii=False)


class FakeIMPO:
    """Responde como IMPO: JSON si la norma existe, página «Ingreso - IMPO» si no."""

    def __init__(self, laws=None, raises=None, status=200):
        self.laws = laws or {}                      # (ruta, número, año) -> texto JSON
        self.raises, self.status = raises, status
        self.calls = []

    def __call__(self, url, params=None, timeout=30):
        self.calls.append((url, params))
        if self.raises:
            raise self.raises
        m = re.fullmatch(r"https://www\.impo\.com\.uy/bases/([a-z-]+)/(\d+)-(\d{4})", url)
        assert m, f"URL inesperada: {url}"
        assert params == {"json": "true"}
        key = (m.group(1), int(m.group(2)), int(m.group(3)))
        if key in self.laws:
            return Response(200, "application/json; charset=ISO-8859-1", self.laws[key], url)
        return Response(self.status, "text/html", DENIED, url)
