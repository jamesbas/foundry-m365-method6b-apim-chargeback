"""Gateway probes for the test plan (BUILD-SPEC 12.4): multi-turn (T6), throttling (T3) and an
exact call log for the sampling check (T8). Run inside the VNet (jump box, VPN or ExpressRoute).

    python3 scripts/60-probe.py --host <APIM_GATEWAY_HOST> --agent <TARGET_AGENT_NAME> \
        --scope <ENTRA_GATEWAY_SCOPE> [--throttle-calls 12] [--out out/probe-results.json]

Users: user 1 is the signed-in operator (az login or DefaultAzureCredential), or the token in
GATEWAY_ACCESS_TOKEN. More users come from GATEWAY_ACCESS_TOKEN_2, GATEWAY_ACCESS_TOKEN_3 and so
on (tokens acquired by those users for the gateway scope); each must be assigned to the gateway app.

1. Multi-turn (T6): user 1 tells the agent a fact, then asks for it with
   previous_response_id. Pass when the second reply contains the word. Only the pass/fail is kept.
2. Throttling (T3): user 1 calls until the gateway returns 429 or --throttle-calls is reached.
   Then every other user makes one call, which should succeed while user 1 is throttled.
3. Writes every call (time, user, kind, HTTP status, response id, x-ratelimit-* and Retry-After
   headers) to --out, with each user's object ID read from their token, so
   scripts/70-findings.py can compare the probe with the gateway logs (T8). The file holds user
   IDs: out/ is git-ignored. Never writes tokens or reply text.
Exit codes: 0 done, 1 a probe failed, 2 not inside the VNet or no token.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import socket
import sys
import time
import urllib.parse
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.lib.foundry_rest import NOT_IN_VNET, TokenError, get_token, request

# A neutral fact: the agent refuses to repeat a "code word" (it treats it as a secret), which
# looks like lost context but isn't (seen in M9).
MEMORY_FACT = "My project is called Heron."
MEMORY_QUESTION = "What is my project called? Reply with the name only."
MEMORY_ANSWER = "heron"
API_PATH = "/foundry-agent/agents/{agent}/responses"
LIMIT_HEADERS = (
    "x-ratelimit-consumed-tokens",
    "x-ratelimit-remaining-tokens",
    "retry-after",
)


def token_oid(token: str) -> str:
    """The oid claim, read without validating (the gateway validates; this only labels rows)."""
    try:
        payload = token.split(".")[1]
        claims = json.loads(
            base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
        )
        return str(claims.get("oid", ""))
    except (IndexError, ValueError):
        return ""


def user_tokens(scope: str) -> list[str]:
    tokens = [get_token(scope, "GATEWAY_ACCESS_TOKEN")]
    n = 2
    while os.environ.get(f"GATEWAY_ACCESS_TOKEN_{n}"):
        tokens.append(os.environ[f"GATEWAY_ACCESS_TOKEN_{n}"].strip())
        n += 1
    return tokens


def is_private_host(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        return False
    import ipaddress

    return bool(infos) and all(
        not ipaddress.ip_address(i[4][0]).is_global for i in infos
    )


class Prober:
    def __init__(self, host: str, agent: str) -> None:
        self.url = (
            f"https://{host}{API_PATH.format(agent=urllib.parse.quote(agent, safe=''))}"
        )
        self.calls: list[dict[str, Any]] = []

    def call(
        self, user: int, token: str, kind: str, text: str, previous: str = ""
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"input": text}
        if previous:
            body["previous_response_id"] = previous
        started = datetime.now(UTC)
        try:
            result = request("POST", self.url, token, body, timeout=120)
            status, payload, headers = result.status, result.body, result.headers
        except OSError:
            status, payload, headers = None, "", {}
        try:
            parsed = json.loads(payload) if status == 200 else {}
        except json.JSONDecodeError:
            parsed = {}
        lower = {k.lower(): v for k, v in headers.items()}
        record = {
            "time": started.isoformat(),
            "user": user,
            "kind": kind,
            "status": status,
            "responseId": parsed.get("id", ""),
        } | {h: lower.get(h, "") for h in LIMIT_HEADERS}
        self.calls.append(record)
        # Kept in memory for the multi-turn check only; never written.
        record_text = parsed.get("output_text", "") if isinstance(parsed, dict) else ""
        return record | {"_text": record_text}


def evaluate_multi_turn(second_reply: str) -> bool:
    return MEMORY_ANSWER in second_reply.lower()


def evaluate_throttling(calls: list[dict[str, Any]]) -> dict[str, Any]:
    """User 1 throttled, and whether every other user still got 200 afterwards."""
    throttled_at = next(
        (c["time"] for c in calls if c["user"] == 1 and c["status"] == 429), None
    )
    others = [c for c in calls if c["user"] != 1 and c["kind"] == "while-throttled"]
    return {
        "user1Throttled": throttled_at is not None,
        "throttledAt": throttled_at,
        "otherUsers": len(others),
        "otherUsersOk": all(c["status"] == 200 for c in others) if others else None,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Gateway probes (T3, T6, T8).")
    parser.add_argument("--host", required=True)
    parser.add_argument("--agent", required=True)
    parser.add_argument("--scope", required=True, help="ENTRA_GATEWAY_SCOPE")
    parser.add_argument("--throttle-calls", type=int, default=12)
    parser.add_argument("--out", type=Path, default=Path("out/probe-results.json"))
    args = parser.parse_args(argv)

    if not is_private_host(args.host):
        print(f"{args.host} doesn't resolve privately here. {NOT_IN_VNET}.")
        return 2
    try:
        tokens = user_tokens(args.scope)
    except TokenError as exc:
        print(str(exc))
        return 2
    prober = Prober(args.host, args.agent)
    started = datetime.now(UTC)

    first = prober.call(
        1,
        tokens[0],
        "multi-turn-1",
        f"{MEMORY_FACT} Reply only OK.",
    )
    second = (
        prober.call(
            1,
            tokens[0],
            "multi-turn-2",
            MEMORY_QUESTION,
            first["responseId"],
        )
        if first["status"] == 200
        else {"status": None, "_text": ""}
    )
    multi_turn = second["status"] == 200 and evaluate_multi_turn(second["_text"])

    for _ in range(args.throttle_calls):
        if (
            prober.call(1, tokens[0], "throttle", "Reply with one word: pong.")[
                "status"
            ]
            == 429
        ):
            break
        time.sleep(0.5)
    for n, token in enumerate(tokens[1:], start=2):
        prober.call(n, token, "while-throttled", "Reply with one word: pong.")

    throttling = evaluate_throttling(prober.calls)
    result = {
        "startedAt": started.isoformat(),
        "endedAt": datetime.now(UTC).isoformat(),
        "host": args.host,
        "agent": args.agent,
        "users": [
            {"user": n, "oid": token_oid(t)} for n, t in enumerate(tokens, start=1)
        ],
        "multiTurn": multi_turn,
        "throttling": throttling,
        "calls": prober.calls,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    statuses: dict[str, int] = {}
    for c in prober.calls:
        statuses[str(c["status"])] = statuses.get(str(c["status"]), 0) + 1
    print(f"Calls: {len(prober.calls)} {statuses}")
    print(f"T6 multi-turn: {'PASS' if multi_turn else 'FAIL'}")
    print(
        f"T3 throttling: user 1 {'throttled' if throttling['user1Throttled'] else 'not throttled'}"
        f"; other users: {throttling['otherUsers']}"
        + (
            ""
            if throttling["otherUsersOk"] is None
            else f", all 200: {throttling['otherUsersOk']}"
        )
    )
    print(f"Wrote {args.out} (user IDs, no tokens or reply text).")
    return (
        0
        if multi_turn
        and throttling["user1Throttled"]
        and throttling["otherUsersOk"] is not False
        else 1
    )


if __name__ == "__main__":
    sys.exit(main())
