"""TECH-04: guardas de cobertura y validez de openapi.json.

- Toda ruta /api/v1 debe estar documentada en openapi.json, salvo las rutas
  heredadas listadas en tests/openapi_undocumented_baseline.txt.
- La lista base solo puede reducirse: si una ruta de la lista ya está
  documentada o ya no existe, la prueba pide eliminarla.
- Toda operación documentada debe corresponder a una ruta real.
"""

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SPEC_PATH = ROOT / "openapi.json"
BASELINE_PATH = Path(__file__).resolve().parent / "openapi_undocumented_baseline.txt"
HTTP_METHODS = {"get", "post", "put", "patch", "delete"}


def _load_spec():
    with SPEC_PATH.open(encoding="utf-8") as fh:
        return json.load(fh)


def _documented(spec):
    return {
        (method.upper(), re.sub(r"\{[^}]+\}", "{}", path))
        for path, ops in spec["paths"].items()
        for method in ops
        if method in HTTP_METHODS
    }


def _routes(app):
    routes = set()
    for rule in app.url_map.iter_rules():
        if not rule.rule.startswith("/api/v1"):
            continue
        normalized = re.sub(r"<[^>]+>", "{}", rule.rule)
        for method in rule.methods - {"HEAD", "OPTIONS"}:
            routes.add((method, normalized))
    return routes


def _baseline():
    entries = set()
    for line in BASELINE_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        method, path = line.split(" ", 1)
        entries.add((method, path))
    return entries


def test_new_routes_are_documented(flask_app):
    missing = _routes(flask_app) - _documented(_load_spec()) - _baseline()
    assert not missing, (
        "Rutas sin documentar en openapi.json (documéntalas; no las agregues a la lista base): "
        + ", ".join(f"{m} {p}" for m, p in sorted(missing, key=lambda x: (x[1], x[0])))
    )


def test_baseline_only_shrinks(flask_app):
    routes = _routes(flask_app)
    documented = _documented(_load_spec())
    stale = {entry for entry in _baseline() if entry not in routes or entry in documented}
    assert not stale, (
        "Elimina de tests/openapi_undocumented_baseline.txt las entradas ya documentadas o inexistentes: "
        + ", ".join(f"{m} {p}" for m, p in sorted(stale, key=lambda x: (x[1], x[0])))
    )


def test_documented_operations_exist(flask_app):
    phantom = _documented(_load_spec()) - _routes(flask_app)
    assert not phantom, "Operaciones documentadas sin ruta real: " + ", ".join(
        f"{m} {p}" for m, p in sorted(phantom)
    )


def test_path_parameters_are_declared():
    spec = _load_spec()
    problems = []
    for path, ops in spec["paths"].items():
        names = set(re.findall(r"\{([^}]+)\}", path))
        level = {p["name"] for p in ops.get("parameters", []) if p.get("in") == "path"}
        for method, op in ops.items():
            if method not in HTTP_METHODS:
                continue
            declared = level | {
                p.get("name") for p in op.get("parameters", []) if isinstance(p, dict) and p.get("in") == "path"
            }
            if names - declared:
                problems.append(f"{method.upper()} {path}: {sorted(names - declared)}")
    assert not problems, "Parámetros de ruta sin declarar: " + "; ".join(problems)


def test_spec_is_valid_openapi():
    validator = pytest.importorskip("openapi_spec_validator")
    validator.validate(_load_spec())
