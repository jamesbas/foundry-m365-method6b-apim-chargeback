"""Discovery decisions, fitness checks and the reuse ledger (BUILD-SPEC section 4).

scripts/01-discover.ps1 gathers read-only facts (azd values, the companion's azd values, Resource
Graph, ARM, Entra and, from inside the VNet, the Foundry agent list) into one JSON document and
runs this module. It applies the discovery order (4.1) and one function per row of the reuse
matrix (4.2) with its fitness check, picks APIM_PATH (7.4), checks the delegated VNet address
ranges (7.2), prints the reuse table and writes the reuse ledger (4.3).

This module makes no Azure calls, so tests/test_discovery.py runs it on fixtures.

Usage: python -m scripts.lib.discovery --facts F --ledger L --result R [--allow-create-on-unfit]
Exit codes: 0 decided (ledger written), 2 stopped (nothing written), 1 bad input.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import sys
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

Json = dict[str, Any]

LEDGER_SCHEMA_VERSION = 1
NOT_IN_VNET = "Run this from inside the VNet (jump box, VPN or ExpressRoute)"
# Tag the companion repo puts on everything it creates (BUILD-SPEC 4.1 step 3).
COMPANION_DEMO_TAG = "foundry-m365-publish-chargeback"
FOUNDRY_DNS_ZONES = (
    "privatelink.services.ai.azure.com",
    "privatelink.cognitiveservices.azure.com",
    "privatelink.openai.azure.com",
)
# Confirmed on Learn: "Set up virtual network support for Power Platform" (manual setup and the
# enterprise policy ARM template).
PP_DELEGATION = "Microsoft.PowerPlatform/enterprisePolicies"
PP_POLICY_KIND = "NetworkInjection"
# Tiers that support an inbound private endpoint (BUILD-SPEC 3, Learn "Connect privately to API
# Management by using an inbound private endpoint"). The SKU names come from the
# Microsoft.ApiManagement/service@2024-05-01 schema.
# The ARM SKU name for Premium v2 is 'PremiumV2' (Bicep's type catalog, Microsoft.ApiManagement/
# service@2025-09-01-preview; absent from 2024-05-01).
APIM_PE_SKUS = frozenset(
    {"developer", "basic", "standard", "standardv2", "premium", "premiumv2"}
)
APIM_V2_SKUS = frozenset({"basicv2", "standardv2", "premiumv2"})
APIM_PRIVATE_DNS_ZONE = "privatelink.azure-api.net"
# Role definition IDs (BUILD-SPEC 7.9): Foundry Agent Consumer from BUILD-SPEC section 3; the others
# from `az role definition list --name '<role>'`.
ROLE_FOUNDRY_AGENT_CONSUMER = "eed3b665-ab3a-47b6-8f48-c9382fb1dad6"
ROLE_MONITORING_METRICS_PUBLISHER = "3913510d-42f4-4e42-8a64-420c390055eb"
ROLE_LOG_ANALYTICS_READER = "73c42c96-874c-492b-b04d-ab87d138a893"
# Diagnostic setting categories for gateway and LLM logs (Learn: supported logs for
# Microsoft.ApiManagement/service).
APIM_LOG_CATEGORIES = ("GatewayLogs", "GatewayLlmLogs")
REFERENCE_TABLES_FILE = Path(__file__).with_name("reference_tables.json")

T_ACCOUNT = "microsoft.cognitiveservices/accounts"
T_PROJECT = "microsoft.cognitiveservices/accounts/projects"
T_VNET = "microsoft.network/virtualnetworks"
T_PE = "microsoft.network/privateendpoints"
T_DNS_ZONE = "microsoft.network/privatednszones"
T_DNS_LINK = "microsoft.network/privatednszones/virtualnetworklinks"
T_VM = "microsoft.compute/virtualmachines"
T_NIC = "microsoft.network/networkinterfaces"
T_BASTION = "microsoft.network/bastionhosts"
T_WORKSPACE = "microsoft.operationalinsights/workspaces"
T_APPI = "microsoft.insights/components"
T_PLS = "microsoft.insights/privatelinkscopes"
T_APIM = "microsoft.apimanagement/service"
T_PP_POLICY = "microsoft.powerplatform/enterprisepolicies"


class FactsError(ValueError):
    """The facts document is missing something discovery needs."""


def get(obj: Any, path: str, default: Any = None) -> Any:
    """Read a dotted path; keys match case-insensitively because ARM casing varies."""
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, Mapping):
            return default
        key = next((k for k in cur if k.lower() == part.lower()), None)
        if key is None:
            return default
        cur = cur[key]
    return default if cur is None else cur


def same(a: str | None, b: str | None) -> bool:
    return bool(a) and bool(b) and str(a).lower() == str(b).lower()


def id_parent(resource_id: str, levels: int = 2) -> str:
    return "/".join(resource_id.split("/")[:-levels])


def short_name(resource: Json) -> str:
    return str(resource.get("name", "")).split("/")[-1]


def matches(resource: Json, ref: str) -> bool:
    return same(resource.get("id"), ref) or same(
        short_name(resource), ref.split("/")[-1]
    )


def load_reference_tables() -> list[Json]:
    return list(json.loads(REFERENCE_TABLES_FILE.read_text(encoding="utf-8"))["tables"])


def prefix_overlaps(
    proposed: Mapping[str, str], existing: Iterable[tuple[str, str]]
) -> list[str]:
    """Overlaps between proposed CIDRs and existing (label, CIDR) pairs, and among the proposed."""
    problems: list[str] = []
    nets: dict[str, ipaddress.IPv4Network | ipaddress.IPv6Network] = {}
    for label, cidr in proposed.items():
        try:
            nets[label] = ipaddress.ip_network(cidr, strict=True)
        except ValueError as exc:
            problems.append(f"{label} = {cidr} isn't a valid network prefix ({exc})")
    labels = list(nets)
    for i, a in enumerate(labels):
        for b in labels[i + 1 :]:
            if nets[a].overlaps(nets[b]):
                problems.append(f"{a} ({nets[a]}) overlaps {b} ({nets[b]})")
    for other_label, cidr in existing:
        try:
            other = ipaddress.ip_network(cidr, strict=False)
        except ValueError:
            continue
        for label, net in nets.items():
            if net.version == other.version and net.overlaps(other):
                problems.append(f"{label} ({net}) overlaps {other_label} ({other})")
    return problems


@dataclass
class Decision:
    key: str
    label: str
    decision: str  # reuse | create | stop | skip | manual | none
    source: str = "n/a"  # override | companion | resourceGraph | dataPlane | previousRun | new | n/a
    resource_id: str = ""
    name: str = ""
    detail: str = ""
    owner: str = ""
    azd: dict[str, str] = field(default_factory=dict)
    before: Json | None = None

    def ledger_entry(self) -> Json:
        entry: Json = {
            "key": self.key,
            "label": self.label,
            "decision": "reused" if self.decision == "reuse" else self.decision,
            "source": self.source,
            "resourceId": self.resource_id,
            "name": self.name,
            "owner": self.owner,
            "detail": self.detail,
        }
        if self.before is not None:
            entry["before"] = self.before
        return entry


@dataclass
class Result:
    decisions: list[Decision]
    apim_path: str = ""

    @property
    def stopped(self) -> bool:
        return any(d.decision == "stop" for d in self.decisions)

    @property
    def azd_values(self) -> dict[str, str]:
        values: dict[str, str] = {}
        for d in self.decisions:
            values.update(d.azd)
        if self.apim_path:
            values["APIM_PATH"] = self.apim_path
        return dict(sorted(values.items()))

    def get(self, key: str) -> Decision | None:
        return next((d for d in self.decisions if d.key == key), None)


class Discovery:
    """Runs every row of the reuse matrix over one facts document."""

    def __init__(
        self,
        facts: Json,
        previous_ledger: Json | None = None,
        allow_create_on_unfit: bool = False,
    ) -> None:
        self.facts = facts
        self.previous_children: list[Json] = list(
            (previous_ledger or {}).get("children") or []
        )
        self.resources: list[Json] = list(facts.get("resources") or [])
        self.companion: dict[str, str] = dict(facts.get("companion") or {})
        self.params: Json = dict(facts.get("parameters") or {})
        self.allow_unfit = allow_create_on_unfit
        # A value discovery wrote on an earlier run isn't an operator override; anything else is.
        written = dict((previous_ledger or {}).get("azdValues") or {})
        own = {
            k: str(v)
            for k, v in (facts.get("overrides") or {}).items()
            if v not in (None, "")
        }
        self.overrides = {k: v for k, v in own.items() if written.get(k) != v}
        self.previous = {k: v for k, v in own.items() if written.get(k) == v}
        self.own_values = own
        self.decisions: list[Decision] = []
        self.apim_path = ""
        # Resolved resources that later rows depend on.
        self.account: Json | None = None
        self.account_create = False
        self.project: Json | None = None
        self.agent_model = ""
        self.foundry_vnet_res: Json | None = None
        self.jumpbox_vnet: Json | None = None
        self.workspace: Json | None = None
        self.workspace_create = False
        self.appinsights_res: Json | None = None
        self.environment_name = str(facts.get("environmentName", ""))
        self.assignment_description = f"foundry-m365-method6b:{self.environment_name}"
        self.apim_res: Json | None = None
        self.gateway_vnet_id = ""
        self.pp_subnets: list[tuple[Json, Json]] = []
        self.pp_create = False

    # ---------------------------------------------------------------- helpers
    def owned(self, resource: Json) -> bool:
        """Created by this azd environment (tagged azd-env-name = this environment)."""
        return same(get(resource, "tags.azd-env-name"), self.environment_name)

    def managed(
        self, key: str, label: str, resources: list[Json], azd: dict[str, str]
    ) -> None:
        """A resource this environment created on an earlier provision: Bicep keeps managing it."""
        self.add(
            Decision(
                key,
                label,
                "create",
                "thisEnvironment",
                str(resources[0]["id"]),
                ", ".join(short_name(r) for r in resources),
                "Created by this environment; azd provision keeps managing it.",
                "this repo",
                azd,
            )
        )

    def of_type(
        self, rtype: str, where: Callable[[Json], bool] | None = None
    ) -> list[Json]:
        return [
            r
            for r in self.resources
            if str(r.get("type", "")).lower() == rtype and (where is None or where(r))
        ]

    def by_id(self, resource_id: str) -> Json | None:
        return next((r for r in self.resources if same(r.get("id"), resource_id)), None)

    def add(self, decision: Decision) -> Decision:
        self.decisions.append(decision)
        return decision

    def stop(self, key: str, label: str, detail: str, source: str = "n/a") -> None:
        self.add(Decision(key, label, "stop", source, detail=detail))

    def resolve(
        self,
        rtype: str,
        override_key: str | None,
        companion_key: str | None,
        where: Callable[[Json], bool] | None = None,
    ) -> tuple[list[Json], str, str]:
        """Candidates, source and error, in the discovery order of BUILD-SPEC 4.1."""
        candidates = self.of_type(rtype, where)
        if override_key and self.overrides.get(override_key):
            ref = self.overrides[override_key]
            hits = [r for r in candidates if matches(r, ref)]
            if not hits:
                return (
                    [],
                    "override",
                    f"{override_key} is set to '{ref}', but no such {rtype} is in scope",
                )
            return hits, "override", ""
        if companion_key and self.companion.get(companion_key):
            hits = [r for r in candidates if matches(r, self.companion[companion_key])]
            if hits:
                return hits, "companion", ""
        tagged = [r for r in candidates if get(r, "tags.demo") == COMPANION_DEMO_TAG]
        if tagged:
            return tagged, "resourceGraph", ""
        return candidates, "resourceGraph" if candidates else "new", ""

    def single(
        self,
        key: str,
        label: str,
        found: tuple[list[Json], str, str],
        override_key: str,
    ) -> tuple[Json | None, str, bool]:
        """(resource, source, ok). Records a stop for errors or more than one candidate."""
        candidates, source, error = found
        if error:
            self.stop(key, label, error, source)
            return None, source, False
        if len(candidates) > 1:
            names = ", ".join(sorted(short_name(c) for c in candidates))
            self.stop(
                key,
                label,
                f"{len(candidates)} candidates ({names}). Set {override_key} in this repo's azd "
                "environment to choose one.",
                source,
            )
            return None, source, False
        return (candidates[0] if candidates else None), source, True

    def unfit(
        self,
        key: str,
        label: str,
        res: Json,
        source: str,
        problems: list[str],
        create_azd: dict[str, str],
    ) -> bool:
        """Record an unfit resource: create with -AllowCreateOnUnfit, otherwise stop. True if created."""
        reason = f"{short_name(res)} fails the fitness check: {'; '.join(problems)}."
        if self.allow_unfit:
            self.add(
                Decision(
                    key,
                    label,
                    "create",
                    "new",
                    detail=f"{reason} Creating a new one (-AllowCreateOnUnfit).",
                    owner="this repo",
                    azd=create_azd,
                )
            )
            return True
        self.stop(
            key,
            label,
            f"{reason} Fix it, set an override, or rerun with -AllowCreateOnUnfit.",
            source,
        )
        return False

    def reuse(
        self,
        key: str,
        label: str,
        res: Json,
        source: str,
        azd: dict[str, str],
        detail: str = "",
        before: Json | None = None,
    ) -> None:
        self.add(
            Decision(
                key,
                label,
                "reuse",
                source,
                str(res.get("id", "")),
                short_name(res),
                detail,
                "reused",
                azd,
                before,
            )
        )

    def peering_names(self, vnet: Json) -> list[str]:
        return sorted(
            str(p.get("name", ""))
            for p in get(vnet, "properties.virtualNetworkPeerings", [])
        )

    def peered_ids(self, vnet: Json) -> list[str]:
        return [
            str(get(p, "properties.remoteVirtualNetwork.id", ""))
            for p in get(vnet, "properties.virtualNetworkPeerings", [])
            if same(get(p, "properties.peeringState"), "Connected")
        ]

    # ---------------------------------------------------------------- rows
    def resource_group(self) -> None:
        rg = str(self.facts.get("resourceGroup", ""))
        if not self.facts.get("resourceGroupExists"):
            self.stop(
                "resourceGroup",
                "Resource group",
                f"Resource group '{rg}' doesn't exist. This repo never creates one (BUILD-SPEC 6.1).",
            )
            return
        rg_id = (
            f"/subscriptions/{self.facts.get('subscriptionId', '')}/resourceGroups/{rg}"
        )
        self.add(
            Decision(
                "resourceGroup",
                "Resource group",
                "reuse",
                "override",
                rg_id,
                rg,
                owner="not owned",
            )
        )

    def foundry_account(self) -> None:
        key, label = "foundryAccount", "Foundry account"
        found = self.resolve(
            T_ACCOUNT,
            "FOUNDRY_ACCOUNT_NAME",
            "FOUNDRY_ACCOUNT_NAME",
            lambda r: same(r.get("kind"), "AIServices"),
        )
        res, source, ok = self.single(key, label, found, "FOUNDRY_ACCOUNT_NAME")
        if not ok:
            return
        create_azd = {"REUSE_FOUNDRY_ACCOUNT": "false"}
        if res is None:
            self.account_create = True
            self.add(
                Decision(
                    key,
                    label,
                    "create",
                    "new",
                    detail="No Foundry account found: the vendored template 19 creates one (slow path).",
                    owner="this repo",
                    azd=create_azd,
                )
            )
            return
        problems = []
        if not same(get(res, "properties.publicNetworkAccess"), "Disabled"):
            problems.append(
                f"publicNetworkAccess is {get(res, 'properties.publicNetworkAccess', 'unset')}, not Disabled"
            )
        approved = [
            c
            for c in get(res, "properties.privateEndpointConnections", [])
            if same(
                get(c, "properties.privateLinkServiceConnectionState.status"),
                "Approved",
            )
        ]
        if not approved:
            problems.append("no approved private endpoint")
        agent_subnets = [
            n
            for n in get(res, "properties.networkInjections", [])
            if same(n.get("scenario"), "agent") and n.get("subnetArmId")
        ]
        if not agent_subnets:
            problems.append("no network-injected agent subnet")
        if problems:
            self.account_create = self.unfit(
                key, label, res, source, problems, create_azd
            )
            return
        self.account = res
        self.reuse(
            key,
            label,
            res,
            source,
            {
                "REUSE_FOUNDRY_ACCOUNT": "true",
                "FOUNDRY_ACCOUNT_NAME": short_name(res),
                "FOUNDRY_ACCOUNT_ID": str(res["id"]),
            },
        )

    def foundry_project(self) -> None:
        key, label = "foundryProject", "Foundry project"
        if self.account is None:
            if self.account_create:
                self.add(
                    Decision(
                        key,
                        label,
                        "create",
                        "new",
                        detail="Created with the Foundry account.",
                        owner="this repo",
                        azd={"REUSE_FOUNDRY_PROJECT": "false"},
                    )
                )
            return
        account_id = str(self.account["id"])
        found = self.resolve(
            T_PROJECT,
            "FOUNDRY_PROJECT_NAME",
            "FOUNDRY_PROJECT_NAME",
            lambda r: same(id_parent(str(r.get("id", ""))), account_id),
        )
        res, source, ok = self.single(key, label, found, "FOUNDRY_PROJECT_NAME")
        if not ok:
            return
        if res is None:
            self.stop(
                key,
                label,
                f"The Foundry account {short_name(self.account)} has no project. Create it with the companion repo, or set FOUNDRY_PROJECT_NAME.",
            )
            return
        connections = (self.facts.get("projectConnections") or {}).get(
            str(res["id"]).lower(), []
        )
        if not any(same(c.get("category"), "AppInsights") for c in connections):
            self.unfit(
                key,
                label,
                res,
                source,
                ["no Application Insights connection"],
                {"REUSE_FOUNDRY_PROJECT": "false"},
            )
            return
        self.project = res
        endpoint = self.overrides.get("FOUNDRY_PROJECT_ENDPOINT") or (
            f"https://{short_name(self.account)}.services.ai.azure.com/api/projects/{short_name(res)}"
        )
        self.reuse(
            key,
            label,
            res,
            source,
            {
                "REUSE_FOUNDRY_PROJECT": "true",
                "FOUNDRY_PROJECT_NAME": short_name(res),
                "FOUNDRY_PROJECT_ID": str(res["id"]),
                "FOUNDRY_PROJECT_ENDPOINT": endpoint,
            },
        )

    def foundry_agent(self) -> None:
        key, label = "foundryAgent", "Foundry agent"
        if self.project is None:
            if self.account_create:
                self.add(
                    Decision(
                        key,
                        label,
                        "create",
                        "new",
                        detail="scripts/20-ensure-agent.py creates a prompt agent (M5).",
                        owner="this repo",
                        azd={"REUSE_FOUNDRY_AGENT": "false"},
                    )
                )
            return
        agents = self.facts.get("agents") or {}
        override = self.overrides.get("TARGET_AGENT_NAME")
        if not agents.get("reachable"):
            message = str(agents.get("message") or NOT_IN_VNET)
            previous = self.previous.get("TARGET_AGENT_NAME")
            if override or previous:
                azd = {
                    "REUSE_FOUNDRY_AGENT": "true",
                    "TARGET_AGENT_NAME": str(override or previous),
                }
                if self.previous.get("TARGET_AGENT_MODEL"):
                    azd["TARGET_AGENT_MODEL"] = self.previous["TARGET_AGENT_MODEL"]
                    self.agent_model = azd["TARGET_AGENT_MODEL"]
                source = "override" if override else "previousRun"
                self.add(
                    Decision(
                        key,
                        label,
                        "reuse",
                        source,
                        name=azd["TARGET_AGENT_NAME"],
                        detail=f"Not verified here: {message}.",
                        owner="reused",
                        azd=azd,
                    )
                )
            else:
                self.add(
                    Decision(
                        key,
                        label,
                        "skip",
                        detail=f"{message}. Rerun from the jump box to include agents; M5 (scripts/20-ensure-agent.py) resolves it otherwise.",
                    )
                )
            return
        items: list[Json] = list(agents.get("items") or [])
        if override:
            hit = next((a for a in items if same(a.get("name"), override)), None)
            if hit is None:
                self.stop(
                    key,
                    label,
                    f"TARGET_AGENT_NAME is '{override}', but the project has no such agent.",
                    "override",
                )
                return
            if not same(hit.get("kind"), "prompt"):
                self.stop(
                    key,
                    label,
                    f"Agent '{override}' is a {hit.get('kind')} agent; the gateway fronts a prompt agent.",
                    "override",
                )
                return
            chosen, source = hit, "override"
        else:
            prompts = [a for a in items if same(a.get("kind"), "prompt")]
            if len(prompts) > 1:
                names = ", ".join(sorted(str(a.get("name")) for a in prompts))
                self.stop(
                    key,
                    label,
                    f"{len(prompts)} prompt agents ({names}). Set TARGET_AGENT_NAME to choose one.",
                    "dataPlane",
                )
                return
            if not prompts:
                self.add(
                    Decision(
                        key,
                        label,
                        "create",
                        "new",
                        detail="No prompt agent: scripts/20-ensure-agent.py creates one on a reused model deployment (M5).",
                        owner="this repo",
                        azd={"REUSE_FOUNDRY_AGENT": "false"},
                    )
                )
                return
            chosen, source = prompts[0], "dataPlane"
        azd = {"REUSE_FOUNDRY_AGENT": "true", "TARGET_AGENT_NAME": str(chosen["name"])}
        if chosen.get("model"):
            self.agent_model = azd["TARGET_AGENT_MODEL"] = str(chosen["model"])
        agent_id = f"{self.project['id']}/agents/{chosen['name']}"
        self.add(
            Decision(
                key,
                label,
                "reuse",
                source,
                agent_id,
                str(chosen["name"]),
                owner="reused",
                azd=azd,
            )
        )

    def model_deployments(self) -> None:
        key, label = "modelDeployments", "Model deployments"
        names: list[str] = []
        source = ""
        override = self.overrides.get("REQUIRED_MODEL_DEPLOYMENTS")
        if override:
            names, source = parse_deployment_names(override), "override"
        elif self.agent_model:
            names, source = [self.agent_model], "dataPlane"
        elif self.companion.get("FOUNDRY_MODEL_DEPLOYMENT_NAMES"):
            names, source = (
                [
                    n.strip()
                    for n in self.companion["FOUNDRY_MODEL_DEPLOYMENT_NAMES"].split(",")
                    if n.strip()
                ],
                "companion",
            )
        elif self.previous.get("REQUIRED_MODEL_DEPLOYMENTS"):
            names, source = (
                parse_deployment_names(self.previous["REQUIRED_MODEL_DEPLOYMENTS"]),
                "previousRun",
            )
        if not names:
            self.add(
                Decision(
                    key,
                    label,
                    "skip",
                    detail="The required deployment comes from the target agent's model; resolved from the VNet or in M5.",
                )
            )
            return
        deployments = (
            {}
            if self.account is None
            else {
                str(d.get("name", "")).lower(): d
                for d in (self.facts.get("modelDeployments") or {}).get(
                    str(self.account["id"]).lower(), []
                )
            }
        )
        required, missing, unfit = [], [], []
        for name in sorted(set(names)):
            d = deployments.get(name.lower())
            if d is None:
                missing.append(name)
            elif (
                not same(d.get("provisioningState"), "Succeeded")
                or int(d.get("capacity") or 0) <= 0
            ):
                unfit.append(
                    f"{name} (state {d.get('provisioningState')}, capacity {d.get('capacity')})"
                )
            required.append({"name": name, "exists": d is not None})
        if unfit:
            self.stop(
                key,
                label,
                f"Deployments without capacity or not succeeded: {', '.join(unfit)}.",
                source,
            )
            return
        azd = {
            "REQUIRED_MODEL_DEPLOYMENTS": json.dumps(required, separators=(",", ":")),
            "REUSE_MODEL_DEPLOYMENTS": "false" if missing else "true",
        }
        detail = f"Required by {source}: {', '.join(sorted(set(names)))}."
        if missing:
            detail += (
                f" Missing, created by model-deployments.bicep: {', '.join(missing)}."
            )
            self.add(
                Decision(
                    key,
                    label,
                    "create",
                    source,
                    name=",".join(missing),
                    detail=detail,
                    owner="this repo",
                    azd=azd,
                )
            )
            return
        account_id = str(self.account["id"]) if self.account else ""
        self.add(
            Decision(
                key,
                label,
                "reuse",
                source,
                f"{account_id}/deployments",
                ",".join(sorted(set(names))),
                detail,
                "reused",
                azd,
            )
        )

    def foundry_vnet(self) -> None:
        key, label = "foundryVnet", "Foundry VNet and pe-subnet"
        if self.account is None:
            if self.account_create:
                self.add(
                    Decision(
                        key,
                        label,
                        "create",
                        "new",
                        detail="Created with the Foundry account.",
                        owner="this repo",
                    )
                )
            return
        vnet_id = (
            self.overrides.get("FOUNDRY_VNET_ID") or self.companion.get("VNET_ID") or ""
        )
        source = "override" if self.overrides.get("FOUNDRY_VNET_ID") else "companion"
        if not vnet_id:
            agent_subnet = next(
                (
                    n.get("subnetArmId")
                    for n in get(self.account, "properties.networkInjections", [])
                    if n.get("subnetArmId")
                ),
                "",
            )
            vnet_id, source = id_parent(str(agent_subnet)), "resourceGraph"
        vnet = self.by_id(vnet_id)
        if vnet is None:
            self.stop(
                key,
                label,
                f"The Foundry VNet '{vnet_id.split('/')[-1]}' isn't in scope.",
                source,
            )
            return
        pe = self.foundry_private_endpoint()
        pe_subnet = (
            self.overrides.get("FOUNDRY_PE_SUBNET_ID")
            or self.companion.get("PE_SUBNET_ID")
            or str(get(pe, "properties.subnet.id", ""))
        )
        if not pe_subnet or not same(id_parent(pe_subnet), vnet_id):
            self.stop(
                key,
                label,
                "Couldn't find the Foundry private endpoint subnet in the Foundry VNet.",
                source,
            )
            return
        self.foundry_vnet_res = vnet
        self.reuse(
            key,
            label,
            vnet,
            source,
            {
                "REUSE_FOUNDRY_VNET": "true",
                "FOUNDRY_VNET_ID": str(vnet["id"]),
                "FOUNDRY_PE_SUBNET_ID": pe_subnet,
            },
            detail="Never add subnets: the Foundry template rewrites its subnet list on every provision.",
            before={"peerings": self.peering_names(vnet)},
        )

    def foundry_private_endpoint(self) -> Json | None:
        if self.account is None:
            return None
        account_id = str(self.account["id"])
        return next(
            (
                pe
                for pe in self.of_type(T_PE)
                if any(
                    same(get(c, "properties.privateLinkServiceId"), account_id)
                    for c in get(pe, "properties.privateLinkServiceConnections", [])
                )
            ),
            None,
        )

    def dns_zones(self) -> None:
        pe = self.foundry_private_endpoint()
        configs = (
            (self.facts.get("privateEndpointDnsZones") or {}).get(
                str(pe["id"]).lower(), []
            )
            if pe
            else []
        )
        for zone_name in FOUNDRY_DNS_ZONES:
            key, label = f"dnsZone:{zone_name}", f"Private DNS zone {zone_name}"
            if self.account is None:
                if self.account_create:
                    self.add(
                        Decision(
                            key,
                            label,
                            "create",
                            "new",
                            detail="Created with the Foundry account.",
                            owner="this repo",
                        )
                    )
                continue
            zones = self.of_type(
                T_DNS_ZONE, lambda r, z=zone_name: same(r.get("name"), z)
            )
            if len(zones) > 1:
                self.stop(
                    key,
                    label,
                    f"{len(zones)} zones named {zone_name} in scope. Keep one resource group in scope.",
                )
                continue
            if not zones:
                self.stop(
                    key,
                    label,
                    "Zone not found, but the Foundry account exists: the Foundry private endpoint DNS isn't where discovery expects it.",
                )
                continue
            zone = zones[0]
            config = next(
                (c for c in configs if same(c.get("zoneId"), zone["id"])), None
            )
            if config is None or int(config.get("recordSets") or 0) < 1:
                # Zones come with the Foundry account, so there's nothing to create here.
                self.stop(
                    key,
                    label,
                    "The zone holds no records for the Foundry private endpoint (its DNS zone group doesn't use it).",
                    "resourceGraph",
                )
                continue
            links = sorted(
                short_name(r)
                for r in self.of_type(
                    T_DNS_LINK,
                    lambda r, z=zone: (
                        str(r.get("id", ""))
                        .lower()
                        .startswith(str(z["id"]).lower() + "/")
                    ),
                )
            )
            self.reuse(
                key,
                label,
                zone,
                "resourceGraph",
                {},
                before={"virtualNetworkLinks": links},
            )
        reused = [
            d
            for d in self.decisions
            if d.key.startswith("dnsZone:") and d.decision == "reuse"
        ]
        if reused:
            reused[-1].azd["FOUNDRY_DNS_ZONE_IDS"] = ",".join(
                sorted(d.resource_id for d in reused)
            )

    def jumpbox(self) -> None:
        key, label = "jumpbox", "Jump box, Bastion and jump box VNet"
        found = self.resolve(T_VM, "JUMPBOX_VM_NAME", "JUMPBOX_VM_NAME")
        vm, source, ok = self.single(key, label, found, "JUMPBOX_VM_NAME")
        if not ok:
            return
        if vm is None:
            if self.params.get("deployJumpbox"):
                self.add(
                    Decision(
                        key,
                        label,
                        "create",
                        "new",
                        detail="deployJumpbox is true: modules/jumpbox.bicep creates one.",
                        owner="this repo",
                        azd={"REUSE_JUMPBOX": "false"},
                    )
                )
            else:
                self.add(
                    Decision(
                        key,
                        label,
                        "none",
                        detail="No jump box found and deployJumpbox is false: run VNet-only steps over VPN or ExpressRoute.",
                        azd={"REUSE_JUMPBOX": "false"},
                    )
                )
            return
        vnet_id = (
            self.overrides.get("JUMPBOX_VNET_ID")
            or self.companion.get("JUMPBOX_VNET_ID")
            or ""
        )
        if not vnet_id:
            nic_ids = [
                str(n.get("id", ""))
                for n in get(vm, "properties.networkProfile.networkInterfaces", [])
            ]
            nic = next((self.by_id(i) for i in nic_ids if self.by_id(i)), None)
            subnet = next(
                (
                    get(c, "properties.subnet.id")
                    for c in get(nic, "properties.ipConfigurations", [])
                ),
                "",
            )
            vnet_id = id_parent(str(subnet))
        vnet = self.by_id(vnet_id)
        if vnet is None:
            self.stop(key, label, "Couldn't find the jump box VNet in scope.", source)
            return
        if self.foundry_vnet_res is not None and not any(
            same(i, self.foundry_vnet_res["id"]) for i in self.peered_ids(vnet)
        ):
            self.unfit(
                key,
                label,
                vm,
                source,
                ["its VNet isn't peered (Connected) with the Foundry VNet"],
                {"REUSE_JUMPBOX": "false"},
            )
            return
        bastions, _, _ = self.resolve(T_BASTION, "BASTION_NAME", "BASTION_NAME")
        azd = {
            "REUSE_JUMPBOX": "true",
            "JUMPBOX_VM_NAME": short_name(vm),
            "JUMPBOX_VNET_ID": str(vnet["id"]),
        }
        if len(bastions) == 1:
            azd["BASTION_NAME"] = short_name(bastions[0])
        self.jumpbox_vnet = vnet
        self.reuse(
            key,
            label,
            vm,
            source,
            azd,
            before={"jumpboxVnetPeerings": self.peering_names(vnet)},
        )

    def log_analytics(self) -> None:
        key, label = "logAnalytics", "Log Analytics workspace"
        res, source, ok = self.single(
            key,
            label,
            self.resolve(
                T_WORKSPACE, "LOG_ANALYTICS_WORKSPACE_ID", "LOG_ANALYTICS_WORKSPACE_ID"
            ),
            "LOG_ANALYTICS_WORKSPACE_ID",
        )
        if not ok:
            return
        create_azd = {"REUSE_LOG_ANALYTICS": "false"}
        if res is None:
            self.workspace_create = True
            self.add(
                Decision(
                    key,
                    label,
                    "create",
                    "new",
                    detail="modules/observability.bicep creates it.",
                    owner="this repo",
                    azd=create_azd,
                )
            )
            return
        if not same(
            get(res, "properties.publicNetworkAccessForQuery", "Enabled"), "Enabled"
        ):
            self.workspace_create = self.unfit(
                key, label, res, source, ["query access isn't open"], create_azd
            )
            return
        self.workspace = res
        functions = (self.facts.get("workspaceFunctions") or {}).get(
            str(res["id"]).lower(), []
        )
        self.reuse(
            key,
            label,
            res,
            source,
            {
                "REUSE_LOG_ANALYTICS": "true",
                "LOG_ANALYTICS_WORKSPACE_ID": str(res["id"]),
                "LOG_ANALYTICS_WORKSPACE_NAME": short_name(res),
            },
            before={
                "fn6bFunctions": sorted(
                    f for f in functions if str(f).startswith("fn6b_")
                )
            },
        )

    def app_insights(self) -> None:
        key, label = "appInsights", "Application Insights"
        create = Decision(
            key,
            label,
            "create",
            "new",
            detail="modules/observability.bicep creates it.",
            owner="this repo",
            azd={"REUSE_APPLICATIONINSIGHTS": "false"},
        )
        if self.workspace is None:
            if self.workspace_create:
                self.add(create)
            return
        res, source, ok = self.single(
            key,
            label,
            self.resolve(T_APPI, "APPLICATIONINSIGHTS_ID", "APPLICATIONINSIGHTS_ID"),
            "APPLICATIONINSIGHTS_ID",
        )
        if not ok:
            return
        if res is None:
            self.add(create)
            return
        if not same(get(res, "properties.WorkspaceResourceId"), self.workspace["id"]):
            self.unfit(
                key,
                label,
                res,
                source,
                ["not linked to the reused workspace"],
                create.azd,
            )
            return
        self.appinsights_res = res
        self.reuse(
            key,
            label,
            res,
            source,
            {
                "REUSE_APPLICATIONINSIGHTS": "true",
                "APPLICATIONINSIGHTS_ID": str(res["id"]),
                "APPLICATIONINSIGHTS_NAME": short_name(res),
            },
            detail="APIM's logger target. C1 target decided in M7 (V7).",
        )

    def private_link_scope(self) -> None:
        key, label = "privateLinkScope", "Azure Monitor private link scope"
        res, source, ok = self.single(
            key,
            label,
            self.resolve(T_PLS, "PRIVATE_LINK_SCOPE_ID", "PRIVATE_LINK_SCOPE_ID"),
            "PRIVATE_LINK_SCOPE_ID",
        )
        if not ok:
            return
        if res is None:
            if self.workspace_create:
                self.add(
                    Decision(
                        key,
                        label,
                        "create",
                        "new",
                        detail="Created with observability.",
                        owner="this repo",
                    )
                )
            else:
                self.add(
                    Decision(
                        key,
                        label,
                        "none",
                        detail="No private link scope found; the reused workspace keeps its own access settings.",
                    )
                )
            return
        self.reuse(
            key,
            label,
            res,
            source,
            {
                "REUSE_PRIVATE_LINK_SCOPE": "true",
                "PRIVATE_LINK_SCOPE_ID": str(res["id"]),
            },
            detail="Never change its access modes.",
        )

    def apim(self) -> None:
        key, label = "apim", "API Management"
        res, source, ok = self.single(
            key, label, self.resolve(T_APIM, "APIM_NAME", "APIM_NAME"), "APIM_NAME"
        )
        if not ok:
            return
        if res is not None and self.owned(res):
            # Path C on an earlier provision: this environment's own APIM, never a reused one.
            self.apim_path = "C"
            self.managed(key, label, [res], {"REUSE_APIM": "false"})
            self.apim_private_zone()
            return
        if res is None:
            self.apim_path = "C"
            if not self.own_values.get("APIM_PUBLISHER_EMAIL"):
                self.stop(
                    key,
                    label,
                    "No APIM found, so path C creates one, which needs a publisher email. "
                    "Run: azd env set APIM_PUBLISHER_EMAIL <email>",
                )
                return
            self.add(
                Decision(
                    key,
                    label,
                    "create",
                    "new",
                    detail="Path C: Standard v2 with outbound VNet integration and an inbound private endpoint (M3).",
                    owner="this repo",
                    azd={"REUSE_APIM": "false"},
                )
            )
            self.apim_private_zone()
            return
        path, problem = apim_path(res)
        if problem:
            if self.unfit(key, label, res, source, [problem], {"REUSE_APIM": "false"}):
                self.apim_path = "C"
                self.apim_private_zone()
            return
        self.apim_path = path
        snapshot = (self.facts.get("apimSnapshots") or {}).get(
            str(res["id"]).lower(), {}
        )
        before = {
            "publicNetworkAccess": get(res, "properties.publicNetworkAccess", ""),
            "apiIds": sorted(snapshot.get("apiIds") or []),
            "privateEndpointConnections": sorted(
                str(c.get("id", ""))
                for c in get(res, "properties.privateEndpointConnections", [])
            ),
            "loggers": sorted(snapshot.get("loggers") or []),
            "diagnostics": sorted(snapshot.get("diagnostics") or []),
        }
        gateway_url = str(get(res, "properties.gatewayUrl", ""))
        azd = {
            "REUSE_APIM": "true",
            "APIM_NAME": short_name(res),
            "APIM_ID": str(res["id"]),
            "APIM_GATEWAY_HOST": gateway_url.removeprefix("https://").rstrip("/"),
            "APIM_PRINCIPAL_ID": str(get(res, "identity.principalId", "")),
        }
        if path == "A":
            self.gateway_vnet_id = id_parent(
                str(
                    get(
                        res,
                        "properties.virtualNetworkConfiguration.subnetResourceId",
                        "",
                    )
                )
            )
            azd["GATEWAY_VNET_ID"] = self.gateway_vnet_id
            private_ips = get(res, "properties.privateIPAddresses", [])
            azd["APIM_PRIVATE_IP"] = str(private_ips[0]) if private_ips else ""
        detail = {
            "A": "Path A: internal VNet mode, reused as is.",
            "B": "Path B: add an inbound private endpoint, then 10-apim-private.ps1 (consumer check).",
        }[path]
        self.apim_res = res
        self.reuse(key, label, res, source, azd, detail=detail, before=before)
        if path == "A":
            self.gateway_vnet()
            self.apim_dns_zone()
        else:
            self.apim_private_zone()

    def apim_private_zone(self) -> None:
        """Paths B and C: this repo creates privatelink.azure-api.net for the inbound private endpoint.

        Learn ("Connect privately to API Management by using an inbound private endpoint") uses that
        zone. Another one in scope would clash with the one created here, so stop instead.
        """
        key, label = "apimPrivateZone", f"Private DNS zone {APIM_PRIVATE_DNS_ZONE}"
        zones = self.of_type(
            T_DNS_ZONE, lambda r: same(r.get("name"), APIM_PRIVATE_DNS_ZONE)
        )
        mine = [z for z in zones if self.owned(z)]
        if mine:
            self.managed(key, label, mine, {})
        elif zones:
            self.stop(
                key,
                label,
                f"{APIM_PRIVATE_DNS_ZONE} already exists in scope and isn't this environment's. Paths B "
                "and C create it; reuse isn't supported. Remove it or use another resource group.",
            )
        else:
            self.add(
                Decision(
                    key,
                    label,
                    "create",
                    "new",
                    detail="modules/gateway-network.bicep (M3), with the gateway VNet.",
                    owner="this repo",
                )
            )

    def gateway_vnet(self) -> None:
        """Path A: the VNet of the internal-mode APIM, which the delegated VNets peer with (7.2)."""
        key, label = "gatewayVnet", "Gateway VNet (APIM)"
        vnet = self.by_id(self.gateway_vnet_id)
        if vnet is None:
            self.stop(key, label, "The internal-mode APIM's VNet isn't in scope.")
            return
        self.reuse(
            key,
            label,
            vnet,
            "resourceGraph",
            {"REUSE_GATEWAY_VNET": "true"},
            detail="The delegated VNets peer with it (M2).",
            before={"peerings": self.peering_names(vnet)},
        )

    def apim_dns_zone(self) -> None:
        """Path A: the private DNS zone named after the gateway host, linked to the delegated VNets (7.2)."""
        key, label = "apimDnsZone", "APIM private DNS zone"
        assert self.apim_res is not None
        host = (
            str(get(self.apim_res, "properties.gatewayUrl", ""))
            .removeprefix("https://")
            .rstrip("/")
        )
        override = self.overrides.get("APIM_DNS_ZONE_ID")
        zones = self.of_type(
            T_DNS_ZONE,
            lambda r: (
                same(r.get("id"), override) if override else same(r.get("name"), host)
            ),
        )
        source = "override" if override else "resourceGraph"
        if len(zones) != 1:
            found = "no" if not zones else f"{len(zones)}"
            self.stop(
                key,
                label,
                f"Found {found} private DNS zone(s) named {host}. The delegated VNets need exactly one to "
                "resolve the internal-mode gateway; set APIM_DNS_ZONE_ID to choose it.",
                source,
            )
            return
        zone = zones[0]
        private_ips = {
            str(ip) for ip in get(self.apim_res, "properties.privateIPAddresses", [])
        }
        records = (self.facts.get("dnsZoneARecords") or {}).get(
            str(zone["id"]).lower(), []
        )
        apex = next((r for r in records if r.get("name") == "@"), None)
        if apex is None or not private_ips & {str(ip) for ip in apex.get("ips") or []}:
            self.stop(
                key,
                label,
                f"{host} has no '@' A record for the APIM private IP ({', '.join(sorted(private_ips)) or 'none'}).",
                source,
            )
            return
        links = sorted(
            short_name(r)
            for r in self.of_type(
                T_DNS_LINK,
                lambda r: (
                    str(r.get("id", ""))
                    .lower()
                    .startswith(str(zone["id"]).lower() + "/")
                ),
            )
        )
        self.reuse(
            key,
            label,
            zone,
            source,
            {"APIM_DNS_ZONE_ID": str(zone["id"])},
            detail="Linked to the delegated VNets (M2).",
            before={"virtualNetworkLinks": links},
        )

    def reference_tables(self) -> None:
        expected = load_reference_tables()
        tables = (
            {}
            if self.workspace is None
            else (self.facts.get("workspaceTables") or {}).get(
                str(self.workspace["id"]).lower(), {}
            )
        )
        for table in expected:
            name = table["name"]
            key, label = f"table:{name}", f"Reference table {name}"
            reuse_key = f"REUSE_TABLE_{name.removesuffix('_CL').upper()}"
            columns = tables.get(name) if self.workspace is not None else None
            if self.workspace is None and not self.workspace_create:
                continue
            if columns is None:
                self.add(
                    Decision(
                        key,
                        label,
                        "create",
                        "new",
                        detail="modules/custom-tables.bicep creates it with the companion's schema.",
                        owner="this repo",
                        azd={reuse_key: "false"},
                    )
                )
                continue
            want = {(c["name"].lower(), c["type"].lower()) for c in table["columns"]}
            have = {
                (str(c.get("name", "")).lower(), str(c.get("type", "")).lower())
                for c in columns
            }
            if want != have:
                diff = sorted({n for n, _ in want ^ have})
                self.stop(
                    key,
                    label,
                    f"Schema doesn't match the companion's (columns differ: {', '.join(diff)}).",
                    "resourceGraph",
                )
                continue
            table_id = f"{self.workspace['id']}/tables/{name}" if self.workspace else ""
            self.add(
                Decision(
                    key,
                    label,
                    "reuse",
                    "resourceGraph",
                    table_id,
                    name,
                    "Read-only.",
                    "reused",
                    {reuse_key: "true"},
                )
            )

    def companion_kql(self) -> None:
        key, label = "companionKql", "Companion KQL functions (fn_*)"
        if self.workspace is None:
            return
        functions = sorted(
            str(f)
            for f in (self.facts.get("workspaceFunctions") or {}).get(
                str(self.workspace["id"]).lower(), []
            )
            if str(f).startswith("fn_")
        )
        azd = {
            "COMPANION_FN_CHARGEBACK": "true"
            if "fn_Chargeback" in functions
            else "false",
            "COMPANION_FN_FOUNDRYSPANS": "true"
            if "fn_FoundrySpans" in functions
            else "false",
        }
        if not functions:
            self.add(
                Decision(
                    key,
                    label,
                    "none",
                    detail="No companion functions: the Method 2 comparison tab stays hidden.",
                    azd=azd,
                )
            )
            return
        self.add(
            Decision(
                key,
                label,
                "reuse",
                "resourceGraph",
                f"{self.workspace['id']}/savedSearches",
                f"{len(functions)} functions",
                "Read-only; never modified.",
                "reused",
                azd,
            )
        )

    def test_user_group(self) -> None:
        key, label = "testUserGroup", "Test user group"
        group_id = (
            self.overrides.get("TEST_USER_GROUP_ID")
            or self.companion.get("TEST_USER_GROUP_ID")
            or ""
        )
        source = "override" if self.overrides.get("TEST_USER_GROUP_ID") else "companion"
        if not group_id:
            self.add(
                Decision(
                    key,
                    label,
                    "manual",
                    detail="Create the group, add the test users, then azd env set TEST_USER_GROUP_ID <object ID>.",
                )
            )
            return
        if not (self.facts.get("groups") or {}).get(group_id):
            self.stop(key, label, f"Group {group_id} isn't in the tenant.", source)
            return
        self.add(
            Decision(
                key,
                label,
                "reuse",
                source,
                group_id,
                group_id,
                owner="not owned",
                azd={"REUSE_TEST_USER_GROUP": "true", "TEST_USER_GROUP_ID": group_id},
            )
        )

    # ---------------------------------------------------------------- RBAC (BUILD-SPEC 7.9)
    def existing_assignment(
        self, scope: str, principal_id: str, role_id: str
    ) -> Json | None:
        """An assignment of role_id to principal_id at scope or inherited from above it."""
        for a in (self.facts.get("roleAssignments") or {}).get(scope.lower(), []):
            at = str(a.get("scope", "")).lower()
            if (
                same(a.get("principalId"), principal_id)
                and str(a.get("roleDefinitionId", "")).lower().endswith(role_id)
                and (scope.lower() == at or scope.lower().startswith(at + "/"))
            ):
                return dict(a)
        return None

    def grant(
        self,
        key: str,
        label: str,
        scope: str,
        principal_id: str,
        role_id: str,
        azd_key: str,
    ) -> None:
        """One role assignment: create it, keep managing ours, or skip one that exists already."""
        if not principal_id:
            # Path C: the APIM and its identity are created in the same provision.
            self.add(
                Decision(
                    key,
                    label,
                    "create",
                    "new",
                    detail="The principal is created by azd provision.",
                    owner="this repo",
                    azd={azd_key: "create"},
                )
            )
            return
        found = self.existing_assignment(scope, principal_id, role_id)
        if found is None:
            self.add(
                Decision(
                    key,
                    label,
                    "create",
                    "new",
                    detail="modules/rbac.bicep (M4).",
                    owner="this repo",
                    azd={azd_key: "create"},
                )
            )
        elif same(found.get("description"), self.assignment_description):
            self.add(
                Decision(
                    key,
                    label,
                    "create",
                    "thisEnvironment",
                    str(found.get("id", "")),
                    owner="this repo",
                    detail="Created by this environment; azd provision keeps managing it.",
                    azd={azd_key: "create"},
                )
            )
        else:
            where = (
                "here"
                if same(found.get("scope"), scope)
                else f"inherited from {str(found.get('scope', '')).split('/')[-1]}"
            )
            self.add(
                Decision(
                    key,
                    label,
                    "reuse",
                    "resourceGraph",
                    str(found.get("id", "")),
                    owner="not owned",
                    detail=f"Already granted ({where}); not redeclared.",
                    azd={azd_key: "exists"},
                )
            )

    def rbac(self) -> None:
        mode = str(self.params.get("gatewayAuthMode", "gatewayAudience"))
        project_id = str(self.project["id"]) if self.project else ""
        apim_principal = (
            str(get(self.apim_res, "identity.principalId", "")) if self.apim_res else ""
        )
        if self.project is not None and mode == "gatewayAudience":
            self.grant(
                "rbac:apimAgentConsumer",
                "Role: APIM identity -> Foundry Agent Consumer (project)",
                project_id,
                apim_principal,
                ROLE_FOUNDRY_AGENT_CONSUMER,
                "RBAC_APIM_AGENT_CONSUMER",
            )
        if self.appinsights_res is not None and (
            self.apim_res is not None or self.apim_path == "C"
        ):
            self.grant(
                "rbac:apimMetricsPublisher",
                "Role: APIM identity -> Monitoring Metrics Publisher (App Insights)",
                str(self.appinsights_res["id"]),
                apim_principal,
                ROLE_MONITORING_METRICS_PUBLISHER,
                "RBAC_APIM_METRICS_PUBLISHER",
            )
        group = (
            self.own_values.get("TEST_USER_GROUP_ID")
            or self.companion.get("TEST_USER_GROUP_ID")
            or ""
        )
        if self.project is not None and mode == "userPassthrough" and group:
            self.grant(
                "rbac:groupAgentConsumer",
                "Role: test user group -> Foundry Agent Consumer (project)",
                project_id,
                group,
                ROLE_FOUNDRY_AGENT_CONSUMER,
                "RBAC_GROUP_AGENT_CONSUMER",
            )
        if self.workspace is None:
            return
        operators = parse_id_list(self.own_values.get("OPERATOR_PRINCIPAL_IDS", "[]"))
        workspace_id = str(self.workspace["id"])
        needed = [
            o
            for o in operators
            if (
                a := self.existing_assignment(
                    workspace_id, o, ROLE_LOG_ANALYTICS_READER
                )
            )
            is None
            or same(a.get("description"), self.assignment_description)
        ]
        detail = f"{len(operators)} operator(s); {len(operators) - len(needed)} already granted elsewhere."
        self.add(
            Decision(
                "rbac:operatorReaders",
                "Role: operators -> Log Analytics Reader (workspace)",
                "create" if needed else ("reuse" if operators else "none"),
                "new" if needed else "resourceGraph",
                workspace_id if operators else "",
                detail=detail,
                owner="this repo" if needed else "not owned",
                azd={
                    "RBAC_OPERATOR_READER_IDS": json.dumps(
                        needed, separators=(",", ":")
                    )
                },
            )
        )

    # ------------------------------------------------- APIM API and logging (BUILD-SPEC 7.5, 7.6)
    def apim_logging(self) -> None:
        """Reuse the loggers, diagnostic and diagnostic setting a reused APIM already has; add only
        what's missing. A second setting that sends a category to the same workspace is rejected by
        Azure Monitor, and a companion setting is never replaced."""
        key, label = (
            "apimLogging",
            "APIM logging (loggers, diagnostics, gateway and LLM logs)",
        )
        if self.workspace is None or self.appinsights_res is None:
            return
        if self.apim_res is None and self.apim_path != "C":
            return
        workspace_id = str(self.workspace["id"])
        ours = f"foundry-m365-method6b-{self.environment_name}"
        snapshot: Json = {}
        if self.apim_res is not None:
            snapshot = (self.facts.get("apimSnapshots") or {}).get(
                str(self.apim_res["id"]).lower(), {}
            )
        loggers = list(snapshot.get("loggerDetails") or [])
        appi_logger = next(
            (
                str(lg.get("name"))
                for lg in loggers
                if same(lg.get("loggerType"), "applicationInsights")
                and same(lg.get("resourceId"), self.appinsights_res["id"])
            ),
            "",
        )
        has_am_logger = any(same(lg.get("name"), "azuremonitor") for lg in loggers)
        has_am_diag = "azuremonitor" in [
            str(d).lower() for d in snapshot.get("diagnostics") or []
        ]
        others = [
            s
            for s in snapshot.get("diagnosticSettings") or []
            if same(s.get("workspaceId"), workspace_id)
            and not same(s.get("name"), ours)
        ]
        covered = {str(c) for s in others for c in s.get("categories") or []}
        # The allLogs category group sends every category, including both of ours.
        if any(
            same(g, "allLogs") for s in others for g in s.get("categoryGroups") or []
        ):
            covered |= set(APIM_LOG_CATEGORIES)
        needed = [c for c in APIM_LOG_CATEGORIES if c not in covered]
        reused = [
            what
            for what, yes in (
                (f"logger {appi_logger}", bool(appi_logger)),
                ("azuremonitor logger", has_am_logger),
                ("azuremonitor diagnostic", has_am_diag),
                (
                    f"setting for {', '.join(sorted(covered & set(APIM_LOG_CATEGORIES)))}",
                    bool(covered & set(APIM_LOG_CATEGORIES)),
                ),
            )
            if yes
        ]
        detail = f"Reuses {', '.join(reused)}. " if reused else ""
        detail += (
            f"Adds API diagnostics and a setting '{ours}' for {', '.join(needed)}."
            if needed
            else "Adds API diagnostics."
        )
        self.add(
            Decision(
                key,
                label,
                "create",
                "new",
                str(self.apim_res["id"]) if self.apim_res else "",
                detail=detail + " modules/apim-logging.bicep (M5).",
                owner="this repo",
                azd={
                    "APIM_APPINSIGHTS_LOGGER_NAME": appi_logger,
                    "APIM_CREATE_AZUREMONITOR_LOGGER": str(not has_am_logger).lower(),
                    "APIM_CREATE_AZUREMONITOR_DIAGNOSTIC": str(not has_am_diag).lower(),
                    "APIM_DIAGNOSTIC_CATEGORIES": json.dumps(
                        needed, separators=(",", ":")
                    ),
                },
            )
        )

    def pp_network(self) -> None:
        key, label = "ppNetwork", "Power Platform delegated VNets and subnets"
        region1, region2 = (
            str(self.params.get("ppRegion1", "")).lower(),
            str(self.params.get("ppRegion2", "")).lower(),
        )
        delegated: list[tuple[Json, Json]] = []
        owned_vnet_ids: set[str] = set()
        for vnet in self.of_type(T_VNET):
            if self.owned(vnet):
                owned_vnet_ids.add(str(vnet["id"]).lower())
            for subnet in get(vnet, "properties.subnets", []):
                services = [
                    get(d, "properties.serviceName")
                    for d in get(subnet, "properties.delegations", [])
                ]
                if any(same(s, PP_DELEGATION) for s in services):
                    delegated.append((vnet, subnet))
        mine = [v for v, _ in delegated if str(v["id"]).lower() in owned_vnet_ids]
        delegated = [
            (v, s) for v, s in delegated if str(v["id"]).lower() not in owned_vnet_ids
        ]
        if mine:
            # Created by an earlier provision of this environment. Never reuse it as someone else's,
            # and leave it out of the overlap check: its ranges are this environment's own.
            delegated = []
        by_region: dict[str, list[tuple[Json, Json]]] = {}
        for vnet, subnet in delegated:
            by_region.setdefault(str(vnet.get("location", "")).lower(), []).append(
                (vnet, subnet)
            )
        if delegated and not {region1, region2} <= set(by_region):
            covered = ", ".join(sorted(by_region))
            self.stop(
                key,
                label,
                f"Delegated subnets cover {covered}, not both {region1} and {region2}. Remove or complete them before M2.",
            )
            return
        if any(len(by_region[r]) > 1 for r in (region1, region2) if r in by_region):
            self.stop(
                key,
                label,
                "More than one delegated subnet in a region. Set PP_VNET1_ID/PP_VNET2_ID after M2, or remove the extras.",
            )
            return
        reused_ids = {str(v["id"]).lower() for v, _ in delegated} | owned_vnet_ids
        existing = self.address_spaces(exclude=reused_ids)
        if delegated:
            proposed = {
                f"{short_name(v)} ({v.get('location')})": p
                for v, _ in delegated
                for p in get(v, "properties.addressSpace.addressPrefixes", [])
            }
        else:
            proposed = {
                "ppVnet1Prefix": str(self.params.get("ppVnet1Prefix", "")),
                "ppVnet2Prefix": str(self.params.get("ppVnet2Prefix", "")),
            }
        if self.apim_path in ("B", "C"):
            # Paths B and C create the gateway VNet here (BUILD-SPEC 7.4, operator decision).
            proposed["gatewayVnetPrefix"] = str(
                self.params.get("gatewayVnetPrefix", "")
            )
        problems = prefix_overlaps(proposed, existing)
        if problems:
            self.stop(key, label, "Address overlap: " + "; ".join(problems) + ".")
            return
        if not delegated:
            self.pp_create = True
            if mine:
                self.managed(key, label, mine, {"REUSE_PP_NETWORK": "false"})
                return
            note = (
                ""
                if self.gateway_vnet_id
                else " The gateway VNet is decided in M3; its ranges are checked then."
            )
            self.add(
                Decision(
                    key,
                    label,
                    "create",
                    "new",
                    detail=f"modules/pp-network.bicep (M2): {region1} and {region2}, no address overlap.{note}",
                    owner="this repo",
                    azd={"REUSE_PP_NETWORK": "false"},
                )
            )
            return
        (v1, s1), (v2, s2) = by_region[region1][0], by_region[region2][0]
        self.pp_subnets = [(v1, s1), (v2, s2)]
        azd = {
            "REUSE_PP_NETWORK": "true",
            "PP_VNET1_ID": str(v1["id"]),
            "PP_SUBNET1_ID": str(s1.get("id", "")),
            "PP_VNET2_ID": str(v2["id"]),
            "PP_SUBNET2_ID": str(s2.get("id", "")),
        }
        self.add(
            Decision(
                key,
                label,
                "reuse",
                "resourceGraph",
                str(v1["id"]),
                f"{short_name(v1)}, {short_name(v2)}",
                owner="reused",
                azd=azd,
            )
        )

    def address_spaces(self, exclude: set[str]) -> list[tuple[str, str]]:
        """(label, CIDR) for the Foundry, jump box and gateway VNets and every VNet peered with the gateway VNet."""
        spaces: list[tuple[str, str]] = []
        seen: set[str] = set()

        def add(vnet_id: str, name: str, prefixes: Iterable[str]) -> None:
            if not vnet_id or vnet_id.lower() in seen or vnet_id.lower() in exclude:
                return
            seen.add(vnet_id.lower())
            spaces.extend((f"VNet {name}", str(p)) for p in prefixes)

        for vnet in (self.foundry_vnet_res, self.jumpbox_vnet):
            if vnet is not None:
                add(
                    str(vnet["id"]),
                    short_name(vnet),
                    get(vnet, "properties.addressSpace.addressPrefixes", []),
                )
        subscription_vnets: list[Json] = list(self.facts.get("subscriptionVnets") or [])
        if self.gateway_vnet_id:
            for v in subscription_vnets:
                remote = [
                    str(get(p, "properties.remoteVirtualNetwork.id", ""))
                    for p in v.get("peerings") or []
                ]
                if same(v.get("id"), self.gateway_vnet_id) or any(
                    same(r, self.gateway_vnet_id) for r in remote
                ):
                    add(
                        str(v.get("id", "")),
                        str(v.get("name", "")),
                        v.get("addressPrefixes") or [],
                    )
        return spaces

    def enterprise_policy(self) -> None:
        key, label = "enterprisePolicy", "Power Platform enterprise policy"
        candidates, source, error = self.resolve(
            T_PP_POLICY, "ENTERPRISE_POLICY_ID", None
        )
        mine = [c for c in candidates if self.owned(c)]
        if mine and not error:
            if len(mine) > 1:
                names = ", ".join(sorted(short_name(c) for c in mine))
                self.stop(
                    key,
                    label,
                    f"This environment has {len(mine)} enterprise policies ({names}).",
                )
            else:
                linked = any(
                    c.get("type") == "powerPlatformPolicyLink"
                    and same(c.get("parentResourceId"), mine[0]["id"])
                    for c in self.previous_children
                )
                # A linked policy can't be updated (EnterprisePolicyUpdateNotAllowed), so
                # main.bicepparam skips it; scripts/15-enterprise-policy.ps1 keeps this flag current.
                azd = {
                    "REUSE_ENTERPRISE_POLICY": "false",
                    "ENTERPRISE_POLICY_LINKED": "true" if linked else "false",
                }
                if linked:
                    azd["ENTERPRISE_POLICY_ID"] = str(mine[0]["id"])
                self.managed(key, label, mine, azd)
            return
        res, source, ok = self.single(
            key, label, (candidates, source, error), "ENTERPRISE_POLICY_ID"
        )
        if not ok:
            return
        if res is None:
            self.add(
                Decision(
                    key,
                    label,
                    "create",
                    "new",
                    detail="M2 creates it; a Power Platform admin links it to the environment (manual).",
                    owner="this repo",
                    azd={
                        "REUSE_ENTERPRISE_POLICY": "false",
                        "ENTERPRISE_POLICY_LINKED": "false",
                    },
                )
            )
            return
        problems = []
        if not same(res.get("kind"), PP_POLICY_KIND):
            problems.append(f"kind is {res.get('kind')}, not {PP_POLICY_KIND}")
        referenced = {
            (str(get(v, "id", "")).lower(), str(get(v, "subnet.name", "")).lower())
            for v in get(res, "properties.networkInjection.virtualNetworks", [])
        }
        wanted = {
            (str(v["id"]).lower(), short_name(s).lower()) for v, s in self.pp_subnets
        }
        if self.pp_create or referenced != wanted:
            problems.append("doesn't reference the delegated subnets above")
        if problems:
            self.unfit(
                key, label, res, source, problems, {"REUSE_ENTERPRISE_POLICY": "false"}
            )
            return
        self.reuse(
            key,
            label,
            res,
            source,
            {"REUSE_ENTERPRISE_POLICY": "true", "ENTERPRISE_POLICY_ID": str(res["id"])},
            detail="Linking it to the environment is manual.",
        )

    def vnet_peerings(self) -> None:
        self.add(
            Decision(
                "vnetPeerings",
                "VNet peerings (delegated VNets to gateway VNet)",
                "create",
                "new",
                detail="modules/pp-network.bicep (M2), recorded as ledger children.",
                owner="this repo",
            )
        )

    def entra_apps(self) -> None:
        prefix = str(self.params.get("namePrefix", "fm6b"))
        apps = self.facts.get("entraApps") or {}
        for role in ("gateway", "connector"):
            display = f"{prefix}-6b-{role}"
            key, label = f"entraApp:{role}", f"Entra app {display}"
            reuse_key = f"REUSE_ENTRA_{role.upper()}_APP"
            found = list(apps.get(display) or [])
            if len(found) > 1:
                self.stop(
                    key,
                    label,
                    f"{len(found)} app registrations named {display}. Delete the extras or rename them.",
                )
            elif not found:
                self.add(
                    Decision(
                        key,
                        label,
                        "create",
                        "new",
                        detail="scripts/05-entra-apps.ps1 (M4).",
                        owner="this repo",
                        azd={reuse_key: "false"},
                    )
                )
            else:
                app = found[0]
                self.add(
                    Decision(
                        key,
                        label,
                        "reuse",
                        "entra",
                        str(app.get("id", "")),
                        display,
                        owner="this repo",
                        azd={
                            reuse_key: "true",
                            f"ENTRA_{role.upper()}_APP_ID": str(app.get("appId", "")),
                        },
                    )
                )

    def workbook(self) -> None:
        self.add(
            Decision(
                "workbook",
                "Workbook Method 6B chargeback",
                "create",
                "new",
                detail="modules/workbook.bicep (M9).",
                owner="this repo",
            )
        )

    def run(self) -> Result:
        for row in (
            self.resource_group,
            self.foundry_account,
            self.foundry_project,
            self.foundry_agent,
            self.model_deployments,
            self.foundry_vnet,
            self.dns_zones,
            self.jumpbox,
            self.log_analytics,
            self.app_insights,
            self.private_link_scope,
            self.apim,
            self.reference_tables,
            self.companion_kql,
            self.test_user_group,
            self.rbac,
            self.apim_logging,
            self.pp_network,
            self.enterprise_policy,
            self.vnet_peerings,
            self.entra_apps,
            self.workbook,
        ):
            row()
        return Result(self.decisions, self.apim_path)


def parse_id_list(value: str) -> list[str]:
    """OPERATOR_PRINCIPAL_IDS: a JSON array of object IDs (or a comma list)."""
    try:
        parsed = json.loads(value or "[]")
    except json.JSONDecodeError:
        return [v.strip() for v in value.split(",") if v.strip()]
    return [str(p) for p in parsed] if isinstance(parsed, list) else []


def parse_deployment_names(value: str) -> list[str]:
    """REQUIRED_MODEL_DEPLOYMENTS: a JSON array of names or of { name } objects, or a comma list."""
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return [n.strip() for n in value.split(",") if n.strip()]
    if not isinstance(parsed, list):
        raise FactsError("REQUIRED_MODEL_DEPLOYMENTS must be a JSON array.")
    return [str(p["name"] if isinstance(p, dict) else p) for p in parsed]


def apim_path(apim: Json) -> tuple[str, str]:
    """(path, problem) for a found APIM instance (BUILD-SPEC 7.4).

    Learn ("Connect privately to API Management by using an inbound private endpoint"): classic
    tiers can't combine an inbound private endpoint with VNet injection, and without injection a
    classic gateway can't reach the private Foundry endpoint. v2 tiers reach it through outbound
    VNet integration, which ARM reports as virtualNetworkType External with a subnet.
    """
    vnet_type = str(get(apim, "properties.virtualNetworkType", "None") or "None")
    sku = str(get(apim, "sku.name", ""))
    integrated = bool(
        get(apim, "properties.virtualNetworkConfiguration.subnetResourceId")
    )
    if same(vnet_type, "Internal"):
        return "A", ""
    if sku.lower() not in APIM_PE_SKUS:
        return "", f"the {sku} tier doesn't support an inbound private endpoint"
    if sku.lower() in APIM_V2_SKUS:
        # v2 outbound integration shows as virtualNetworkType External plus a subnet (a Standard v2
        # deployment of modules/apim-new.bicep, December 2026); a subnet means it's integrated.
        if integrated:
            return "B", ""
        return (
            "",
            "it has no outbound VNet integration, so it can't reach the private Foundry endpoint",
        )
    if same(vnet_type, "External"):
        return (
            "",
            "classic external VNet mode can't take an inbound private endpoint (Learn)",
        )
    return (
        "",
        "a classic instance outside a VNet can't reach the private Foundry endpoint",
    )


def build_ledger(result: Result, previous: Json | None, environment_name: str) -> Json:
    """The reuse ledger. Before snapshots and child entries from earlier runs are kept."""
    previous = previous or {}
    prev_entries = {e.get("key"): e for e in previous.get("resources") or []}
    entries = []
    for d in result.decisions:
        entry = d.ledger_entry()
        prev = prev_entries.get(d.key)
        if prev and "before" in prev and same(prev.get("resourceId"), d.resource_id):
            entry["before"] = prev["before"]
        entries.append(entry)
    return {
        "schemaVersion": LEDGER_SCHEMA_VERSION,
        "environmentName": environment_name,
        "apimPath": result.apim_path,
        "resources": entries,
        "azdValues": result.azd_values,
        "children": list(previous.get("children") or []),
    }


def dump_json(data: Json) -> str:
    return json.dumps(data, indent=2, sort_keys=True) + "\n"


def format_table(result: Result, ledger: Json | None = None) -> str:
    parents = {
        str(c.get("parentResourceId", "")).lower()
        for c in (ledger or {}).get("children") or []
    }
    rows = []
    for d in result.decisions:
        shown = (
            "changed"
            if d.decision == "reuse" and d.resource_id.lower() in parents
            else d.decision
        )
        rows.append((d.label, shown, d.source, d.resource_id or d.name or "-"))
    widths = [
        max(len(r[i]) for r in [("Resource", "Decision", "Source", "ID"), *rows])
        for i in range(3)
    ]
    lines = [
        f"{'Resource':<{widths[0]}}  {'Decision':<{widths[1]}}  {'Source':<{widths[2]}}  ID"
    ]
    lines.append("-" * (sum(widths) + 10))
    for d, (label, shown, source, rid) in zip(result.decisions, rows, strict=True):
        lines.append(
            f"{label:<{widths[0]}}  {shown:<{widths[1]}}  {source:<{widths[2]}}  {rid}"
        )
        if d.detail and d.decision != "reuse":
            lines.append(f"{'':<{widths[0]}}  -> {d.detail}")
    if result.apim_path:
        lines.append(f"\nAPIM_PATH = {result.apim_path}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Decide reuse or create from discovery facts (BUILD-SPEC 4)."
    )
    parser.add_argument("--facts", required=True, type=Path)
    parser.add_argument(
        "--ledger", required=True, type=Path, help=".azure/<env>/reuse-ledger.json"
    )
    parser.add_argument(
        "--result",
        required=True,
        type=Path,
        help="where to write the decisions for 01-discover.ps1",
    )
    parser.add_argument("--allow-create-on-unfit", action="store_true")
    args = parser.parse_args(argv)

    try:
        facts = json.loads(args.facts.read_text(encoding="utf-8"))
        previous = (
            json.loads(args.ledger.read_text(encoding="utf-8"))
            if args.ledger.exists()
            else None
        )
        result = Discovery(facts, previous, args.allow_create_on_unfit).run()
    except (OSError, json.JSONDecodeError, FactsError) as exc:
        print(f"Discovery input error: {exc}", file=sys.stderr)
        return 1

    ledger = (
        None
        if result.stopped
        else build_ledger(result, previous, str(facts.get("environmentName", "")))
    )
    print(format_table(result, ledger or previous))
    args.result.write_text(
        dump_json(
            {
                "stopped": result.stopped,
                "apimPath": result.apim_path,
                "azdValues": {} if result.stopped else result.azd_values,
            }
        ),
        encoding="utf-8",
    )
    if result.stopped:
        print(
            "\nDiscovery stopped. Nothing was written to azd or the ledger.",
            file=sys.stderr,
        )
        return 2
    new_text = dump_json(ledger or {})
    old_text = args.ledger.read_text(encoding="utf-8") if args.ledger.exists() else ""
    if new_text != old_text:
        args.ledger.parent.mkdir(parents=True, exist_ok=True)
        args.ledger.write_text(new_text, encoding="utf-8")
        print(f"\nLedger {'updated' if old_text else 'created'}: {args.ledger}")
    else:
        print(f"\nLedger unchanged: {args.ledger}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
