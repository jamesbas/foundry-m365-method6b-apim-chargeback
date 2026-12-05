"""Teardown plan rules (BUILD-SPEC 14), without Azure."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from scripts.lib import teardown
from scripts.lib.foundry_rest import created_by_env

ROOT = Path(__file__).resolve().parents[1]
SUB = "/subscriptions/s/resourceGroups/rg/providers"
APIM = f"{SUB}/Microsoft.ApiManagement/service/apim1"
HUB = f"{SUB}/Microsoft.Network/virtualNetworks/hub"
POLICY = f"{SUB}/Microsoft.PowerPlatform/enterprisePolicies/ep1"
OURS = {"azd-env-name": "e1", "demo": "foundry-m365-method6b"}


def child(child_id: str, kind: str, parent: str, **extra: str) -> dict[str, str]:
    return {"childId": child_id, "type": kind, "parentResourceId": parent, **extra}


def res(resource_id: str, **tags: str) -> dict:
    return {"id": resource_id, "location": "eastus", "tags": tags or OURS}


def ledger(*children: dict[str, str], apim_path: str = "A") -> dict:
    return {
        "environmentName": "e1",
        "apimPath": apim_path,
        "resources": [
            {
                "key": "apim",
                "label": "API Management",
                "name": "apim1",
                "owner": "reused",
                "resourceId": APIM,
            },
            {
                "key": "rg",
                "label": "Resource group",
                "name": "rg",
                "owner": "not owned",
            },
        ],
        "children": list(children),
    }


def test_api_versions_match_the_bicep_modules() -> None:
    declared = {
        m.group(1).lower(): m.group(2)
        for f in (ROOT / "infra" / "modules").glob("*.bicep")
        for m in re.finditer(
            r"^resource \w+ '([^'@]+)@([^']+)'",
            f.read_text(encoding="utf-8"),
            re.MULTILINE,
        )
    }
    for arm_type, version in teardown.API_VERSIONS.items():
        assert declared.get(arm_type) == version, arm_type


def test_children_order_ownership_and_reused_conflict() -> None:
    link = f"{SUB}/Microsoft.Network/privateDnsZones/z/virtualNetworkLinks/l1"
    plan = teardown.build_plan(
        ledger(
            child(f"{HUB}/virtualNetworkPeerings/p1", "vnetPeering", HUB),
            child(
                link, "privateDnsZoneLink", f"{SUB}/Microsoft.Network/privateDnsZones/z"
            ),
            child(f"{APIM}/namedValues/nv1", "apimNamedValue", APIM),
            child(f"{APIM}/apis/foundry-agent", "apimApi", APIM),
            child(
                f"{SUB}/Microsoft.CognitiveServices/accounts/a/projects/p/providers/Microsoft.Authorization/roleAssignments/r1",
                "roleAssignment",
                f"{SUB}/Microsoft.CognitiveServices/accounts/a/projects/p",
                role="Foundry Agent Consumer",
            ),
        ),
        [
            res(link),  # tagged, but it's a child: removed once, as a child
            res(APIM),  # tagged by mistake on a reused resource: never deleted
            res(f"{SUB}/Microsoft.Network/networkSecurityGroups/nsg1"),
            res(f"{SUB}/Microsoft.Network/virtualNetworks/pp1"),
            res(f"{SUB}/Microsoft.Insights/workbooks/w1"),
            # Same azd environment name, another azd project: not ours.
            res(
                f"{SUB}/Microsoft.Network/virtualNetworks/other",
                **{"azd-env-name": "e1"},
            ),
            res(f"{SUB}/Microsoft.Network/virtualNetworks/untagged", demo="x"),
        ],
        "e1",
    )
    assert [c["type"] for c in plan["children"]] == [
        "roleAssignment",
        "apimApi",
        "apimNamedValue",
        "privateDnsZoneLink",
        "vnetPeering",
    ]
    assert plan["children"][0]["name"] == "Foundry Agent Consumer on a/p"
    assert plan["children"][0]["apiVersion"] == "2022-04-01"
    assert [r["name"] for r in plan["created"]] == ["w1", "pp1", "nsg1"]
    assert [r["name"] for r in plan["conflicts"]] == ["apim1"]
    assert [r["name"] for r in plan["reused"]] == ["apim1", "rg"]


def test_path_b_keeps_the_gateway_network_while_apim_stays_private() -> None:
    pe = f"{SUB}/Microsoft.Network/privateEndpoints/pe1"
    gw = f"{SUB}/Microsoft.Network/virtualNetworks/vnet-x-6b-gw-t"
    zone = f"{SUB}/Microsoft.Network/privateDnsZones/privatelink.azure-api.net"
    change = child(
        f"{APIM}#publicNetworkAccess",
        "settingChange",
        APIM,
        setting="publicNetworkAccess",
        before="Enabled",
        after="Disabled",
    )
    entries = [
        child(f"{HUB}/virtualNetworkPeerings/to-vnet-x-6b-gw-t", "vnetPeering", HUB),
        child(pe, "apimPrivateEndpoint", APIM),
    ]
    resources = [
        res(pe),
        res(gw),
        res(f"{SUB}/Microsoft.Network/networkSecurityGroups/nsg-x-6b-gw-pe-t"),
        res(zone),
        res(f"{zone}/virtualNetworkLinks/link-vnet-x-6b-gw-t"),
        res(f"{SUB}/Microsoft.Network/virtualNetworks/vnet-x-pp1-t"),
    ]
    kept = teardown.build_plan(ledger(*entries, change, apim_path="B"), resources, "e1")
    assert kept["children"] == []
    assert [r["name"] for r in kept["created"]] == ["vnet-x-pp1-t"]
    assert len(kept["held"]) == 6
    restored = teardown.build_plan(
        ledger(*entries, change, apim_path="B"),
        resources,
        "e1",
        restore_public_access=True,
    )
    assert [c["type"] for c in restored["children"]] == [
        "vnetPeering",
        "apimPrivateEndpoint",
    ]
    assert restored["held"] == [] and len(restored["created"]) == 5
    # Script 10 never ran: the APIM is still public, so nothing needs holding.
    public = teardown.build_plan(ledger(*entries, apim_path="B"), resources, "e1")
    assert public["held"] == [] and public["publicAccess"] is None


def test_policy_link_holds_policy_and_delegated_network() -> None:
    linked = child(
        f"{POLICY}#link", "powerPlatformPolicyLink", POLICY, environmentId="env1"
    )
    plan = teardown.build_plan(
        ledger(linked),
        [
            res(POLICY),
            res(f"{SUB}/Microsoft.Network/virtualNetworks/pp1"),
            res(f"{SUB}/Microsoft.Insights/workbooks/w1"),
        ],
        "e1",
    )
    assert {h["name"] for h in plan["held"]} == {"ep1", "pp1"}
    assert [r["name"] for r in plan["created"]] == ["w1"]


def test_created_apim_is_purged_and_wrong_environment_refused() -> None:
    plan = teardown.build_plan(
        ledger(), [res(f"{SUB}/Microsoft.ApiManagement/service/new1")], "e1"
    )
    assert plan["created"][0]["purge"] is True
    with pytest.raises(ValueError):
        teardown.build_plan(ledger(), [], "other")


def test_agent_ownership_from_created_by_metadata() -> None:
    ours = {
        "versions": {"latest": {"metadata": {"createdBy": "foundry-m365-method6b:e1"}}}
    }
    assert created_by_env(ours, "e1")
    assert not created_by_env(ours, "e2")
    assert not created_by_env({"versions": {"latest": {}}}, "e1")


def test_local_files_with_user_ids(tmp_path: Path) -> None:
    (tmp_path / "probe-results.json").write_text(
        '{"users": [{"oid": "x"}]}', encoding="utf-8"
    )
    (tmp_path / "chargeback-costcenter-2026-12.csv").write_text(
        "Month,CostCenter,Cost\n", encoding="utf-8"
    )
    assert [Path(p).name for p in teardown.files_with_user_ids(tmp_path)] == [
        "probe-results.json"
    ]
