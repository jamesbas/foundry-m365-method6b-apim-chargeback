"""Gateway smoke tests (BUILD-SPEC 12.3). Standard library only, so it runs on the jump box as is.

S1  Inside the VNet (jump box): the APIM gateway host resolves only to private addresses, and to
    the expected APIM address when known (APIM_PRIVATE_IP: an IP for path A, the private endpoint
    subnet for paths B and C). From the delegated subnets, use
    scripts/15-enterprise-policy.ps1 -Diagnose.
S2  Outside the VNet (laptop off VPN): the gateway doesn't answer from the internet. Pass when the
    host doesn't resolve publicly, the TCP connection fails, or HTTPS answers 403.
S3  Inside the VNet: a call with an operator's token for the gateway audience returns 200 and a
    Foundry response with an id.
S4  Inside the VNet: no token, a token for another audience (Azure Resource Manager) and an agent
    that isn't allowed return 401, 401 and 404.
S3 and S4 get tokens from GATEWAY_ACCESS_TOKEN and OTHER_AUDIENCE_ACCESS_TOKEN when set, else from
DefaultAzureCredential or the Azure CLI (az login on the jump box). In
gatewayAudience mode the operator must be assigned to the gateway app (scripts/05-entra-apps.ps1).

Usage:
  python scripts/25-smoke-gateway.py --tests S2                     # laptop, reads azd
  python3 scripts/25-smoke-gateway.py --tests S1 --host <gateway host> --expected <IP or CIDR>
  python3 scripts/25-smoke-gateway.py --tests S3,S4 --host <gateway host> --agent <TARGET_AGENT_NAME> \
      --scope <ENTRA_GATEWAY_SCOPE>

Exit codes: 0 every selected test passed, 1 a test failed, 2 a test can't run from this machine.
Never prints tokens or the agent's reply text.
"""

from __future__ import annotations

import argparse
import http.client
import ipaddress
import json
import socket
import ssl
import sys
import urllib.parse
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

NOT_IN_VNET = "Run this from inside the VNet (jump box, VPN or ExpressRoute)"
NOT_OUTSIDE = (
    "This machine resolves the gateway to a private address, so it's inside the VNet. "
    "Run S2 from outside it (for example a laptop off VPN)"
)
PASS, FAIL, CANNOT_RUN = "PASS", "FAIL", "CANNOT RUN"
API_PATH = "/foundry-agent/agents/{agent}/responses"
OTHER_AUDIENCE_SCOPE = "https://management.azure.com/.default"
NOT_ALLOWED_AGENT = "agent-not-on-the-allow-list"
PROBE_BODY = {"input": "Reply with one word: pong."}


@dataclass
class Outcome:
    test: str
    status: str
    detail: str


def resolve(host: str) -> list[str]:
    """Unique addresses for host:443, or [] if it doesn't resolve."""
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        return []
    return sorted({str(info[4][0]) for info in infos})


def is_private(address: str) -> bool:
    return not ipaddress.ip_address(address).is_global


def matches_expected(address: str, expected: str) -> bool:
    """expected is an IP (path A) or a CIDR (paths B and C)."""
    if "/" in expected:
        return ipaddress.ip_address(address) in ipaddress.ip_network(
            expected, strict=False
        )
    return ipaddress.ip_address(address) == ipaddress.ip_address(expected)


def evaluate_s1(host: str, addresses: list[str], expected: str | None) -> Outcome:
    if not addresses:
        return Outcome("S1", CANNOT_RUN, f"{host} doesn't resolve here. {NOT_IN_VNET}.")
    public = [a for a in addresses if not is_private(a)]
    if public:
        return Outcome(
            "S1",
            CANNOT_RUN,
            f"{host} resolves to public {', '.join(public)}. {NOT_IN_VNET}.",
        )
    if expected and not all(matches_expected(a, expected) for a in addresses):
        return Outcome(
            "S1",
            FAIL,
            f"{host} resolves to {', '.join(addresses)}, expected {expected}.",
        )
    return Outcome("S1", PASS, f"{host} resolves to private {', '.join(addresses)}.")


def evaluate_s2(
    host: str, addresses: list[str], connected: bool, http_status: int | None
) -> Outcome:
    if not addresses:
        return Outcome("S2", PASS, f"{host} doesn't resolve from the internet.")
    if any(is_private(a) for a in addresses):
        return Outcome("S2", CANNOT_RUN, f"{NOT_OUTSIDE}.")
    where = f"{host} ({', '.join(addresses)})"
    if not connected:
        return Outcome("S2", PASS, f"{where}: TCP 443 doesn't connect.")
    if http_status == 403:
        return Outcome(
            "S2", PASS, f"{where}: HTTPS answers 403 (public access disabled)."
        )
    return Outcome(
        "S2",
        FAIL,
        f"{where}: HTTPS answers {http_status if http_status is not None else 'without a status'} from the internet.",
    )


def evaluate_s3(
    status: int | None, body: str, headers: dict[str, str] | None = None
) -> Outcome:
    if status is None:
        return Outcome(
            "S3", CANNOT_RUN, f"Couldn't connect to the gateway. {NOT_IN_VNET}."
        )
    if status != 200:
        return Outcome("S3", FAIL, f"HTTP {status}: {body[:300]}")
    try:
        parsed = json.loads(body)
        response_id, text = parsed.get("id"), parsed.get("output_text")
    except (json.JSONDecodeError, AttributeError):
        response_id, text = None, None
    if not response_id:
        return Outcome("S3", FAIL, "HTTP 200 but the body has no response id.")
    if not isinstance(text, str):
        return Outcome("S3", FAIL, "HTTP 200 but the body has no output_text.")
    limits = {k.lower(): v for k, v in (headers or {}).items()}
    # llm-token-limit headers (V1: whether the policy counts tokens on this API).
    counted = ", ".join(
        f"{h} {limits[h]}"
        for h in ("x-ratelimit-consumed-tokens", "x-ratelimit-remaining-tokens")
        if h in limits
    )
    return Outcome(
        "S3",
        PASS,
        f"HTTP 200, response {response_id}. Token limit headers: {counted or 'none'}.",
    )


def evaluate_s4(statuses: dict[str, int | None]) -> Outcome:
    """statuses: no-token, other-audience and not-allowed-agent -> HTTP status (None: no connection)."""
    expected = {"no-token": 401, "other-audience": 401, "not-allowed-agent": 404}
    if any(s is None for s in statuses.values()):
        return Outcome(
            "S4", CANNOT_RUN, f"Couldn't connect to the gateway. {NOT_IN_VNET}."
        )
    got = ", ".join(f"{k} {statuses.get(k)}" for k in expected)
    if all(statuses.get(k) == v for k, v in expected.items()):
        return Outcome("S4", PASS, got)
    return Outcome("S4", FAIL, f"{got} (expected 401, 401, 404).")


def call_gateway(
    host: str, agent: str, token: str | None
) -> tuple[int | None, str, dict[str, str]]:
    from scripts.lib.foundry_rest import request

    url = f"https://{host}{API_PATH.format(agent=urllib.parse.quote(agent, safe=''))}"
    try:
        result = request("POST", url, token, PROBE_BODY, timeout=120)
    except OSError:
        return None, "", {}
    return result.status, result.body, result.headers


def run_s3_s4(host: str, agent: str, scope: str, tests: list[str]) -> list[Outcome]:
    from scripts.lib.foundry_rest import TokenError, get_token

    try:
        token = get_token(scope, "GATEWAY_ACCESS_TOKEN")
        other = (
            get_token(OTHER_AUDIENCE_SCOPE, "OTHER_AUDIENCE_ACCESS_TOKEN")
            if "S4" in tests
            else ""
        )
    except TokenError as exc:
        return [Outcome(t, FAIL, str(exc)) for t in tests]
    outcomes = []
    if "S3" in tests:
        outcomes.append(evaluate_s3(*call_gateway(host, agent, token)))
    if "S4" in tests:
        statuses = {
            "no-token": call_gateway(host, agent, None)[0],
            "other-audience": call_gateway(host, agent, other)[0],
            "not-allowed-agent": call_gateway(host, NOT_ALLOWED_AGENT, token)[0],
        }
        outcomes.append(evaluate_s4(statuses))
    return outcomes


def probe(host: str, timeout: float = 5.0) -> tuple[bool, int | None]:
    """(TCP 443 connected, HTTPS status of an anonymous GET /). Sends no credentials."""
    try:
        socket.create_connection((host, 443), timeout=timeout).close()
    except OSError:
        return False, None
    conn = http.client.HTTPSConnection(
        host, 443, timeout=timeout, context=ssl.create_default_context()
    )
    try:
        conn.request("GET", "/")
        return True, conn.getresponse().status
    except (OSError, http.client.HTTPException):
        return True, None
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Gateway smoke tests (BUILD-SPEC 12.3)."
    )
    parser.add_argument("--tests", default="S1", help="comma-separated: S1, S2, S3, S4")
    parser.add_argument(
        "--host", help="APIM gateway host. Default: APIM_GATEWAY_HOST from azd"
    )
    parser.add_argument(
        "--expected",
        help="expected private IP or CIDR. Default: APIM_PRIVATE_IP from azd",
    )
    parser.add_argument(
        "--agent", help="S3, S4: agent name. Default: TARGET_AGENT_NAME from azd"
    )
    parser.add_argument(
        "--scope",
        help="S3, S4: token scope. Default: ENTRA_GATEWAY_SCOPE from azd (gatewayAudience), "
        "or https://ai.azure.com/.default (userPassthrough)",
    )
    parser.add_argument("--environment", help="azd environment")
    args = parser.parse_args(argv)

    tests = [t.strip().upper() for t in args.tests.split(",") if t.strip()]
    unknown = [t for t in tests if t not in ("S1", "S2", "S3", "S4")]
    if unknown:
        parser.error(f"unknown tests: {', '.join(unknown)}")
    host, expected = args.host, args.expected
    agent, scope = args.agent or "", args.scope or ""
    needs_calls = any(t in tests for t in ("S3", "S4"))
    if not host or (needs_calls and not (agent and scope)):
        from scripts.lib.azd_env import AzdEnvError, get_azd_env

        try:
            values = get_azd_env(args.environment)
        except AzdEnvError as exc:
            parser.error(f"{exc} Pass --host, --expected, --agent and --scope instead.")
        host = host or values.get("APIM_GATEWAY_HOST", "")
        expected = expected or values.get("APIM_PRIVATE_IP") or None
        agent = agent or values.get("TARGET_AGENT_NAME", "")
        passthrough = values.get("GATEWAY_AUTH_MODE") == "userPassthrough"
        scope = scope or (
            "https://ai.azure.com/.default"
            if passthrough
            else values.get("ENTRA_GATEWAY_SCOPE", "")
        )
        if not host:
            parser.error(
                "APIM_GATEWAY_HOST isn't set. Run scripts/01-discover.ps1, or pass --host."
            )

    if needs_calls and not (agent and scope):
        parser.error(
            "S3 and S4 need --agent and --scope (TARGET_AGENT_NAME, ENTRA_GATEWAY_SCOPE)."
        )

    outcomes: list[Outcome] = []
    addresses = resolve(host)
    for test in tests:
        if test == "S1":
            outcomes.append(evaluate_s1(host, addresses, expected))
        elif test == "S2":
            connected, status = (
                (False, None)
                if not addresses or any(is_private(a) for a in addresses)
                else probe(host)
            )
            outcomes.append(evaluate_s2(host, addresses, connected, status))

    calls = [t for t in tests if t in ("S3", "S4")]
    if calls:
        if not addresses or not all(is_private(a) for a in addresses):
            outcomes += [
                Outcome(
                    t,
                    CANNOT_RUN,
                    f"{host} doesn't resolve privately here. {NOT_IN_VNET}.",
                )
                for t in calls
            ]
        else:
            outcomes += run_s3_s4(host, agent, scope, calls)

    for o in outcomes:
        print(f"{o.test} {o.status}: {o.detail}")
    if any(o.status == FAIL for o in outcomes):
        return 1
    return 2 if any(o.status == CANNOT_RUN for o in outcomes) else 0


if __name__ == "__main__":
    sys.exit(main())
