"""Render the custom connector files from the templates in copilot-studio/connector/ (BUILD-SPEC 8.2).

The templates are checked in with placeholders: host apim-gateway-host.invalid, agent name
TARGET_AGENT_NAME, and the REPLACE_ME_* values that `pac connector init --connection-template
OAuthAAD` generates. Rendering sets them from the azd environment and writes the result to out/
(git-ignored), so no host name, app ID or tenant ID lands in the repo. There's never a client
secret: the operator pastes it into the connector in the maker portal.

Usage:
  python -m scripts.lib.connector render --out out/connector --host H --agent A --client-id C
      --tenant-id T --auth-mode gatewayAudience --gateway-app-id G
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path
from typing import Any

TEMPLATES = Path(__file__).resolve().parents[2] / "copilot-studio" / "connector"
PLACEHOLDER_HOST = "apim-gateway-host.invalid"
PLACEHOLDER_AGENT = "TARGET_AGENT_NAME"
FOUNDRY_RESOURCE = "https://ai.azure.com"

Json = dict[str, Any]


class ConnectorError(ValueError):
    """A setting is missing or a placeholder survived rendering."""


def resource_and_scope(auth_mode: str, gateway_app_id: str) -> tuple[str, str]:
    """The token audience the connector asks for, and its scope (BUILD-SPEC 7.7, 8.2)."""
    if auth_mode == "gatewayAudience":
        if not gateway_app_id:
            raise ConnectorError(
                "gatewayAudience mode needs the gateway app ID (scripts/05-entra-apps.ps1)."
            )
        return f"api://{gateway_app_id}", f"api://{gateway_app_id}/Agent.Invoke"
    if auth_mode == "userPassthrough":
        # VERIFY: the delegated permission name on https://ai.azure.com (V6).
        return FOUNDRY_RESOURCE, f"{FOUNDRY_RESOURCE}/user_impersonation"
    raise ConnectorError(f"Unknown auth mode '{auth_mode}'.")


def render(
    definition: Json,
    properties: Json,
    *,
    host: str,
    agent: str,
    client_id: str,
    tenant_id: str,
    auth_mode: str,
    gateway_app_id: str = "",
) -> tuple[Json, Json]:
    missing = [
        n
        for n, v in (
            ("host", host),
            ("agent", agent),
            ("client ID", client_id),
            ("tenant ID", tenant_id),
        )
        if not v
    ]
    if missing:
        raise ConnectorError(f"Missing {', '.join(missing)}.")
    resource, scope = resource_and_scope(auth_mode, gateway_app_id)

    api = copy.deepcopy(definition)
    api["host"] = host
    for operation in (api.get("paths") or {}).values():
        for verb in operation.values():
            for parameter in verb.get("parameters") or []:
                if parameter.get("name") == "agentName":
                    parameter["default"] = agent

    props = copy.deepcopy(properties)
    oauth = props["properties"]["connectionParameters"]["token"]["oAuthSettings"]
    oauth["clientId"] = client_id
    oauth["scopes"] = [scope]
    oauth["properties"]["AzureActiveDirectoryResourceId"] = resource
    oauth["customParameters"]["tenantId"]["value"] = tenant_id
    oauth["customParameters"]["resourceUri"]["value"] = resource

    leftovers = [
        marker
        for marker in ("REPLACE_ME", PLACEHOLDER_HOST, PLACEHOLDER_AGENT)
        if marker in json.dumps(api) + json.dumps(props)
    ]
    if leftovers:
        raise ConnectorError(
            f"Placeholders left after rendering: {', '.join(leftovers)}."
        )
    return api, props


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render the custom connector files.")
    sub = parser.add_subparsers(dest="command", required=True)
    r = sub.add_parser("render")
    r.add_argument("--out", required=True, type=Path)
    for name in ("host", "agent", "client-id", "tenant-id", "auth-mode"):
        r.add_argument(f"--{name}", required=True)
    r.add_argument("--gateway-app-id", default="")
    args = parser.parse_args(argv)

    definition = json.loads(
        (TEMPLATES / "apiDefinition.swagger.json").read_text(encoding="utf-8")
    )
    properties = json.loads(
        (TEMPLATES / "apiProperties.json").read_text(encoding="utf-8")
    )
    try:
        api, props = render(
            definition,
            properties,
            host=args.host,
            agent=args.agent,
            client_id=args.client_id,
            tenant_id=args.tenant_id,
            auth_mode=args.auth_mode,
            gateway_app_id=args.gateway_app_id,
        )
    except ConnectorError as exc:
        print(f"Connector error: {exc}", file=sys.stderr)
        return 1
    try:
        from openapi_spec_validator import validate

        validate(api)
    except ImportError:
        print(
            "openapi-spec-validator isn't installed; skipped schema validation (CI validates the template)."
        )
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "apiDefinition.swagger.json").write_text(
        json.dumps(api, indent=2) + "\n", encoding="utf-8"
    )
    (args.out / "apiProperties.json").write_text(
        json.dumps(props, indent=2) + "\n", encoding="utf-8"
    )
    print(
        f"Rendered the connector for {args.host} (agent {args.agent}, {args.auth_mode}) to {args.out}."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
