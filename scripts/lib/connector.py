"""Render the custom connector files from the templates in copilot-studio/connector/ (BUILD-SPEC 8.2).

The templates are checked in with placeholders: host apim-gateway-host.invalid, agent name
TARGET_AGENT_NAME, and the REPLACE_ME_* values that `pac connector init --connection-template
OAuthAAD` generates. Rendering sets them from the azd environment and writes the result to out/
(git-ignored), so no host name, app ID or tenant ID lands in the repo. There's never a client
secret: the operator pastes it into the connector in the maker portal.

Mock mode (`--mock`) renders a test-only connector, "Foundry Gateway 6B Mock", with the
same operation and schemas, no authentication, and custom code (mock/script.csx) that answers
InvokeAgent itself. It needs no Azure, VNet link or Entra app, so the Copilot Studio agent and
topic can be built and tested in any Power Platform environment.

Usage:
  python -m scripts.lib.connector render --out out/connector --host H --agent A --client-id C
      --tenant-id T --auth-mode gatewayAudience --gateway-app-id G
  python -m scripts.lib.connector render --mock --out out/connector-mock [--agent A]
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from pathlib import Path
from typing import Any

TEMPLATES = Path(__file__).resolve().parents[2] / "copilot-studio" / "connector"
PLACEHOLDER_HOST = "apim-gateway-host.invalid"
PLACEHOLDER_AGENT = "TARGET_AGENT_NAME"
FOUNDRY_RESOURCE = "https://ai.azure.com"
MOCK_TITLE = "Foundry Gateway 6B Mock"
# pac connector create derives the connector name from the OpenAPI title: at most 30 characters,
# letters, digits, spaces, '-' or '_', starting with a letter or digit (both rejections seen live).
TITLE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _-]{0,29}$")
# RFC 2606 reserved name: the custom code answers every call, so nothing is sent here.
MOCK_HOST = "mock-gateway.example.com"
MOCK_AGENT = "mock-agent"
MOCK_SCRIPT = TEMPLATES / "mock" / "script.csx"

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
        # An Azure CLI token for https://ai.azure.com carries scp user_impersonation (V6, December 2026).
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
    check_title(api)
    return api, props


def check_title(api: Json) -> None:
    title = str((api.get("info") or {}).get("title", ""))
    if not TITLE_RE.match(title):
        raise ConnectorError(
            f"The connector title '{title}' must be 1 to 30 letters, digits, spaces, '-' or '_' (pac connector create)."
        )


def render_mock(
    definition: Json, properties: Json, *, agent: str = MOCK_AGENT
) -> tuple[Json, Json]:
    """The test-only connector: same operation and schemas, no auth, custom code for InvokeAgent."""
    api = copy.deepcopy(definition)
    api["host"] = MOCK_HOST
    api["info"]["title"] = MOCK_TITLE
    api["info"]["description"] = (
        "Test only: a stand-in for the Method 6B gateway. Custom code answers every call "
        "(200, 429 when the message contains #throttle, 403 when it contains #quota); nothing "
        "leaves Power Platform."
    )
    api.pop("securityDefinitions", None)
    api.pop("security", None)
    for operation in (api.get("paths") or {}).values():
        for verb in operation.values():
            for parameter in verb.get("parameters") or []:
                if parameter.get("name") == "agentName":
                    parameter["default"] = agent

    props = copy.deepcopy(properties)
    props["properties"]["connectionParameters"] = {}
    # Learn (custom connector CLI): scriptOperations lists the operations that run the script.
    props["properties"]["scriptOperations"] = sorted(
        verb["operationId"]
        for operation in (api.get("paths") or {}).values()
        for verb in operation.values()
    )

    leftovers = [
        marker
        for marker in ("REPLACE_ME", PLACEHOLDER_HOST, PLACEHOLDER_AGENT)
        if marker in json.dumps(api) + json.dumps(props)
    ]
    if leftovers:
        raise ConnectorError(
            f"Placeholders left after rendering: {', '.join(leftovers)}."
        )
    check_title(api)
    return api, props


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render the custom connector files.")
    sub = parser.add_subparsers(dest="command", required=True)
    r = sub.add_parser("render")
    r.add_argument("--out", required=True, type=Path)
    r.add_argument(
        "--mock", action="store_true", help="Render the test-only mock connector"
    )
    for name in ("host", "agent", "client-id", "tenant-id", "auth-mode"):
        r.add_argument(f"--{name}", default="")
    r.add_argument("--gateway-app-id", default="")
    args = parser.parse_args(argv)
    if not args.mock:
        missing = [
            f"--{n}"
            for n in ("host", "agent", "client-id", "tenant-id", "auth-mode")
            if not getattr(args, n.replace("-", "_"))
        ]
        if missing:
            parser.error(f"Missing {', '.join(missing)} (or pass --mock).")

    definition = json.loads(
        (TEMPLATES / "apiDefinition.swagger.json").read_text(encoding="utf-8")
    )
    properties = json.loads(
        (TEMPLATES / "apiProperties.json").read_text(encoding="utf-8")
    )
    try:
        if args.mock:
            api, props = render_mock(
                definition, properties, agent=args.agent or MOCK_AGENT
            )
        else:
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
    if args.mock:
        (args.out / "script.csx").write_text(
            MOCK_SCRIPT.read_text(encoding="utf-8"), encoding="utf-8"
        )
        print(f"Rendered the mock connector ({MOCK_TITLE}) to {args.out}.")
        return 0
    print(
        f"Rendered the connector for {args.host} (agent {args.agent}, {args.auth_mode}) to {args.out}."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
