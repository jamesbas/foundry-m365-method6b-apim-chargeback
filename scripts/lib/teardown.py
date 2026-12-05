"""Teardown plan from the reuse ledger and this environment's resources (BUILD-SPEC 14).

scripts/99-teardown.ps1 runs the plan; this module only decides what's in it, so the rules can be
tested without Azure:

- created: resources in the resource group tagged both azd-env-name = <environment> and
  demo = foundry-m365-method6b (every module gets both from main.bicep), that aren't ledger
  children, in dependency order (workbook, enterprise policy, private endpoints, APIM, DNS links
  and zones, VNets, NSGs, ...). The demo tag keeps another azd project with the same environment
  name out. A resource the ledger records as reused is never deleted; it's reported as a conflict.
- children: what this repo added to reused parents (ledger "children"), in the order they must
  be removed: role assignments, diagnostic settings, the foundry-agent API, APIM diagnostics and
  loggers it added, backend, named values, fn6b_* functions, DNS zone links, VNet peerings. The API
  goes before the loggers its diagnostics use and the named values its policy uses. Within a type,
  the latest added goes first.
- held: what's kept and why. Path B with public access still disabled: the APIM's private
  endpoint and the gateway network it depends on (gateway VNet and NSGs, privatelink.azure-api.net
  and its links, peerings and links to the gateway VNet), unless public access is restored. While
  the enterprise policy is linked: the policy and the delegated VNets and NSGs.
- entra: the gateway and connector app registrations (99-teardown.ps1 deletes one only if it
  carries this environment's foundry-m365-method6b:<env> tag).
- reused: what's left alone.

Usage:
  python -m scripts.lib.teardown plan --ledger L --resources FILE --environment E
      [--restore-public-access] [--agent-created NAME] [--out-dir DIR]
  python -m scripts.lib.teardown delete-agent --endpoint URL --name NAME --environment E
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

Json = dict[str, Any]

DEMO_TAG = "foundry-m365-method6b"
# modules/gateway-network.bicep names its VNet and NSGs vnet-/nsg-<prefix>-6b-gw-..., and the
# peerings and DNS links to that VNet are named after it.
GATEWAY_MARKER = "-6b-gw-"
APIM_ZONE = "privatelink.azure-api.net"

# API versions for GET and DELETE, the same as the modules in infra/modules that declare each type
# (tests/test_teardown.py checks they match).
API_VERSIONS = {
    "microsoft.authorization/roleassignments": "2022-04-01",
    "microsoft.insights/diagnosticsettings": "2021-05-01-preview",
    "microsoft.insights/workbooks": "2023-06-01",
    "microsoft.insights/components": "2020-02-02",
    "microsoft.apimanagement/service": "2024-05-01",
    "microsoft.apimanagement/service/apis": "2024-05-01",
    "microsoft.apimanagement/service/diagnostics": "2024-05-01",
    "microsoft.apimanagement/service/loggers": "2024-05-01",
    "microsoft.apimanagement/service/backends": "2024-05-01",
    "microsoft.apimanagement/service/namedvalues": "2024-05-01",
    "microsoft.operationalinsights/workspaces/savedsearches": "2023-09-01",
    "microsoft.network/privatednszones": "2024-06-01",
    "microsoft.network/privatednszones/virtualnetworklinks": "2024-06-01",
    "microsoft.network/virtualnetworks": "2024-05-01",
    "microsoft.network/virtualnetworks/virtualnetworkpeerings": "2024-05-01",
    "microsoft.network/networksecuritygroups": "2024-05-01",
    "microsoft.network/privateendpoints": "2024-05-01",
    "microsoft.powerplatform/enterprisepolicies": "2020-10-30-preview",
}

CHILD_ORDER = (
    "roleAssignment",
    "diagnosticSetting",
    "apimApi",
    "apimDiagnostic",
    "apimLogger",
    "apimBackend",
    "apimNamedValue",
    "savedSearch",
    "privateDnsZoneLink",
    "vnetPeering",
    "apimPrivateEndpoint",
)
ENTRA_TYPES = ("entraApplication", "entraAppRoleAssignment")

CREATED_ORDER = (
    "microsoft.insights/workbooks",
    "microsoft.operationalinsights/workspaces/tables",
    "microsoft.powerplatform/enterprisepolicies",
    "microsoft.network/privateendpoints",
    "microsoft.apimanagement/service",
    "microsoft.network/privatednszones/virtualnetworklinks",
    "microsoft.network/privatednszones",
    "microsoft.network/virtualnetworks",
    "microsoft.network/networksecuritygroups",
    "microsoft.insights/components",
    "microsoft.cognitiveservices/accounts/deployments",
)
# Can't be deleted while the enterprise policy is linked to a Power Platform environment.
LINK_BLOCKED = (
    "microsoft.powerplatform/enterprisepolicies",
    "microsoft.network/virtualnetworks",
    "microsoft.network/networksecuritygroups",
)
USER_ID_RE = re.compile(r"\b(?:oid|userOid|UserOid|UserUpn|userUpn)\b")
PRIVATE_HOLD = (
    "Path B: the APIM stays private, so its private endpoint and the gateway network it uses stay. "
    "Rerun with -RestoreApimPublicAccess to restore public access and remove them."
)
LINK_HOLD = "The enterprise policy is linked. Run ./scripts/15-enterprise-policy.ps1 -Unlink first."


def arm_type(resource_id: str) -> str:
    """Lowercase type of the last provider in an ARM ID, for example
    microsoft.network/virtualnetworks/virtualnetworkpeerings."""
    tail = resource_id.rsplit("/providers/", 1)[-1].strip("/").lower()
    segments = tail.split("/")
    if len(segments) < 2:
        return ""
    return "/".join([segments[0], *segments[1::2]])


def short_name(resource_id: str) -> str:
    """Name with its parent names, for example vnet-a/peer-b (no subscription or group)."""
    tail = resource_id.rsplit("/providers/", 1)[-1].strip("/")
    segments = tail.split("/")
    return "/".join(segments[2::2]) if len(segments) > 2 else tail


def api_version(resource_id: str) -> str:
    return API_VERSIONS.get(arm_type(resource_id), "")


def owned(resource: Json, environment: str) -> bool:
    tags = resource.get("tags") or {}
    return tags.get("azd-env-name") == environment and tags.get("demo") == DEMO_TAG


def in_gateway_network(item: Json) -> bool:
    """The path B/C gateway network: private endpoints, the APIM zone and its links, and anything
    named after the gateway VNet (the VNet, its NSGs, peerings and DNS links to it)."""
    name = str(item["name"]).lower()
    if item["armType"] == "microsoft.network/privateendpoints":
        return True
    if (
        item["armType"].startswith("microsoft.network/privatednszones")
        and name.split("/")[0] == APIM_ZONE
    ):
        return True
    return GATEWAY_MARKER in name


def _item(resource_id: str, kind: str, **extra: Any) -> Json:
    return {
        "id": resource_id,
        "type": kind,
        "armType": arm_type(resource_id),
        "name": short_name(resource_id),
        "apiVersion": api_version(resource_id),
        **extra,
    }


def build_plan(
    ledger: Json,
    resources: list[Json],
    environment: str,
    restore_public_access: bool = False,
    agent_created: str = "",
) -> Json:
    """The teardown plan. resources: the resource group's resources (id, type, name, location,
    resourceGroup, tags); only this environment's are considered."""
    if ledger.get("environmentName") and ledger["environmentName"] != environment:
        raise ValueError(
            f"The ledger is for environment {ledger['environmentName']!r}, not {environment!r}."
        )
    children: list[Json] = list(ledger.get("children", []))
    entries: list[Json] = list(ledger.get("resources", []))
    reused = [r for r in entries if r.get("owner") in ("reused", "not owned")]
    reused_ids = {
        str(r.get("resourceId", "")).lower() for r in reused if r.get("resourceId")
    }
    child_ids = {str(c.get("childId", "")).lower() for c in children}
    apim_path = str(ledger.get("apimPath", ""))

    by_type: dict[str, list[Json]] = {}
    for child in children:
        by_type.setdefault(str(child.get("type")), []).append(child)

    plan: Json = {
        "environment": environment,
        "apimPath": apim_path,
        "children": [],
        "created": [],
        "held": [],
        "conflicts": [],
        "entra": [],
        "entraAssignments": len(by_type.get("entraAppRoleAssignment", [])),
        "publicAccess": None,
        "policyLinks": [
            {"environmentId": c.get("environmentId"), "childId": c.get("childId")}
            for c in by_type.get("powerPlatformPolicyLink", [])
        ],
        "agent": agent_created or None,
        "reused": [
            {
                "key": r.get("key"),
                "label": r.get("label"),
                "name": r.get("name"),
                "owner": r.get("owner"),
            }
            for r in reused
        ],
        "unknownChildren": [],
    }
    linked = bool(plan["policyLinks"])

    for change in by_type.get("settingChange", []):
        if change.get("setting") == "publicNetworkAccess":
            plan["publicAccess"] = {
                "apimId": change.get("parentResourceId"),
                "childId": change.get("childId"),
                "before": change.get("before"),
                "after": change.get("after"),
                "restore": restore_public_access,
            }
    access = plan["publicAccess"]
    # Only path B leaves a reused APIM behind; hold its endpoint only while this repo's change
    # (public access Disabled) is in place and isn't being restored.
    stays_private = (
        apim_path == "B"
        and bool(access)
        and access.get("after") == "Disabled"
        and not restore_public_access
    )

    for kind in CHILD_ORDER:
        for child in reversed(by_type.get(kind, [])):
            item = _item(
                str(child["childId"]),
                kind,
                parent=short_name(str(child.get("parentResourceId", ""))),
            )
            if child.get("role"):
                item["name"] = f"{child['role']} on {item['parent']}"
            if stays_private and (
                kind == "apimPrivateEndpoint" or in_gateway_network(item)
            ):
                plan["held"].append(item | {"reason": PRIVATE_HOLD})
                continue
            plan["children"].append(item)

    known = (
        set(CHILD_ORDER)
        | set(ENTRA_TYPES)
        | {"settingChange", "powerPlatformPolicyLink"}
    )
    plan["unknownChildren"] = [c for c in children if c.get("type") not in known]

    for app in by_type.get("entraApplication", []):
        plan["entra"].append(
            {
                "objectId": str(app["childId"]).rsplit("/", 1)[-1],
                "childId": app["childId"],
                "displayName": app.get("displayName"),
                "appId": app.get("appId"),
            }
        )

    rank = {t: i for i, t in enumerate(CREATED_ORDER)}
    created = []
    for res in resources:
        rid = str(res.get("id", ""))
        low = rid.lower()
        if not rid or low in child_ids or not owned(res, environment):
            continue
        item = _item(
            rid,
            "created",
            location=res.get("location"),
            resourceGroup=res.get("resourceGroup"),
        )
        if low in reused_ids:
            plan["conflicts"].append(
                item
                | {
                    "reason": "Tagged with this environment but recorded as reused; left alone."
                }
            )
            continue
        if stays_private and in_gateway_network(item):
            plan["held"].append(item | {"reason": PRIVATE_HOLD})
            continue
        if linked and item["armType"] in LINK_BLOCKED and not in_gateway_network(item):
            plan["held"].append(item | {"reason": LINK_HOLD})
            continue
        if item["armType"] == "microsoft.apimanagement/service":
            item["purge"] = True
        created.append(item)
    created.sort(key=lambda r: (rank.get(r["armType"], len(rank)), r["name"].lower()))
    plan["created"] = created
    return plan


def files_with_user_ids(out_dir: Path) -> list[str]:
    """Files under out_dir that carry user object IDs or UPNs (BUILD-SPEC 14 step 8)."""
    if not out_dir.is_dir():
        return []
    found = []
    for path in sorted(p for p in out_dir.rglob("*") if p.is_file()):
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if USER_ID_RE.search(text):
            found.append(str(path))
    return found


def delete_agent(endpoint: str, name: str, environment: str) -> int:
    """DELETE {endpoint}/agents/{name}?api-version=v1 (Learn: Foundry REST, Agents - delete agent),
    only if the agent's createdBy metadata names this environment. Exit codes: 0 deleted, already
    gone, or not ours (left alone); 1 failed; 2 not inside the VNet."""
    from urllib.parse import quote

    from scripts.lib.foundry_rest import (
        FOUNDRY_SCOPE,
        check_reachable,
        created_by_env,
        get_token,
        request,
    )

    token = get_token(FOUNDRY_SCOPE, "FOUNDRY_ACCESS_TOKEN")
    base = endpoint.rstrip("/")
    try:
        check_reachable(f"{base}/agents?api-version=v1&limit=1", token)
    except SystemExit as exc:
        print(exc, file=sys.stderr)
        return 2
    url = f"{base}/agents/{quote(name, safe='')}?api-version=v1"
    found = request("GET", url, token)
    if found.status == 404:
        print(f"Agent {name}: already gone.")
        return 0
    if found.status != 200:
        print(f"Reading agent {name} failed with HTTP {found.status}.", file=sys.stderr)
        return 1
    if not created_by_env(found.json(), environment):
        print(f"Agent {name}: not created by environment {environment}; left alone.")
        return 0
    result = request("DELETE", url, token)
    if result.status in (200, 204, 404):
        print(f"Agent {name}: deleted.")
        return 0
    print(f"Deleting agent {name} failed with HTTP {result.status}.", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--ledger", type=Path, required=True)
    p.add_argument(
        "--resources", type=Path, required=True, help="JSON array from az resource list"
    )
    p.add_argument("--environment", required=True)
    p.add_argument("--restore-public-access", action="store_true")
    p.add_argument("--agent-created", default="")
    p.add_argument("--out-dir", type=Path)
    d = sub.add_parser("delete-agent")
    d.add_argument("--endpoint", required=True)
    d.add_argument("--name", required=True)
    d.add_argument("--environment", required=True)
    args = parser.parse_args(argv)
    if args.command == "delete-agent":
        return delete_agent(args.endpoint, args.name, args.environment)
    if not args.ledger.exists():
        print(
            f"No reuse ledger at {args.ledger}. Nothing to tear down from it.",
            file=sys.stderr,
        )
        return 1
    ledger = json.loads(args.ledger.read_text(encoding="utf-8"))
    resources = json.loads(args.resources.read_text(encoding="utf-8-sig") or "[]")
    try:
        plan = build_plan(
            ledger,
            resources,
            args.environment,
            args.restore_public_access,
            args.agent_created,
        )
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    plan["outFiles"] = files_with_user_ids(args.out_dir) if args.out_dir else []
    print(json.dumps(plan, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
