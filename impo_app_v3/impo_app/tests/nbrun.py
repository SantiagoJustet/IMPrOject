"""Ejecuta celdas de un notebook de Colab fuera de Colab (sin red). Solo para pruebas diferenciales."""
import json
import os
from pathlib import Path


def _ensure_notebook_deps():
    """Los notebooks importan tqdm e IPython (Colab los trae). Si no están instalados se sustituyen por módulos
    mínimos, para que las pruebas diferenciales corran en cualquier entorno sin dependencias de más."""
    import sys
    import types

    try:
        import tqdm.auto  # noqa: F401
    except ImportError:
        pkg, auto = types.ModuleType("tqdm"), types.ModuleType("tqdm.auto")
        auto.tqdm = lambda iterable=None, *a, **k: iterable
        pkg.auto = auto
        sys.modules["tqdm"], sys.modules["tqdm.auto"] = pkg, auto
    try:
        from IPython.display import display  # noqa: F401
    except ImportError:
        pkg, disp = types.ModuleType("IPython"), types.ModuleType("IPython.display")
        disp.display = lambda *a, **k: None
        pkg.display = disp
        sys.modules["IPython"], sys.modules["IPython.display"] = pkg, disp


def run_notebook_cells(nb_path, workdir, cells, overrides_after=None, patches=None, quiet=True):
    """Ejecuta `cells` (lista de índices) del notebook en `workdir`.
    `overrides_after`: {indice_celda: {variable: valor}} para fijar opciones tras esa celda.
    `patches`: {indice_celda: [(texto_viejo, texto_nuevo), ...]} para cambiar el código de una celda antes de ejecutarla
    (se usa para procesar otra norma de origen: NORM_NUMBER / NORM_YEAR de la celda 1).
    Devuelve el espacio de nombres resultante."""
    import contextlib
    import io

    _ensure_notebook_deps()
    nb = json.load(open(nb_path, encoding="utf-8"))
    ns = {"__name__": "__main__", "display": lambda *a, **k: None}
    cwd = os.getcwd()
    os.chdir(workdir)
    try:
        for i in cells:
            cell = nb["cells"][i]
            if cell["cell_type"] != "code":
                continue
            src = "\n".join(l for l in "".join(cell["source"]).splitlines() if not l.strip().startswith("!"))
            for old, new in (patches or {}).get(i, []):
                assert old in src, f"parche no aplicable en la celda {i}: {old!r}"
                src = src.replace(old, new)
            sink = io.StringIO()
            with contextlib.redirect_stdout(sink) if quiet else contextlib.nullcontext():
                exec(compile(src, f"{Path(nb_path).name}[{i}]", "exec"), ns)
            ns.update((overrides_after or {}).get(i, {}))
    finally:
        os.chdir(cwd)
    return ns
