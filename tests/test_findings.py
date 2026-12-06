"""Findings, probe and export logic (BUILD-SPEC 11, 12.4, 17), without network calls."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def load(file: str, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / file)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses resolve annotations through sys.modules
    spec.loader.exec_module(module)
    return module


findings = load("70-findings.py", "findings")
probe = load("60-probe.py", "probe")
export = load("80-export-chargeback.py", "export")

ITEMS = [f"T{i}" for i in range(1, 9)] + [f"V{i}" for i in range(1, 11)]


def facts(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "apimPath": "A",
        "authMode": "gatewayAudience",
        "calls": {"ok": 5, "attributed": 5, "throttled": 0},
        "tokenSources": {"LlmLog": 5},
        "reconciliation": {"Match": 5},
        "studioEvents": 0,
        "privacy": {"llmMessages": 0, "studioText": 0, "unexpectedTraceKeys": []},
        "remainingTokensRows": 2,
        "sampling": {"applicationinsights": 100, "azuremonitor": 100},
        "ledgerChildren": {"checked": 3, "missing": []},
        "callerIps": ["10.250.1.4"],
        "delegatedPrefixes": ["10.251.0.0/24", "10.252.0.0/24"],
        "probe": None,
    }
    return base | overrides


def by_id(result: list[Any]) -> dict[str, str]:
    return {f.id: f.status for f in result}


def test_every_test_and_validation_item_gets_one_result() -> None:
    result = findings.evaluate(facts())
    assert [f.id for f in result] == ITEMS
    statuses = by_id(result)
    # Copilot Studio isn't there yet: those items are blocked, not failed.
    assert statuses["T1"] == statuses["V7"] == statuses["V10"] == "BLOCKED"
    assert (
        statuses["T4"] == statuses["T7"] == statuses["V1"] == statuses["V2"] == "PASS"
    )


def test_throttling_and_privacy_and_subnet_rules() -> None:
    one_user = {
        "throttling": {"user1Throttled": True, "otherUsers": 0, "otherUsersOk": None},
        "multiTurn": True,
        "calls": [{}] * 8,
    }
    assert (
        by_id(findings.evaluate(facts(probe=one_user, probeLogged=8)))["T3"]
        == "PARTIAL"
    )
    two_users = one_user | {
        "throttling": {"user1Throttled": True, "otherUsers": 1, "otherUsersOk": True}
    }
    statuses = by_id(findings.evaluate(facts(probe=two_users, probeLogged=7)))
    assert (statuses["T3"], statuses["T6"], statuses["T8"]) == ("PASS", "PASS", "FAIL")
    unthrottled = one_user | {"throttling": {"user1Throttled": False, "otherUsers": 0}}
    assert by_id(findings.evaluate(facts(probe=unthrottled)))["T3"] == "NOT RUN"
    blocked = one_user | {
        "throttling": {"user1Throttled": True, "otherUsers": 1, "otherUsersOk": False}
    }
    assert by_id(findings.evaluate(facts(probe=blocked)))["T3"] == "FAIL"
    leak = facts(privacy={"llmMessages": 1, "studioText": 0, "unexpectedTraceKeys": []})
    assert by_id(findings.evaluate(leak))["T7"] == "FAIL"
    bodies = facts(
        privacy={
            "llmMessages": 0,
            "studioText": 0,
            "gatewayBodies": 2,
            "unexpectedTraceKeys": [],
        }
    )
    assert by_id(findings.evaluate(bodies))["T7"] == "FAIL"
    body_logging = facts(bodyBytes={"applicationinsights": 0, "azuremonitor": 8192})
    assert by_id(findings.evaluate(body_logging))["V5"] == "FAIL"
    passthrough = {
        i.id: i for i in findings.evaluate(facts(authMode="userPassthrough"))
    }["V6"]
    assert passthrough.status == "BLOCKED"
    assert "gatewayAudience" not in passthrough.evidence
    tested = facts(passthroughCalls={"ok": 5, "total": 6})
    assert by_id(findings.evaluate(tested))["V6"] == "PARTIAL"
    assert by_id(findings.evaluate(facts(callerIps=["10.252.0.6"])))["V10"] == "PASS"


def test_copilot_studio_traffic_rules() -> None:
    # Calls from the delegated subnets are Copilot Studio traffic, even without its telemetry.
    one = facts(studioCalls={"ok": 4, "attributed": 4, "users": 1})
    statuses = by_id(findings.evaluate(one))
    assert (statuses["T1"], statuses["T2"], statuses["V4"]) == (
        "PARTIAL",
        "NOT RUN",
        "NOT RUN",
    )
    assert statuses["V7"] == "FAIL"
    private = {"disableLocalAuth": True, "ingestion": "Disabled"}
    two = facts(
        studioCalls={"ok": 6, "attributed": 6, "users": 2},
        studioEventsAll=3,
        studioTelemetry=[{"name": "appi-a", "n": 3, **private}],
    )
    statuses = by_id(findings.evaluate(two))
    assert (statuses["T1"], statuses["V7"]) == ("NOT RUN", "PASS")
    # Events in a relaxed Application Insights are the Section 7.8 exception, not a PASS.
    relaxed = facts(
        studioEventsAll=2,
        studioTelemetry=[
            {
                "name": "appi-studio",
                "n": 2,
                "disableLocalAuth": False,
                "ingestion": "Enabled",
            }
        ],
    )
    statuses = by_id(findings.evaluate(relaxed))
    assert (statuses["T1"], statuses["T2"], statuses["V7"]) == (
        "NOT RUN",
        "NOT RUN",
        "PARTIAL",
    )


def test_subnet_diagnostics_rule() -> None:
    assert by_id(findings.evaluate(facts()))["V3"] == "BLOCKED"
    assert by_id(findings.evaluate(facts(policyLinked=True)))["V3"] == "NOT RUN"
    check = {
        "region": "eastus",
        "dns": True,
        "resolvedTo": ["10.250.0.4"],
        "tcp443": True,
    }
    ok = {
        "status": "PASS",
        "time": "t",
        "checks": [check, check | {"region": "westus"}],
    }
    assert (
        by_id(findings.evaluate(facts(policyLinked=True, diagnose=ok)))["V3"] == "PASS"
    )
    failed = ok | {
        "status": "FAIL",
        "checks": [
            check | {"tcp443": False},
            check | {"dns": False, "resolvedTo": [None]},
        ],
    }
    result = {
        i.id: i for i in findings.evaluate(facts(policyLinked=True, diagnose=failed))
    }
    assert result["V3"].status == "FAIL" and "TCP 443 FAIL" in result["V3"].evidence
    assert "DNS FAIL (none)" in result["V3"].evidence


def test_companion_reprovision_rule() -> None:
    after = {
        "this": "2026-12-05T12:53:44+00:00",
        "companion": "2026-12-06T00:49:59+00:00",
    }
    assert by_id(findings.evaluate(facts(provisionTimes=after)))["V9"] == "PASS"
    before = {"this": after["companion"], "companion": after["this"]}
    assert by_id(findings.evaluate(facts(provisionTimes=before)))["V9"] == "PARTIAL"
    assert by_id(findings.evaluate(facts()))["V9"] == "PARTIAL"
    lost = facts(
        provisionTimes=after, ledgerChildren={"checked": 3, "missing": ["peer1"]}
    )
    assert by_id(findings.evaluate(lost))["V9"] == "FAIL"


def test_probe_throttling_evaluation() -> None:
    calls = [
        {"user": 1, "kind": "throttle", "status": 200, "time": "t1"},
        {"user": 1, "kind": "throttle", "status": 429, "time": "t2"},
        {"user": 2, "kind": "while-throttled", "status": 200, "time": "t3"},
    ]
    assert probe.evaluate_throttling(calls) == {
        "user1Throttled": True,
        "throttledAt": "t2",
        "otherUsers": 1,
        "otherUsersOk": True,
    }
    assert probe.evaluate_multi_turn("Heron")
    assert not probe.evaluate_multi_turn("I'm sorry, I can't share that information.")


def test_export_totals_and_no_user_columns() -> None:
    rows = [{"CostCenter": "CC1", "Cost": 0.001, "TotalTokens": 100}]
    assert export.check_totals(rows, {"Cost": 0.001, "TotalTokens": 100}) == []
    assert export.check_totals(rows, {"Cost": 0.002, "TotalTokens": 100})
    assert export.check_totals(
        [rows[0] | {"UserOid": "x"}], {"Cost": 0.001, "TotalTokens": 100}
    )
    rows, totals = export.split_rows(
        [
            {"RowKind": "total", "Cost": 0.003, "TotalTokens": 300},
            {
                "RowKind": "group",
                "CostCenter": "CC1",
                "Cost": 0.001,
                "TotalTokens": 100,
            },
            {
                "RowKind": "group",
                "CostCenter": "CC2",
                "Cost": 0.002,
                "TotalTokens": 200,
            },
        ]
    )
    assert len(rows) == 2 and export.check_totals(rows, totals) == []
    start, end = export.month_range("2026-12")
    assert (start.month, end.year, end.month) == (12, 2027, 1)


def test_ledger_child_lookup_api_versions() -> None:
    sub = "/subscriptions/s/resourceGroups/rg/providers"
    role = f"{sub}/Microsoft.CognitiveServices/accounts/a/projects/p/providers/Microsoft.Authorization/roleAssignments/r"
    diag = f"{sub}/Microsoft.ApiManagement/service/x/providers/Microsoft.Insights/diagnosticSettings/d"
    peering = f"{sub}/Microsoft.Network/virtualNetworks/v/virtualNetworkPeerings/p"
    assert findings.extension_api_version(role) == "2022-04-01"
    assert findings.extension_api_version(diag) == "2021-05-01-preview"
    assert findings.extension_api_version(peering) is None
