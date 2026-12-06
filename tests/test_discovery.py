"""Discovery decision table and reuse ledger tests (BUILD-SPEC 4, 7.2, 7.4 and 15).

Fixtures are synthetic facts documents shaped like 01-discover.ps1 output; no Azure calls.
"""

from __future__ import annotations

import copy
import json
from typing import Any

import pytest

from scripts.lib.discovery import (
    COMPANION_DEMO_TAG,
    ROLE_FOUNDRY_AGENT_CONSUMER,
    ROLE_LOG_ANALYTICS_READER,
    ROLE_MONITORING_METRICS_PUBLISHER,
    Discovery,
    Result,
    build_ledger,
    load_reference_tables,
    main,
)

SUB = "/subscriptions/00000000-0000-0000-0000-000000000000"
RG = f"{SUB}/resourceGroups/rg-demo"
NET = f"{RG}/providers/Microsoft.Network"
ACCOUNT = f"{RG}/providers/Microsoft.CognitiveServices/accounts/acct1"
PROJECT = f"{ACCOUNT}/projects/proj1"
FOUNDRY_VNET = f"{NET}/virtualNetworks/vnet-foundry"
JUMP_VNET = f"{NET}/virtualNetworks/vnet-jump"
WORKSPACE = f"{RG}/providers/Microsoft.OperationalInsights/workspaces/law1"
APPI = f"{RG}/providers/Microsoft.Insights/components/appi1"
PLS = f"{RG}/providers/Microsoft.Insights/privateLinkScopes/pls1"
APIM = f"{RG}/providers/Microsoft.ApiManagement/service/apim1"
PE = f"{NET}/privateEndpoints/acct1-pe"
VM = f"{RG}/providers/Microsoft.Compute/virtualMachines/vm-jump"
NIC = f"{NET}/networkInterfaces/nic-jump"
APIM_ZONE = f"{NET}/privateDnsZones/apim1.azure-api.net"
APIM_IP = "10.250.0.4"
APIM_MI = "apim-mi-object-id"
COMPANION_DESC = "foundry-m365-demo:companion"
GROUP = "group-object-id"
ZONES = (
    "privatelink.services.ai.azure.com",
    "privatelink.cognitiveservices.azure.com",
    "privatelink.openai.azure.com",
)
TAGS = {"demo": COMPANION_DEMO_TAG}


def res(rid: str, rtype: str, location: str = "eastus", **extra: Any) -> dict[str, Any]:
    name = "/".join(rid.split("/")[8::2]) if "/projects/" in rid else rid.split("/")[-1]
    return {
        "id": rid,
        "name": name,
        "type": rtype,
        "location": location,
        "tags": TAGS,
        **extra,
    }


def peering(name: str, remote: str) -> dict[str, Any]:
    return {
        "name": name,
        "properties": {
            "remoteVirtualNetwork": {"id": remote},
            "peeringState": "Connected",
        },
    }


def vnet(
    rid: str, location: str, prefix: str, peer: str, subnets: list[dict[str, Any]]
) -> dict[str, Any]:
    return res(
        rid,
        "microsoft.network/virtualnetworks",
        location,
        properties={
            "addressSpace": {"addressPrefixes": [prefix]},
            "subnets": subnets,
            "virtualNetworkPeerings": [peering(f"to-{peer.split('/')[-1]}", peer)],
        },
    )


def apim_resource(
    vnet_type: str = "Internal", sku: str = "Developer", integrated: bool = False
) -> dict[str, Any]:
    network = (
        {"subnetResourceId": f"{JUMP_VNET}/subnets/apim-subnet"}
        if vnet_type == "Internal" or integrated
        else None
    )
    return res(
        APIM,
        "microsoft.apimanagement/service",
        "eastus2",
        sku={"name": sku},
        identity={"type": "SystemAssigned", "principalId": APIM_MI},
        properties={
            "virtualNetworkType": vnet_type,
            "publicNetworkAccess": "Enabled",
            "gatewayUrl": "https://apim1.azure-api.net",
            "privateIPAddresses": [APIM_IP],
            "virtualNetworkConfiguration": network,
        },
    )


def assignment(
    scope: str, principal: str, role: str, description: str
) -> dict[str, Any]:
    return {
        "id": f"{scope}/providers/Microsoft.Authorization/roleAssignments/{principal}-{role[:8]}",
        "scope": scope,
        "principalId": principal,
        "roleDefinitionId": f"/subscriptions/x/providers/Microsoft.Authorization/roleDefinitions/{role}",
        "description": description,
    }


def table_facts(columns_override: dict[str, Any] | None = None) -> dict[str, Any]:
    tables = {t["name"]: t["columns"] for t in load_reference_tables()}
    tables.update(columns_override or {})
    return {WORKSPACE.lower(): tables}


@pytest.fixture
def facts() -> dict[str, Any]:
    """The companion's estate (Method 2 through its M12) as discovery sees it from a laptop."""
    account = res(
        ACCOUNT,
        "microsoft.cognitiveservices/accounts",
        kind="AIServices",
        properties={
            "publicNetworkAccess": "Disabled",
            "privateEndpointConnections": [
                {
                    "properties": {
                        "privateLinkServiceConnectionState": {"status": "Approved"}
                    }
                }
            ],
            "networkInjections": [
                {
                    "scenario": "agent",
                    "subnetArmId": f"{FOUNDRY_VNET}/subnets/snet-agents",
                }
            ],
        },
    )
    pe = res(
        PE,
        "microsoft.network/privateendpoints",
        properties={
            "subnet": {"id": f"{FOUNDRY_VNET}/subnets/pe-subnet"},
            "privateLinkServiceConnections": [
                {"properties": {"privateLinkServiceId": ACCOUNT}}
            ],
        },
    )
    vm = res(
        VM,
        "microsoft.compute/virtualmachines",
        "eastus2",
        properties={"networkProfile": {"networkInterfaces": [{"id": NIC}]}},
    )
    nic = res(
        NIC,
        "microsoft.network/networkinterfaces",
        "eastus2",
        properties={
            "ipConfigurations": [
                {
                    "properties": {
                        "subnet": {"id": f"{JUMP_VNET}/subnets/jumpbox-subnet"}
                    }
                }
            ]
        },
    )
    resources = [
        account,
        res(
            PROJECT, "microsoft.cognitiveservices/accounts/projects", kind="AIServices"
        ),
        vnet(
            FOUNDRY_VNET,
            "eastus",
            "192.168.0.0/16",
            JUMP_VNET,
            [{"id": f"{FOUNDRY_VNET}/subnets/pe-subnet"}],
        ),
        vnet(
            JUMP_VNET,
            "eastus2",
            "10.250.0.0/24",
            FOUNDRY_VNET,
            [{"id": f"{JUMP_VNET}/subnets/apim-subnet"}],
        ),
        pe,
        vm,
        nic,
        res(f"{NET}/bastionHosts/bas1", "microsoft.network/bastionhosts", "eastus2"),
        res(
            WORKSPACE,
            "microsoft.operationalinsights/workspaces",
            properties={"publicNetworkAccessForQuery": "Enabled"},
        ),
        res(
            APPI,
            "microsoft.insights/components",
            properties={"WorkspaceResourceId": WORKSPACE},
        ),
        res(PLS, "microsoft.insights/privatelinkscopes", "global"),
        apim_resource(),
    ]
    for zone in ZONES:
        zone_id = f"{NET}/privateDnsZones/{zone}"
        resources.append(res(zone_id, "microsoft.network/privatednszones", "global"))
        resources.append(
            res(
                f"{zone_id}/virtualNetworkLinks/link-foundry",
                "microsoft.network/privatednszones/virtualnetworklinks",
                "global",
            )
        )
    resources.append(res(APIM_ZONE, "microsoft.network/privatednszones", "global"))
    return {
        "schemaVersion": 1,
        "environmentName": "env6b",
        "subscriptionId": SUB.split("/")[-1],
        "resourceGroup": "rg-demo",
        "resourceGroupExists": True,
        "parameters": {
            "namePrefix": "fm6b",
            "ppRegion1": "eastus",
            "ppRegion2": "westus",
            "ppVnet1Prefix": "10.251.0.0/24",
            "ppVnet2Prefix": "10.252.0.0/24",
            "gatewayVnetPrefix": "10.253.0.0/24",
            "deployJumpbox": False,
        },
        "overrides": {},
        "companion": {
            "FOUNDRY_ACCOUNT_NAME": "acct1",
            "FOUNDRY_PROJECT_NAME": "proj1",
            "FOUNDRY_MODEL_DEPLOYMENT_NAMES": "model-a,model-b",
            "VNET_ID": FOUNDRY_VNET,
            "PE_SUBNET_ID": f"{FOUNDRY_VNET}/subnets/pe-subnet",
            "LOG_ANALYTICS_WORKSPACE_ID": WORKSPACE,
            "APPLICATIONINSIGHTS_ID": APPI,
            "PRIVATE_LINK_SCOPE_ID": PLS,
            "APIM_NAME": "apim1",
            "JUMPBOX_VM_NAME": "vm-jump",
            "JUMPBOX_VNET_ID": JUMP_VNET,
            "BASTION_NAME": "bas1",
            "TEST_USER_GROUP_ID": GROUP,
        },
        "resources": resources,
        "subscriptionVnets": [
            {
                "id": JUMP_VNET,
                "name": "vnet-jump",
                "addressPrefixes": ["10.250.0.0/24"],
                "peerings": [peering("p", FOUNDRY_VNET)],
            },
            {
                "id": FOUNDRY_VNET,
                "name": "vnet-foundry",
                "addressPrefixes": ["192.168.0.0/16"],
                "peerings": [peering("p", JUMP_VNET)],
            },
        ],
        "modelDeployments": {
            ACCOUNT.lower(): [
                {"name": "model-a", "provisioningState": "Succeeded", "capacity": 30},
                {"name": "model-b", "provisioningState": "Succeeded", "capacity": 30},
            ]
        },
        "projectConnections": {
            PROJECT.lower(): [{"name": "appinsights", "category": "AppInsights"}]
        },
        "privateEndpointDnsZones": {
            PE.lower(): [
                {"zoneId": f"{NET}/privateDnsZones/{z}", "recordSets": 1} for z in ZONES
            ]
        },
        "dnsZoneARecords": {APIM_ZONE.lower(): [{"name": "@", "ips": [APIM_IP]}]},
        "roleAssignments": {
            APPI.lower(): [
                assignment(
                    APPI,
                    APIM_MI,
                    ROLE_MONITORING_METRICS_PUBLISHER,
                    COMPANION_DESC,
                )
            ],
            WORKSPACE.lower(): [
                assignment(
                    WORKSPACE,
                    "op-1",
                    ROLE_LOG_ANALYTICS_READER,
                    COMPANION_DESC,
                )
            ],
        },
        "workspaceTables": table_facts(),
        "workspaceFunctions": {WORKSPACE.lower(): ["fn_Chargeback", "fn_FoundrySpans"]},
        "apimSnapshots": {
            APIM.lower(): {
                "apiIds": ["echo-api"],
                "loggers": ["appinsights"],
                "diagnostics": [],
            }
        },
        "groups": {GROUP: True},
        "entraApps": {"fm6b-6b-gateway": [], "fm6b-6b-connector": []},
        "agents": {
            "reachable": False,
            "message": "Run this from inside the VNet (jump box, VPN or ExpressRoute)",
        },
    }


def decisions(result: Result) -> dict[str, str]:
    return {d.key: d.decision for d in result.decisions}


def test_companion_estate_is_reused_with_path_a(facts: dict[str, Any]) -> None:
    result = Discovery(facts).run()

    got = decisions(result)
    assert not result.stopped, [
        (d.key, d.detail) for d in result.decisions if d.decision == "stop"
    ]
    reused = (
        "foundryAccount",
        "foundryProject",
        "modelDeployments",
        "foundryVnet",
        *(f"dnsZone:{z}" for z in ZONES),
        "jumpbox",
        "logAnalytics",
        "appInsights",
        "privateLinkScope",
        "apim",
        "gatewayVnet",
        "apimDnsZone",
        "table:ModelPricing_CL",
        "companionKql",
        "testUserGroup",
    )
    assert {k: got[k] for k in reused} == dict.fromkeys(reused, "reuse")
    created = (
        "ppNetwork",
        "enterprisePolicy",
        "vnetPeerings",
        "entraApp:gateway",
        "entraApp:connector",
        "workbook",
    )
    assert {k: got[k] for k in created} == dict.fromkeys(created, "create")
    assert got["foundryAgent"] == "skip"
    values = result.azd_values
    assert values["APIM_PATH"] == "A"
    assert values["GATEWAY_VNET_ID"] == JUMP_VNET
    assert values["APIM_PRIVATE_IP"] == APIM_IP
    assert values["APIM_DNS_ZONE_ID"] == APIM_ZONE
    assert values["APIM_GATEWAY_HOST"] == "apim1.azure-api.net"
    assert (
        values["FOUNDRY_PROJECT_ENDPOINT"]
        == "https://acct1.services.ai.azure.com/api/projects/proj1"
    )
    assert json.loads(values["REQUIRED_MODEL_DEPLOYMENTS"]) == [
        {"name": "model-a", "exists": True},
        {"name": "model-b", "exists": True},
    ]


def test_override_wins_and_a_missing_override_stops(facts: dict[str, Any]) -> None:
    other = copy.deepcopy(facts["resources"][0])
    other.update(id=ACCOUNT.replace("acct1", "acct2"), name="acct2", tags={})
    facts["resources"].append(other)
    facts["overrides"] = {"FOUNDRY_ACCOUNT_NAME": "acct2"}
    account = Discovery(facts).run().get("foundryAccount")
    assert account is not None
    assert (account.decision, account.source, account.name) == (
        "reuse",
        "override",
        "acct2",
    )

    facts["overrides"] = {"FOUNDRY_ACCOUNT_NAME": "nope"}
    account = Discovery(facts).run().get("foundryAccount")
    assert account is not None and account.decision == "stop"


def test_more_than_one_candidate_stops_and_names_them(facts: dict[str, Any]) -> None:
    facts["companion"] = {}
    second = copy.deepcopy(next(r for r in facts["resources"] if r["id"] == APIM))
    second.update(id=APIM.replace("apim1", "apim2"), name="apim2")
    facts["resources"].append(second)

    apim = Discovery(facts).run().get("apim")
    assert apim is not None and apim.decision == "stop"
    assert "apim1, apim2" in apim.detail and "APIM_NAME" in apim.detail


def test_unfit_foundry_stops_unless_create_is_allowed(facts: dict[str, Any]) -> None:
    facts["resources"][0]["properties"]["publicNetworkAccess"] = "Enabled"

    result = Discovery(facts).run()
    assert result.stopped and decisions(result)["foundryAccount"] == "stop"

    got = decisions(Discovery(facts, allow_create_on_unfit=True).run())
    assert (got["foundryAccount"], got["foundryProject"]) == ("create", "create")


@pytest.mark.parametrize(
    ("vnet_type", "sku", "integrated", "expected"),
    [
        ("Internal", "Developer", False, ("A", "reuse")),
        # v2 with outbound VNet integration: add an inbound private endpoint.
        ("External", "StandardV2", True, ("B", "reuse")),
        ("None", "StandardV2", False, ("", "stop")),
        # Classic tiers: no private endpoint with VNet injection, no Foundry access without it.
        ("External", "Premium", False, ("", "stop")),
        ("None", "Developer", False, ("", "stop")),
        ("None", "BasicV2", False, ("", "stop")),
    ],
)
def test_apim_path(
    facts: dict[str, Any],
    vnet_type: str,
    sku: str,
    integrated: bool,
    expected: tuple[str, str],
) -> None:
    facts["resources"] = [r for r in facts["resources"] if r["id"] != APIM] + [
        apim_resource(vnet_type, sku, integrated)
    ]

    result = Discovery(facts).run()
    assert (result.apim_path, decisions(result)["apim"]) == expected


def test_no_apim_means_path_c_and_needs_a_publisher_email(
    facts: dict[str, Any],
) -> None:
    facts["resources"] = [r for r in facts["resources"] if r["id"] != APIM]
    facts["companion"].pop("APIM_NAME")

    assert decisions(Discovery(facts).run())["apim"] == "stop"

    facts["overrides"] = {"APIM_PUBLISHER_EMAIL": "ops@example.com"}
    result = Discovery(facts).run()
    got = decisions(result)
    assert (result.apim_path, got["apim"], got["apimPrivateZone"]) == (
        "C",
        "create",
        "create",
    )
    assert "GATEWAY_VNET_ID" not in result.azd_values


def test_path_c_rerun_keeps_this_environments_apim(facts: dict[str, Any]) -> None:
    own = apim_resource("External", "StandardV2", integrated=True)
    own["tags"] = {"azd-env-name": "env6b"}
    zone = res(
        f"{NET}/privateDnsZones/privatelink.azure-api.net",
        "microsoft.network/privatednszones",
        "global",
    )
    zone["tags"] = {"azd-env-name": "env6b"}
    facts["resources"] = [r for r in facts["resources"] if r["id"] != APIM] + [
        own,
        zone,
    ]
    facts["companion"].pop("APIM_NAME")

    result = Discovery(facts).run()
    apim = result.get("apim")
    assert apim is not None and (apim.decision, apim.source) == (
        "create",
        "thisEnvironment",
    )
    assert (result.apim_path, decisions(result)["apimPrivateZone"]) == ("C", "create")


def test_delegated_prefix_overlapping_the_jumpbox_vnet_stops(
    facts: dict[str, Any],
) -> None:
    facts["parameters"]["ppVnet1Prefix"] = "10.250.0.128/25"

    network = Discovery(facts).run().get("ppNetwork")
    assert network is not None and network.decision == "stop"
    assert "ppVnet1Prefix" in network.detail and "vnet-jump" in network.detail


def test_reference_tables_mismatch_stops_and_missing_is_created(
    facts: dict[str, Any],
) -> None:
    facts["workspaceTables"] = table_facts(
        {
            "UserDirectory_CL": [{"name": "UserId", "type": "string"}],
            "AgentsUsageReport_CL": None,
        }
    )

    got = decisions(Discovery(facts).run())
    assert got["table:ModelPricing_CL"] == "reuse"
    assert got["table:UserDirectory_CL"] == "stop"
    assert got["table:AgentsUsageReport_CL"] == "create"


def test_agents_from_the_vnet(facts: dict[str, Any]) -> None:
    facts["agents"] = {
        "reachable": True,
        "items": [
            {"name": "prompt1", "kind": "prompt", "model": "model-b"},
            {"name": "hosted1", "kind": "hosted"},
        ],
    }
    result = Discovery(facts).run()
    assert result.azd_values["TARGET_AGENT_NAME"] == "prompt1"
    assert json.loads(result.azd_values["REQUIRED_MODEL_DEPLOYMENTS"]) == [
        {"name": "model-b", "exists": True}
    ]

    facts["agents"]["items"].append({"name": "prompt2", "kind": "prompt"})
    assert decisions(Discovery(facts).run())["foundryAgent"] == "stop"


def test_rerun_gives_an_identical_ledger_and_keeps_snapshots_and_children(
    facts: dict[str, Any],
) -> None:
    first = Discovery(facts).run()
    ledger = build_ledger(first, None, "env6b")
    ledger["children"] = [
        {
            "parentResourceId": APIM,
            "childId": f"{APIM}/apis/foundry-agent",
            "type": "api",
        }
    ]

    # Second run: azd now holds what discovery wrote, and a later milestone added an API to APIM.
    facts["overrides"] = dict(first.azd_values)
    facts["apimSnapshots"][APIM.lower()]["apiIds"].append("foundry-agent")
    second = Discovery(facts, ledger).run()

    assert [d.source for d in second.decisions] == [d.source for d in first.decisions]
    assert build_ledger(second, ledger, "env6b") == ledger


def test_an_operator_change_to_a_written_value_is_an_override(
    facts: dict[str, Any],
) -> None:
    first = Discovery(facts).run()
    ledger = build_ledger(first, None, "env6b")
    facts["overrides"] = {**first.azd_values, "APIM_NAME": "apim-other"}

    apim = Discovery(facts, ledger).run().get("apim")
    assert apim is not None and (apim.decision, apim.source) == ("stop", "override")


def test_cli_writes_nothing_when_discovery_stops(
    facts: dict[str, Any], tmp_path: Any
) -> None:
    facts["resourceGroupExists"] = False
    (tmp_path / "facts.json").write_text(json.dumps(facts), encoding="utf-8")
    ledger = tmp_path / "ledger.json"
    result = tmp_path / "result.json"

    assert (
        main(
            [
                "--facts",
                str(tmp_path / "facts.json"),
                "--ledger",
                str(ledger),
                "--result",
                str(result),
            ]
        )
        == 2
    )
    assert not ledger.exists()
    assert json.loads(result.read_text(encoding="utf-8"))["azdValues"] == {}


def test_path_a_without_an_apim_zone_record_stops(facts: dict[str, Any]) -> None:
    facts["dnsZoneARecords"] = {APIM_ZONE.lower(): [{"name": "@", "ips": ["10.9.9.9"]}]}

    zone = Discovery(facts).run().get("apimDnsZone")
    assert zone is not None and zone.decision == "stop"
    assert APIM_IP in zone.detail


def test_rerun_after_m2_keeps_this_environments_network_as_created(
    facts: dict[str, Any],
) -> None:
    """After azd provision: the delegated VNets peer with the gateway VNet and carry our tag."""
    own_tags = {"azd-env-name": "env6b", "demo": "foundry-m365-method6b"}
    delegation = {
        "properties": {"serviceName": "Microsoft.PowerPlatform/enterprisePolicies"}
    }
    pp_vnets = []
    for i, (region, prefix) in enumerate(
        (("eastus", "10.251.0.0/24"), ("westus", "10.252.0.0/24")), 1
    ):
        vnet_id = f"{NET}/virtualNetworks/vnet-pp{i}"
        subnet = {
            "id": f"{vnet_id}/subnets/snet-powerplatform",
            "name": "snet-powerplatform",
            "properties": {"delegations": [delegation]},
        }
        pp = vnet(vnet_id, region, prefix, JUMP_VNET, [subnet])
        pp["tags"] = own_tags
        pp_vnets.append(pp)
        facts["subscriptionVnets"].append(
            {
                "id": vnet_id,
                "name": f"vnet-pp{i}",
                "addressPrefixes": [prefix],
                "peerings": [peering("p", JUMP_VNET)],
            }
        )
    policy = res(
        f"{RG}/providers/Microsoft.PowerPlatform/enterprisePolicies/ep1",
        "microsoft.powerplatform/enterprisepolicies",
        "unitedstates",
        kind="NetworkInjection",
    )
    policy["tags"] = own_tags
    facts["resources"] += [*pp_vnets, policy]

    result = Discovery(facts).run()
    assert not result.stopped, [
        (d.key, d.detail) for d in result.decisions if d.decision == "stop"
    ]
    for key in ("ppNetwork", "enterprisePolicy"):
        row = result.get(key)
        assert row is not None
        assert (row.decision, row.source, row.owner) == (
            "create",
            "thisEnvironment",
            "this repo",
        )
    assert result.azd_values["REUSE_PP_NETWORK"] == "false"
    assert result.azd_values["REUSE_ENTERPRISE_POLICY"] == "false"
    assert result.azd_values["ENTERPRISE_POLICY_LINKED"] == "false"

    # Once scripts/15 -Link recorded the link, provision must leave the policy alone.
    link = {
        "childId": "powerplatform:/environments/e1/subnetInjection",
        "parentResourceId": policy["id"],
        "type": "powerPlatformPolicyLink",
    }
    linked = Discovery(facts, {"children": [link]}).run()
    assert linked.azd_values["ENTERPRISE_POLICY_LINKED"] == "true"
    assert linked.azd_values["ENTERPRISE_POLICY_ID"] == policy["id"]


def test_rbac_skips_grants_that_already_exist(facts: dict[str, Any]) -> None:
    facts["overrides"] = {"OPERATOR_PRINCIPAL_IDS": '["op-1", "op-2"]'}

    result = Discovery(facts).run()
    got = {
        d.key: (d.decision, d.source)
        for d in result.decisions
        if d.key.startswith("rbac:")
    }
    assert got == {
        "rbac:apimAgentConsumer": ("create", "new"),
        # The companion already gave APIM's identity this role: never redeclare it.
        "rbac:apimMetricsPublisher": ("reuse", "resourceGraph"),
        "rbac:operatorReaders": ("create", "new"),
    }
    values = result.azd_values
    assert values["RBAC_APIM_AGENT_CONSUMER"] == "create"
    assert values["RBAC_APIM_METRICS_PUBLISHER"] == "exists"
    assert json.loads(values["RBAC_OPERATOR_READER_IDS"]) == ["op-2"]
    assert values["APIM_PRINCIPAL_ID"] == APIM_MI


def test_rbac_keeps_managing_this_environments_grants(facts: dict[str, Any]) -> None:
    ours = assignment(
        PROJECT,
        APIM_MI,
        ROLE_FOUNDRY_AGENT_CONSUMER,
        "foundry-m365-method6b:env6b",
    )
    inherited = assignment(RG, APIM_MI, ROLE_FOUNDRY_AGENT_CONSUMER, "")
    facts["roleAssignments"][PROJECT.lower()] = [ours]

    row = Discovery(facts).run().get("rbac:apimAgentConsumer")
    assert row is not None and (row.decision, row.source) == (
        "create",
        "thisEnvironment",
    )

    # A grant inherited from the resource group already covers the project.
    facts["roleAssignments"][PROJECT.lower()] = [inherited]
    row = Discovery(facts).run().get("rbac:apimAgentConsumer")
    assert row is not None and row.decision == "reuse" and "inherited" in row.detail


def test_rbac_user_passthrough_grants_the_group_not_apim(facts: dict[str, Any]) -> None:
    facts["parameters"]["gatewayAuthMode"] = "userPassthrough"

    values = Discovery(facts).run().azd_values
    assert values["RBAC_GROUP_AGENT_CONSUMER"] == "create"
    assert "RBAC_APIM_AGENT_CONSUMER" not in values


def test_apim_logging_reuses_the_companion_pieces_and_adds_only_llm_logs(
    facts: dict[str, Any],
) -> None:
    facts["apimSnapshots"][APIM.lower()].update(
        loggerDetails=[
            {
                "name": "appinsights",
                "loggerType": "applicationInsights",
                "resourceId": APPI,
            },
            {"name": "azuremonitor", "loggerType": "azureMonitor", "resourceId": ""},
        ],
        diagnostics=["applicationinsights", "azuremonitor"],
        diagnosticSettings=[
            {
                "name": "companion",
                "workspaceId": WORKSPACE,
                "categories": ["GatewayLogs"],
            },
            # Our own setting from an earlier provision doesn't count as covered.
            {
                "name": "foundry-m365-method6b-env6b",
                "workspaceId": WORKSPACE,
                "categories": ["GatewayLlmLogs"],
            },
        ],
    )

    values = Discovery(facts).run().azd_values
    assert values["APIM_APPINSIGHTS_LOGGER_NAME"] == "appinsights"
    assert values["APIM_CREATE_AZUREMONITOR_LOGGER"] == "false"
    assert values["APIM_CREATE_AZUREMONITOR_DIAGNOSTIC"] == "false"
    assert json.loads(values["APIM_DIAGNOSTIC_CATEGORIES"]) == ["GatewayLlmLogs"]


def test_apim_logging_creates_what_a_bare_apim_lacks(facts: dict[str, Any]) -> None:
    # A logger for another Application Insights and a setting to another workspace don't count.
    facts["apimSnapshots"][APIM.lower()].update(
        loggerDetails=[
            {
                "name": "other",
                "loggerType": "applicationInsights",
                "resourceId": "/x/appi2",
            }
        ],
        diagnosticSettings=[
            {"name": "s", "workspaceId": "/x/law2", "categories": ["GatewayLogs"]}
        ],
    )

    values = Discovery(facts).run().azd_values
    assert values["APIM_APPINSIGHTS_LOGGER_NAME"] == ""
    assert values["APIM_CREATE_AZUREMONITOR_LOGGER"] == "true"
    assert json.loads(values["APIM_DIAGNOSTIC_CATEGORIES"]) == [
        "GatewayLogs",
        "GatewayLlmLogs",
    ]


def test_apim_logging_counts_the_all_logs_category_group(facts: dict[str, Any]) -> None:
    facts["apimSnapshots"][APIM.lower()]["diagnosticSettings"] = [
        {
            "name": "portal",
            "workspaceId": WORKSPACE,
            "categories": [],
            "categoryGroups": ["allLogs"],
        }
    ]

    values = Discovery(facts).run().azd_values
    assert json.loads(values["APIM_DIAGNOSTIC_CATEGORIES"]) == []
