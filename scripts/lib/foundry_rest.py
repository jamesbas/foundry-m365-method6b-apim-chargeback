"""Tokens and HTTPS calls for the data-plane scripts (20-ensure-agent.py, 25-smoke-gateway.py).

Standard library only, so the scripts run on the jump box without a virtual environment. Tokens
come from DefaultAzureCredential when azure-identity is installed (managed identity excluded: the
jump box VM's identity has no Foundry roles, so an operator's `az login` must win), otherwise from
`az account get-access-token`. A token acquired elsewhere can be passed in an environment variable
(for example a protected run command parameter on the jump box, or a self-hosted runner secret).
Tokens are never printed, logged or written to disk.
"""

from __future__ import annotations

import json
import os
import shutil
import ssl
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

FOUNDRY_SCOPE = "https://ai.azure.com/.default"
NOT_IN_VNET = "Run this from inside the VNet (jump box, VPN or ExpressRoute)"


def owner_tag(env_name: str) -> str:
    """The createdBy metadata 20-ensure-agent.py puts on agents it creates."""
    return f"foundry-m365-method6b:{env_name}"


def created_by_env(agent: Any, env_name: str) -> bool:
    """True if the agent's latest version carries this environment's createdBy metadata
    (GET /agents/{name}: versions.latest is an AgentVersionObject with metadata)."""
    if not isinstance(agent, dict):
        return False
    latest = (agent.get("versions") or {}).get("latest") or {}
    return (latest.get("metadata") or {}).get("createdBy") == owner_tag(env_name)


class TokenError(RuntimeError):
    """No token could be acquired for the scope."""


def get_token(scope: str, env_var: str | None = None) -> str:
    """A token for scope: env_var if it's set, else DefaultAzureCredential, else the Azure CLI."""
    if env_var and os.environ.get(env_var):
        return os.environ[env_var].strip()
    try:
        from azure.identity import DefaultAzureCredential  # type: ignore[import-not-found]
    except ImportError:
        DefaultAzureCredential = None
    if DefaultAzureCredential is not None:
        try:
            credential = DefaultAzureCredential(
                exclude_managed_identity_credential=True
            )
            return str(credential.get_token(scope).token)
        except Exception as exc:  # noqa: BLE001 - azure-identity raises several types
            raise TokenError(
                f"DefaultAzureCredential couldn't get a token for {scope}: {type(exc).__name__}."
            ) from None
    az = shutil.which("az")
    if az is None:
        raise TokenError(
            "Neither azure-identity nor the Azure CLI is available. Install one and sign in."
        )
    result = subprocess.run(
        [
            az,
            "account",
            "get-access-token",
            "--scope",
            scope,
            "--query",
            "accessToken",
            "--output",
            "tsv",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0 or not result.stdout.strip():
        raise TokenError(
            f"az couldn't get a token for {scope}: {result.stderr.strip()[:300]}"
        )
    return result.stdout.strip()


@dataclass
class HttpResult:
    status: int
    body: str
    headers: dict[str, str]

    def json(self) -> Any:
        return json.loads(self.body or "null")


def request(
    method: str,
    url: str,
    token: str | None = None,
    body: Any | None = None,
    timeout: float = 120.0,
) -> HttpResult:
    """One HTTPS call. Raises OSError (including URLError and timeouts) when it can't connect."""
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(
            req, timeout=timeout, context=ssl.create_default_context()
        ) as resp:
            return HttpResult(
                resp.status, resp.read().decode("utf-8", "replace"), dict(resp.headers)
            )
    except urllib.error.HTTPError as exc:
        return HttpResult(
            exc.code, exc.read().decode("utf-8", "replace"), dict(exc.headers or {})
        )


def check_reachable(url: str, token: str) -> None:
    """Exit with the VNet message unless url answers from here (a private endpoint or gateway)."""
    try:
        result = request("GET", url, token, timeout=20)
    except (TimeoutError, OSError) as exc:
        raise SystemExit(
            f"{NOT_IN_VNET}. Couldn't connect to {url.split('?')[0]}: {type(exc).__name__}."
        ) from None
    if result.status == 403 and "public access is disabled" in result.body.lower():
        raise SystemExit(f"{NOT_IN_VNET}. The endpoint is private.")
