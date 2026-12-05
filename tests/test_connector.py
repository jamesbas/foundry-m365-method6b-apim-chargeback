"""Connector rendering (BUILD-SPEC 8.2): placeholders replaced, nothing left behind, no secret."""

from __future__ import annotations

import json

import pytest

from scripts.lib.connector import (
    MOCK_SCRIPT,
    TEMPLATES,
    ConnectorError,
    check_title,
    render,
    render_mock,
)

DEFINITION = json.loads(
    (TEMPLATES / "apiDefinition.swagger.json").read_text(encoding="utf-8")
)
PROPERTIES = json.loads((TEMPLATES / "apiProperties.json").read_text(encoding="utf-8"))
SETTINGS = {
    "host": "apim1.azure-api.net",
    "agent": "demo-prompt-agent",
    "client_id": "connector-app",
    "tenant_id": "tenant-1",
    "auth_mode": "gatewayAudience",
    "gateway_app_id": "gateway-app",
}


def test_render_points_the_connector_at_the_gateway_audience() -> None:
    api, props = render(DEFINITION, PROPERTIES, **SETTINGS)
    oauth = props["properties"]["connectionParameters"]["token"]["oAuthSettings"]

    assert api["host"] == "apim1.azure-api.net"
    agent = api["paths"]["/agents/{agentName}/responses"]["post"]["parameters"][0]
    assert (agent["default"], agent["x-ms-visibility"]) == (
        "demo-prompt-agent",
        "internal",
    )
    assert oauth["scopes"] == ["api://gateway-app/Agent.Invoke"]
    assert oauth["customParameters"]["resourceUri"]["value"] == "api://gateway-app"
    assert oauth["redirectMode"] == "GlobalPerConnector"
    assert "secret" not in json.dumps(props).lower()
    # The templates themselves stay untouched.
    assert DEFINITION["host"] == "apim-gateway-host.invalid"


def test_render_refuses_missing_settings() -> None:
    with pytest.raises(ConnectorError, match="gateway app ID"):
        render(DEFINITION, PROPERTIES, **(SETTINGS | {"gateway_app_id": ""}))
    with pytest.raises(ConnectorError, match="host"):
        render(DEFINITION, PROPERTIES, **(SETTINGS | {"host": ""}))


def test_mock_has_the_same_action_without_auth_and_runs_the_script() -> None:
    api, props = render_mock(DEFINITION, PROPERTIES)
    assert api["paths"].keys() == DEFINITION["paths"].keys()
    assert api["definitions"] == DEFINITION["definitions"]
    assert "securityDefinitions" not in api and "security" not in api
    assert props["properties"]["connectionParameters"] == {}
    assert props["properties"]["scriptOperations"] == ["InvokeAgent"]
    assert "ExecuteAsync" in MOCK_SCRIPT.read_text(encoding="utf-8")


def test_connector_title_rules_from_pac() -> None:
    # pac connector create rejected a 31-character title and one with parentheses.
    with pytest.raises(ConnectorError):
        check_title({"info": {"title": "Foundry Agent Gateway (6B mock)"}})
    with pytest.raises(ConnectorError):
        check_title({"info": {"title": "Foundry Agent Gateway (6B)"}})
    check_title({"info": {"title": "Foundry Gateway 6B Mock"}})
