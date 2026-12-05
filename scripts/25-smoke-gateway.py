"""Gateway smoke tests (BUILD-SPEC 12.3). Standard library only, so it runs on the jump box as is.

S1  Inside the VNet (jump box): the APIM gateway host resolves only to private addresses, and to
    the expected APIM address when known (APIM_PRIVATE_IP: an IP for path A, the private endpoint
    subnet for paths B and C). From the delegated subnets, use
    scripts/15-enterprise-policy.ps1 -Diagnose.
S2  Outside the VNet (laptop off VPN): the gateway doesn't answer from the internet. Pass when the
    host doesn't resolve publicly, the TCP connection fails, or HTTPS answers 403.
S3, S4  Calls through the gateway with tokens: milestone M5.

Usage:
  python scripts/25-smoke-gateway.py --tests S2                     # laptop, reads azd
  python3 scripts/25-smoke-gateway.py --tests S1 --host <gateway host> --expected <IP or CIDR>

Exit codes: 0 every selected test passed, 1 a test failed, 2 a test can't run from this machine.
Never prints or sends tokens.
"""

from __future__ import annotations

import argparse
import http.client
import ipaddress
import socket
import ssl
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

NOT_IN_VNET = "Run this from inside the VNet (jump box, VPN or ExpressRoute)"
NOT_OUTSIDE = (
    "This machine resolves the gateway to a private address, so it's inside the VNet. "
    "Run S2 from outside it (for example a laptop off VPN)"
)
PASS, FAIL, CANNOT_RUN = "PASS", "FAIL", "CANNOT RUN"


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
    parser.add_argument(
        "--tests", default="S1", help="comma-separated: S1, S2 (S3 and S4 arrive in M5)"
    )
    parser.add_argument(
        "--host", help="APIM gateway host. Default: APIM_GATEWAY_HOST from azd"
    )
    parser.add_argument(
        "--expected",
        help="expected private IP or CIDR. Default: APIM_PRIVATE_IP from azd",
    )
    parser.add_argument("--environment", help="azd environment")
    args = parser.parse_args(argv)

    tests = [t.strip().upper() for t in args.tests.split(",") if t.strip()]
    unknown = [t for t in tests if t not in ("S1", "S2", "S3", "S4")]
    if unknown:
        parser.error(f"unknown tests: {', '.join(unknown)}")
    host, expected = args.host, args.expected
    if not host:
        from scripts.lib.azd_env import AzdEnvError, get_azd_env

        try:
            values = get_azd_env(args.environment)
        except AzdEnvError as exc:
            parser.error(f"{exc} Pass --host (and --expected) instead.")
        host = values.get("APIM_GATEWAY_HOST", "")
        expected = expected or values.get("APIM_PRIVATE_IP") or None
        if not host:
            parser.error(
                "APIM_GATEWAY_HOST isn't set. Run scripts/01-discover.ps1, or pass --host."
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
        else:
            outcomes.append(
                Outcome(
                    test,
                    CANNOT_RUN,
                    "Not implemented yet: milestone M5 (BUILD-SPEC 12.3).",
                )
            )

    for o in outcomes:
        print(f"{o.test} {o.status}: {o.detail}")
    if any(o.status == FAIL for o in outcomes):
        return 1
    return 2 if any(o.status == CANNOT_RUN for o in outcomes) else 0


if __name__ == "__main__":
    sys.exit(main())
