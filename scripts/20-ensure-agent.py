"""Reuse the target Foundry agent, or create a prompt agent on a reused model deployment
(BUILD-SPEC 4.2 and M5).

Run from inside the VNet (jump box, VPN or ExpressRoute): the project endpoint is private.

    python scripts/20-ensure-agent.py                         # reads azd (laptop on VPN)
    python3 scripts/20-ensure-agent.py --endpoint <FOUNDRY_PROJECT_ENDPOINT> [--agent NAME] [--model DEPLOYMENT]

Decision, in order:
1. --agent or TARGET_AGENT_NAME: reuse it if it's a prompt agent; stop if it's another kind;
   create a prompt agent with that name if it doesn't exist.
2. Otherwise exactly one prompt agent in the project: reuse it. More than one: stop and ask for
   --agent. None: create <namePrefix>-6b-agent.
A created agent uses --model, TARGET_AGENT_MODEL or the first reused model deployment, and carries
metadata createdBy = foundry-m365-method6b:<env> so teardown can find it.

Token: FOUNDRY_ACCESS_TOKEN if set, else DefaultAzureCredential or the Azure CLI.
Then sets TARGET_AGENT_NAME and TARGET_AGENT_CREATED (true only when the agent carries this
environment's createdBy metadata) in the azd environment when azd is available, or prints the
commands to run on the laptop.
REST: Microsoft Foundry aiproject v1 (Agents - get, list; POST /agents/{name}/versions creates an
agent with its first version).
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import urllib.parse
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.lib.foundry_rest import (
    FOUNDRY_SCOPE,
    TokenError,
    check_reachable,
    created_by_env,
    get_token,
    owner_tag,
    request,
)

API = "api-version=v1"
INSTRUCTIONS = (
    "You are a demo assistant for the Method 6B chargeback demo. Answer briefly and say when you "
    "aren't sure."
)


def agent_kind(agent: dict[str, Any]) -> str:
    latest = (agent.get("versions") or {}).get("latest") or {}
    return str((latest.get("definition") or {}).get("kind") or "")


def choose(
    agents: list[dict[str, Any]], wanted: str, default_name: str, has_more: bool = False
) -> tuple[str, str]:
    """(action, name): action is reuse, create or a stop message.

    With a name, agents is the result of GET /agents/{name} ([] for 404), never a list page: an
    agent on a later page would otherwise look missing and get a new version written over it.
    """
    if wanted:
        hit = next(
            (a for a in agents if str(a.get("name", "")).lower() == wanted.lower()),
            None,
        )
        if hit is None:
            return "create", wanted.lower()
        if agent_kind(hit) != "prompt":
            return (
                f"Agent '{wanted}' is a {agent_kind(hit) or 'unknown'} agent; the gateway fronts a prompt agent.",
                wanted,
            )
        return "reuse", str(hit["name"])
    if has_more:
        return (
            "The project has more agents than one page. Pass --agent or set TARGET_AGENT_NAME.",
            "",
        )
    prompts = sorted(str(a["name"]) for a in agents if agent_kind(a) == "prompt")
    if len(prompts) > 1:
        return (
            f"{len(prompts)} prompt agents ({', '.join(prompts)}). Pass --agent or set TARGET_AGENT_NAME.",
            "",
        )
    if prompts:
        return "reuse", prompts[0]
    return "create", default_name


def first_model(values: dict[str, str]) -> str:
    try:
        parsed = json.loads(values.get("REQUIRED_MODEL_DEPLOYMENTS") or "[]")
    except json.JSONDecodeError:
        return ""
    for item in parsed if isinstance(parsed, list) else []:
        name = item.get("name") if isinstance(item, dict) else item
        if name:
            return str(name)
    return ""


def azd_values(environment: str | None) -> dict[str, str]:
    if shutil.which("azd") is None:
        return {}
    from scripts.lib.azd_env import AzdEnvError, get_azd_env

    try:
        return get_azd_env(environment)
    except AzdEnvError:
        return {}


def record(
    values: dict[str, str], updates: dict[str, str], environment: str | None
) -> None:
    azd = shutil.which("azd")
    if not values or azd is None:
        print("On the laptop, run:")
        for k, v in updates.items():
            print(f"  azd env set {k} {v}")
        return
    for k, v in updates.items():
        if values.get(k) == v:
            continue
        args = [azd, "env", "set", k, v] + (
            ["--environment", environment] if environment else []
        )
        subprocess.run(args, check=True, capture_output=True)
        print(f"azd env: {k} = {v}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Reuse or create the target Foundry agent."
    )
    parser.add_argument(
        "--endpoint",
        help="Foundry project endpoint. Default: FOUNDRY_PROJECT_ENDPOINT from azd",
    )
    parser.add_argument(
        "--agent", help="Agent name. Default: TARGET_AGENT_NAME from azd"
    )
    parser.add_argument("--model", help="Model deployment for a created agent")
    parser.add_argument("--name-prefix", help="Default: NAME_PREFIX from azd, or fm6b")
    parser.add_argument("--environment", help="azd environment")
    args = parser.parse_args(argv)

    values = azd_values(args.environment)
    endpoint = (args.endpoint or values.get("FOUNDRY_PROJECT_ENDPOINT") or "").rstrip(
        "/"
    )
    if not endpoint:
        parser.error(
            "No project endpoint. Pass --endpoint or run scripts/01-discover.ps1."
        )
    wanted = args.agent or values.get("TARGET_AGENT_NAME") or ""
    prefix = args.name_prefix or values.get("NAME_PREFIX") or "fm6b"
    # The agent's createdBy metadata names the environment, so teardown deletes only its own agent.
    env_name = values.get("AZURE_ENV_NAME") or args.environment or ""

    try:
        token = get_token(FOUNDRY_SCOPE, "FOUNDRY_ACCESS_TOKEN")
    except TokenError as exc:
        raise SystemExit(str(exc)) from None
    check_reachable(f"{endpoint}/agents?{API}&limit=1", token)
    has_more = False
    if wanted:
        quoted_wanted = urllib.parse.quote(wanted.lower(), safe="")
        found = request("GET", f"{endpoint}/agents/{quoted_wanted}?{API}", token)
        if found.status not in (200, 404):
            raise SystemExit(
                f"Reading agent {wanted} failed with HTTP {found.status}: {found.body[:300]}"
            )
        agents = [found.json()] if found.status == 200 else []
    else:
        listing = request("GET", f"{endpoint}/agents?{API}&limit=100", token)
        if listing.status != 200:
            raise SystemExit(
                f"Listing agents failed with HTTP {listing.status}: {listing.body[:300]}"
            )
        page = listing.json() or {}
        agents = list(page.get("data") or [])
        has_more = bool(page.get("has_more"))

    action, name = choose(agents, wanted, f"{prefix}-6b-agent", has_more)
    updates: dict[str, str] = {}
    if action == "reuse":
        print(f"Reused: prompt agent {name}.")
        updates["TARGET_AGENT_NAME"] = name
        # Teardown deletes the agent only if this environment created it.
        if env_name:
            agent = next(
                (a for a in agents if str(a.get("name", "")).lower() == name.lower()),
                None,
            )
            updates["TARGET_AGENT_CREATED"] = (
                "true" if created_by_env(agent, env_name) else "false"
            )
    elif action == "create":
        if not env_name:
            parser.error(
                "No azd environment name for the agent's createdBy metadata. Pass --environment <azd environment>."
            )
        model = args.model or values.get("TARGET_AGENT_MODEL") or first_model(values)
        if not model:
            parser.error("No model deployment for the new agent. Pass --model.")
        body = {
            "definition": {
                "kind": "prompt",
                "model": model,
                "instructions": INSTRUCTIONS,
            },
            "description": "Method 6B demo agent behind the private APIM gateway.",
            "metadata": {"createdBy": owner_tag(env_name)},
        }
        quoted = urllib.parse.quote(name, safe="")
        created = request(
            "POST", f"{endpoint}/agents/{quoted}/versions?{API}", token, body
        )
        if created.status not in (200, 201):
            raise SystemExit(
                f"Creating agent {name} failed with HTTP {created.status}: {created.body[:500]}"
            )
        print(f"Created: prompt agent {name} on model deployment {model}.")
        updates.update(TARGET_AGENT_NAME=name, TARGET_AGENT_CREATED="true")
    else:
        raise SystemExit(action)
    record(values, updates, args.environment)
    return 0


if __name__ == "__main__":
    sys.exit(main())
