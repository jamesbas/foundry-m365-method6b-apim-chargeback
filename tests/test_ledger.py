"""Reuse ledger children (BUILD-SPEC 4.3): appended in creation order, never duplicated."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.lib.ledger import LedgerError, add_children, main, remove_children

VNET = (
    "/subscriptions/s/resourceGroups/rg/providers/Microsoft.Network/virtualNetworks/gw"
)


def child(n: int) -> dict[str, str]:
    return {
        "childId": f"{VNET}/virtualNetworkPeerings/to-pp{n}",
        "parentResourceId": VNET,
        "type": "vnetPeering",
    }


def test_children_are_appended_once_in_order() -> None:
    ledger: dict = {"children": []}

    assert len(add_children(ledger, [child(1), child(2)], "azd provision")) == 2
    again = [child(2) | {"childId": child(2)["childId"].upper()}, child(3)]
    assert [c["childId"] for c in add_children(ledger, again, "azd provision")] == [
        child(3)["childId"]
    ]
    assert [c["childId"] for c in ledger["children"]] == [
        child(n)["childId"] for n in (1, 2, 3)
    ]
    assert {c["source"] for c in ledger["children"]} == {"azd provision"}

    assert len(remove_children(ledger, [child(2)["childId"]])) == 1
    assert len(ledger["children"]) == 2


def test_a_child_without_its_parent_is_rejected() -> None:
    with pytest.raises(LedgerError):
        add_children({"children": []}, [{"childId": "x", "type": "vnetPeering"}], "s")


def test_cli_is_idempotent_and_check_needs_discovery(tmp_path: Path) -> None:
    ledger = tmp_path / "reuse-ledger.json"
    check = ["check", "--ledger", str(ledger), "--environment", "env6b"]
    assert main(check) == 1

    ledger.write_text(json.dumps({"environmentName": "env6b", "children": []}))
    assert main(check) == 0
    args = ["add-children", "--ledger", str(ledger), "--source", "azd provision"]
    args += ["--children", json.dumps([child(1)])]
    assert main(args) == 0
    first = ledger.read_text()
    assert main(args) == 0
    assert ledger.read_text() == first
