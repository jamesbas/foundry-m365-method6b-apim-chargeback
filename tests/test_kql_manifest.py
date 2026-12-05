"""Keeps kql/functions.json, the kql/fn6b_*.kql files, modules/kql-functions.bicep and the
fixture tests in step (BUILD-SPEC 10). Offline: the fixtures themselves run in the workspace
through tests/kql/run_kql_tests.py."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = json.loads((ROOT / "kql" / "functions.json").read_text(encoding="utf-8"))
NAMES = [f["name"] for f in MANIFEST["functions"]]

_spec = importlib.util.spec_from_file_location(
    "run_kql_tests", ROOT / "tests" / "kql" / "run_kql_tests.py"
)
assert _spec is not None and _spec.loader is not None
runner = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = runner
_spec.loader.exec_module(runner)


def test_manifest_matches_the_bicep_module() -> None:
    bicep = (ROOT / "infra" / "modules" / "kql-functions.bicep").read_text(
        encoding="utf-8"
    )
    loaded = re.findall(
        r"^\s*(fn6b_\w+): loadTextContent\('\.\./\.\./kql/(fn6b_\w+)\.kql'\)",
        bicep,
        re.MULTILINE,
    )
    assert [key for key, _ in loaded] == NAMES
    assert all(key == file for key, file in loaded)


def test_every_function_has_a_fixture_test() -> None:
    tested = " ".join(
        p.read_text(encoding="utf-8")
        for p in (ROOT / "tests" / "kql").glob("test_*.kql")
    )
    assert [n for n in NAMES if f"{n}(" not in tested] == []


def test_fixture_query_inlines_the_functions_and_keeps_test_tables() -> None:
    test = (ROOT / "tests" / "kql" / "test_gateway_calls.kql").read_text(
        encoding="utf-8"
    )
    query = runner.build_query(test, runner.load_functions())
    # Inlined under a fixture_ name so it never clashes with the deployed saved function.
    assert "let fixture_fn6b_GatewayCalls = (start:datetime, end:datetime) {" in query
    assert "fixture_fn6b_GatewayCalls(datetime(" in query
    # The test defines ApiManagementGatewayLogs itself, so no empty stand-in replaces it.
    assert query.count("let ApiManagementGatewayLogs =") == 1
