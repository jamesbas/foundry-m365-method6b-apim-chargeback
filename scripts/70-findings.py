"""Findings report: a result for every test (T1-T8) and validation item (V1-V10) of BUILD-SPEC
12.4 and 17, written to out/findings.md and out/findings.json.

Run from anywhere the workspace's query access allows (the laptop):
    python scripts/70-findings.py [--days 7] [--probe out/probe-results.json]
        [--diagnose out/v3-diagnose.json]

Gathers facts from the workspace (the fn6b_* functions and the LLM log), from Azure Resource
Manager (APIM API diagnostics, reuse ledger children, and the azd provision history of this
environment and the companion's, for V9) and, when given, from the probe output of
scripts/60-probe.py and the V3 result of scripts/15-enterprise-policy.ps1 -Diagnose (read only
when it was written for the same azd environment). evaluate() turns the facts into findings
with a status:
PASS, FAIL, PARTIAL, RECORDED (a measurement, not pass or fail), BLOCKED (a prerequisite is
missing), NOT RUN or N/A. The report shows counts and statuses, never user IDs or message text.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import subprocess
import sys
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.lib.azd_env import AzdEnvError, get_azd_env
from scripts.lib.law import QueryError, run_query

REPO_ROOT = Path(__file__).resolve().parents[1]
APIM_API_VERSION = "2024-10-01-preview"
TRACE_KEYS_ALLOWED = {
    "userOid",
    "agentName",
    "authMode",
    "responseId",
    "model",
    "inputTokens",
    "outputTokens",
    "remainingTokens",
}
NO_STUDIO = "Needs the Copilot Studio agent (M6), which needs a Power Platform environment in this subscription's tenant."

Json = dict[str, Any]


@dataclass
class Finding:
    id: str
    title: str
    status: str
    evidence: str


def evaluate(f: Json) -> list[Finding]:
    """Findings from gathered facts. Pure: no I/O, so it's unit-tested."""
    calls: Json = f.get("calls", {})
    ok_calls = int(calls.get("ok", 0))
    probe: Json | None = f.get("probe")
    studio_events = int(f.get("studioEvents", 0))
    rec: Json = f.get("reconciliation", {})
    out: list[Finding] = []

    def add(i: str, title: str, status: str, evidence: str) -> None:
        out.append(Finding(i, title, status, evidence))

    exact = int(calls.get("attributed", 0))
    # Copilot Studio traffic as the gateway saw it: calls from the delegated subnets. Counts only.
    studio: Json = f.get("studioCalls", {})
    studio_ok = int(studio.get("ok", 0))
    studio_users = int(studio.get("users", 0))
    studio_attributed = int(studio.get("attributed", 0))
    # foundry.call.* events including the test pane (fn6b_StudioEvents leaves the test pane out).
    studio_events_all = int(f.get("studioEventsAll", studio_events))
    has_studio = bool(studio_ok or studio_events_all)
    by_hand = "Which channel each call came from isn't in the logs; record what you saw in docs/demo-runbook.md."
    if studio_ok and studio_users >= 2:
        add(
            "T1",
            "Two Teams users attributed correctly",
            "NOT RUN",
            f"{studio_attributed} of {studio_ok} Copilot Studio calls from {studio_users} users carry the validated user's object ID; "
            "compare fn6b_GatewayCalls with the test users by hand (tests/test-plan.csv).",
        )
    elif studio_ok:
        add(
            "T1",
            "Two Teams users attributed correctly",
            "PARTIAL",
            f"One user only: {studio_attributed} of {studio_ok} Copilot Studio calls carry the validated user's object ID. "
            "Needs a second test user. " + by_hand,
        )
    elif studio_events_all:
        add(
            "T1",
            "Two Teams users attributed correctly",
            "NOT RUN",
            "Copilot Studio events exist, but no successful call came from the delegated subnets "
            "(check PP_VNET1_PREFIX and PP_VNET2_PREFIX); compare fn6b_GatewayCalls with the test users by hand.",
        )
    else:
        add(
            "T1",
            "Two Teams users attributed correctly",
            "BLOCKED",
            f"{NO_STUDIO} Meanwhile {exact} of {ok_calls} successful gateway calls carry the validated user's object ID.",
        )
    add(
        "T2",
        "Microsoft 365 Copilot attribution and sign-in UX",
        "NOT RUN" if has_studio else "BLOCKED",
        f"Check by hand in Microsoft 365 Copilot. {by_hand}"
        if has_studio
        else NO_STUDIO,
    )

    if probe:
        t = probe.get("throttling", {})
        if t.get("user1Throttled") and t.get("otherUsersOk"):
            add(
                "T3",
                "One user throttled, another keeps working",
                "PASS",
                f"User 1 got 429 at {t.get('throttledAt')}; {t.get('otherUsers')} other user(s) got 200.",
            )
        elif t.get("user1Throttled") and t.get("otherUsersOk") is None:
            add(
                "T3",
                "One user throttled, another keeps working",
                "PARTIAL",
                f"User 1 got 429 at {t.get('throttledAt')}; no second user token was given (GATEWAY_ACCESS_TOKEN_2).",
            )
        elif not t.get("user1Throttled"):
            # Short replies can stay under the per-minute limit: inconclusive, not a failure.
            add(
                "T3",
                "One user throttled, another keeps working",
                "NOT RUN",
                f"User 1 never reached the limit in {len(probe.get('calls', []))} call(s). Rerun 60-probe.py "
                "with a higher --throttle-calls, or lower TOKENS_PER_MINUTE_PER_USER and reprovision.",
            )
        else:
            add(
                "T3", "One user throttled, another keeps working", "FAIL", json.dumps(t)
            )
    else:
        add(
            "T3",
            "One user throttled, another keeps working",
            "NOT RUN",
            f"Run scripts/60-probe.py. Gateway logs show {calls.get('throttled', 0)} throttled call(s).",
        )

    llm, trace = (
        int(f.get("tokenSources", {}).get("LlmLog", 0)),
        int(f.get("tokenSources", {}).get("Trace", 0)),
    )
    if ok_calls == 0:
        add(
            "T4",
            "Every gateway call joins a C3 row",
            "NOT RUN",
            "No successful calls in the window.",
        )
    elif llm == ok_calls:
        add(
            "T4",
            "Every gateway call joins a C3 row",
            "PASS",
            f"{llm} of {ok_calls} successful calls have an ApiManagementGatewayLlmLog row.",
        )
    elif llm + trace >= ok_calls:
        add(
            "T4",
            "Every gateway call joins a C3 row",
            "PASS",
            f"{llm} from the LLM log, {trace} from the outbound fallback trace, of {ok_calls}.",
        )
    else:
        add(
            "T4",
            "Every gateway call joins a C3 row",
            "FAIL",
            f"Only {llm + trace} of {ok_calls} successful calls have tokens.",
        )

    rec_text = ", ".join(f"{k} {v}" for k, v in sorted(rec.items())) or "no rows"
    add(
        "T5",
        "Gateway vs Foundry tokens for a tool-using agent",
        "RECORDED" if rec else "NOT RUN",
        f"fn6b_Reconciliation: {rec_text}. Whether these responses used a tool isn't in the logs; ask a question that needs the agent's tool and rerun.",
    )
    if probe:
        add(
            "T6",
            "Multi-turn keeps context (previous_response_id)",
            "PASS" if probe.get("multiTurn") else "FAIL",
            "60-probe.py asked in the second turn for a fact given in the first (previous_response_id).",
        )
    else:
        add(
            "T6",
            "Multi-turn keeps context (previous_response_id)",
            "NOT RUN",
            "Run scripts/60-probe.py.",
        )

    privacy = f.get("privacy", {})
    leaks = (
        int(privacy.get("llmMessages", 0))
        + int(privacy.get("studioText", 0))
        + int(privacy.get("gatewayBodies", 0))
        + len(privacy.get("unexpectedTraceKeys", []))
    )
    add(
        "T7",
        "No message text in the logs",
        "PASS" if leaks == 0 else "FAIL",
        f"LLM log rows with messages: {privacy.get('llmMessages', 0)}; Copilot Studio events with text: {privacy.get('studioText', 0)}; gateway log rows with a body: {privacy.get('gatewayBodies', 0)}; unexpected trace keys: {privacy.get('unexpectedTraceKeys', [])}.",
    )

    if probe and f.get("probeLogged") is not None:
        made, logged = len(probe.get("calls", [])), int(f["probeLogged"])
        add(
            "T8",
            "Gateway rows equal the probe's calls",
            "PASS" if made == logged else "FAIL",
            f"Probe made {made} calls; ApiManagementGatewayLogs has {logged} for the probe users in its window.",
        )
    else:
        add(
            "T8",
            "Gateway rows equal the probe's calls",
            "NOT RUN",
            "Run scripts/60-probe.py, wait 15 minutes, then rerun with --probe.",
        )

    remaining = int(f.get("remainingTokensRows", 0))
    if llm and (remaining or calls.get("throttled")):
        add(
            "V1",
            "LLM logs and llm-token-limit on the agent endpoint",
            "PASS",
            f"HTTP API (no ARM LLM API type): {llm} LLM log rows; token limit active ({remaining} calls with remaining tokens, {calls.get('throttled', 0)} throttled).",
        )
    elif llm:
        add(
            "V1",
            "LLM logs and llm-token-limit on the agent endpoint",
            "PARTIAL",
            f"{llm} LLM log rows; no evidence of the token limit yet (run 60-probe.py).",
        )
    else:
        add(
            "V1",
            "LLM logs and llm-token-limit on the agent endpoint",
            "NOT RUN",
            "No calls with tokens in the window.",
        )
    if rec:
        status = "PASS" if set(rec) == {"Match"} else "RECORDED"
        add(
            "V2",
            "Agent usage covers every model call",
            status,
            f"fn6b_Reconciliation: {rec_text}.",
        )
    else:
        add(
            "V2",
            "Agent usage covers every model call",
            "NOT RUN",
            "No reconciled calls in the window.",
        )
    diagnose: Json | None = f.get("diagnose")
    if f.get("policyLinked") and diagnose:
        regions = ", ".join(
            f"{c.get('region')} DNS {'ok' if c.get('dns') else 'FAIL'} "
            f"({'/'.join(str(ip) for ip in c.get('resolvedTo') or [] if ip) or 'none'}), "
            f"TCP 443 {'ok' if c.get('tcp443') else 'FAIL'}"
            for c in diagnose.get("checks", [])
        )
        add(
            "V3",
            "APIM resolves and connects from both delegated subnets",
            "PASS" if diagnose.get("status") == "PASS" else "FAIL",
            f"15-enterprise-policy.ps1 -Diagnose at {diagnose.get('time')}: {regions}.",
        )
    elif f.get("policyLinked"):
        add(
            "V3",
            "APIM resolves and connects from both delegated subnets",
            "NOT RUN",
            "Run scripts/15-enterprise-policy.ps1 -Diagnose.",
        )
    else:
        add(
            "V3",
            "APIM resolves and connects from both delegated subnets",
            "BLOCKED",
            "The enterprise policy isn't linked to a Power Platform environment. Jump box check S1 passes.",
        )
    add(
        "V4",
        "Connector sign-in UX in Teams vs Microsoft 365 Copilot",
        "NOT RUN" if has_studio else "BLOCKED",
        f"Observed by hand, not from logs. {by_hand}" if has_studio else NO_STUDIO,
    )
    sampling = f.get("sampling", {})
    body_bytes: dict[str, int] = f.get("bodyBytes", {})
    if (
        sampling
        and all(v == 100 for v in sampling.values())
        and not any(body_bytes.values())
    ):
        status = (
            "PASS"
            if f.get("probeLogged") is not None
            and probe
            and len(probe.get("calls", [])) == int(f["probeLogged"])
            else "PARTIAL"
        )
        add(
            "V5",
            "100% sampling; nothing drops chargeback rows; trace readers agreed",
            status,
            f"API diagnostics sampling {sampling}; body bytes {body_bytes or 'not found'}. Who may read traces: operators and FinOps (Q4), applied by workspace access, not checked here.",
        )
    else:
        add(
            "V5",
            "100% sampling; nothing drops chargeback rows; trace readers agreed",
            "FAIL",
            f"API diagnostics sampling: {sampling or 'not found'}; body bytes (must be 0): {body_bytes or 'not found'}.",
        )
    passthrough: Json = f.get("passthroughCalls", {})
    if passthrough.get("ok"):
        add(
            "V6",
            "userPassthrough end to end",
            "PARTIAL",
            f"{passthrough['ok']} of {passthrough.get('total', 0)} userPassthrough call(s) returned 200 with a user's "
            "https://ai.azure.com token and Foundry Agent Consumer granted to the test user group. "
            f"Not tested: a Copilot Studio connector token. {NO_STUDIO}",
        )
    else:
        add(
            "V6",
            "userPassthrough end to end",
            "NOT RUN" if f.get("authMode") == "gatewayAudience" else "BLOCKED",
            "This environment uses gatewayAudience (Q1)."
            if f.get("authMode") == "gatewayAudience"
            else f"This environment uses {f.get('authMode')}. {NO_STUDIO}",
        )

    def appi_text(a: Json) -> str:
        auth = {True: "disabled", False: "enabled"}.get(
            a.get("disableLocalAuth"), "unknown"
        )
        return f"local auth {auth}, public ingestion {a.get('ingestion') or 'unknown'}"

    configured: Json = f.get("appInsights", {})
    # The Application Insights resources the foundry.call.* events actually landed in (_ResourceId).
    targets: list[Json] = f.get("studioTelemetry", [])
    if studio_events_all:
        private = bool(targets) and all(
            t.get("disableLocalAuth") is True and t.get("ingestion") == "Disabled"
            for t in targets
        )
        where = "; ".join(
            f"{t.get('name', '?')}: {t.get('n', 0)} event(s), {appi_text(t)}"
            for t in targets
        )
        add(
            "V7",
            "Copilot Studio telemetry to private, Entra-only Application Insights",
            "PASS" if private else "PARTIAL",
            f"{studio_events_all} foundry.call.* event(s) in AppEvents ({where or 'resource unknown'})."
            + (
                ""
                if private
                else " They reach an Application Insights that isn't private and Entra-only: record it as the Section 7.8 exception (Q3)."
            ),
        )
    elif studio_ok:
        add(
            "V7",
            "Copilot Studio telemetry to private, Entra-only Application Insights",
            "FAIL",
            f"{studio_ok} Copilot Studio call(s) reached the gateway, but no foundry.call.* events reached AppEvents. "
            f"Application Insights: {appi_text(configured)}. "
            "Calls made before the connection string was set don't count; if unsure, make a new Ask Foundry call and rerun. "
            "Expected in this repo: C1 is dropped (Q3) rather than relaxing Application Insights (Section 7.8 step 2); "
            "chargeback uses the gateway's validated user.",
        )
    else:
        add(
            "V7",
            "Copilot Studio telemetry to private, Entra-only Application Insights",
            "BLOCKED",
            NO_STUDIO,
        )
    add(
        "V8",
        "No consumer of the reused APIM's public endpoint",
        "N/A" if f.get("apimPath") == "A" else "NOT RUN",
        f"APIM path {f.get('apimPath')}: path A is already private; the consumer check is for path B.",
    )
    children: Json = f.get("ledgerChildren", {})
    times: Json = f.get("provisionTimes", {})
    companion_after = bool(
        times.get("this")
        and times.get("companion")
        and times["companion"] > times["this"]
    )
    if children.get("checked"):
        missing = children.get("missing", [])
        exist = f"{children['checked'] - len(missing)} of {children['checked']} Azure children in the ledger exist now"
        if missing:
            add(
                "V9",
                "Companion re-provision keeps this repo's children",
                "FAIL",
                f"{exist}; missing: {missing}. Rerun this repo's azd provision after the companion's.",
            )
        elif companion_after:
            add(
                "V9",
                "Companion re-provision keeps this repo's children",
                "PASS",
                f"{exist}, after the companion's azd provision at {times['companion']} (this repo's last: {times['this']}).",
            )
        else:
            add(
                "V9",
                "Companion re-provision keeps this repo's children",
                "PARTIAL",
                f"{exist}. Rerun after the companion's next azd provision.",
            )
    else:
        add(
            "V9",
            "Companion re-provision keeps this repo's children",
            "NOT RUN",
            "No ledger children to check.",
        )
    ips: list[str] = f.get("callerIps", [])
    pp = [
        ip for ip in ips if any(_in(ip, net) for net in f.get("delegatedPrefixes", []))
    ]
    if pp:
        add(
            "V10",
            "Connector calls come from a delegated subnet",
            "PASS",
            f"Caller IPs in delegated subnets: {sorted(set(pp))}.",
        )
    else:
        add(
            "V10",
            "Connector calls come from a delegated subnet",
            "BLOCKED",
            f"No Power Platform traffic yet. Caller IPs seen: {sorted(set(ips))} (the jump box).",
        )
    return out


def _in(ip: str, net: str) -> bool:
    try:
        return ipaddress.ip_address(ip) in ipaddress.ip_network(net, strict=False)
    except ValueError:
        return False


def render(findings: list[Finding], window: str) -> str:
    counts: dict[str, int] = {}
    for x in findings:
        counts[x.status] = counts.get(x.status, 0) + 1
    lines = [
        "# Method 6B findings",
        "",
        f"Generated {datetime.now(UTC):%Y-%m-%d %H:%M} UTC by scripts/70-findings.py, window {window}.",
        "Statuses: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())) + ".",
        "",
        "| Item | What | Status | Evidence |",
        "|---|---|---|---|",
    ]
    lines += [
        f"| {x.id} | {x.title} | {x.status} | {x.evidence.replace('|', '/')} |"
        for x in findings
    ]
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------------------ gathering
def az_json(args: list[str]) -> Any:
    r = subprocess.run(
        ["az", *args, "--output", "json", "--only-show-errors"],
        capture_output=True,
        text=True,
        check=False,
        shell=sys.platform == "win32",
    )
    return json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else None


# Extension resources that `az resource show --ids` can't resolve without an API version. Same
# versions as modules/rbac.bicep and modules/apim-logging.bicep.
EXTENSION_API_VERSIONS = {
    "microsoft.authorization/roleassignments": "2022-04-01",
    "microsoft.insights/diagnosticsettings": "2021-05-01-preview",
}


def extension_api_version(resource_id: str) -> str | None:
    """The API version for an extension resource ID (its last provider type), else None."""
    parts = resource_id.lower().rsplit("/providers/", 1)
    if len(parts) != 2:
        return None
    segments = parts[1].split("/")
    return EXTENSION_API_VERSIONS.get("/".join(segments[:2]))


def arm_exists(resource_id: str) -> bool:
    version = extension_api_version(resource_id)
    if version:
        url = f"https://management.azure.com{resource_id}?api-version={version}"
        return (
            az_json(["rest", "--method", "get", "--url", url, "--query", "id"])
            is not None
        )
    return (
        az_json(["resource", "show", "--ids", resource_id, "--query", "id"]) is not None
    )


def gather(values: dict[str, str], days: int, probe: Json | None) -> Json:
    ws = values.get("LOG_ANALYTICS_WORKSPACE_CUSTOMER_ID", "")
    rng = f"ago({days}d), now()"

    def q(query: str) -> list[Json]:
        return run_query(ws, query)

    facts: Json = {
        "apimPath": values.get("APIM_PATH", ""),
        "authMode": values.get("GATEWAY_AUTH_MODE", "gatewayAudience"),
        "probe": probe,
    }
    c = q(
        f"fn6b_GatewayCalls({rng}) | summarize ok = countif(ResponseCode == 200), attributed = countif(ResponseCode == 200 and isnotempty(UserOid)), throttled = countif(IsThrottled), remaining = countif(isnotnull(RemainingTokens))"
    )[0]
    facts["calls"] = c
    facts["remainingTokensRows"] = c.get("remaining", 0)
    facts["tokenSources"] = {
        r["TokenSource"]: r["n"]
        for r in q(
            f"fn6b_Usage({rng}) | where ResponseCode == 200 and isnotempty(TokenSource) | summarize n = count() by TokenSource"
        )
    }
    facts["reconciliation"] = {
        r["Status"]: r["n"]
        for r in q(f"fn6b_Reconciliation({rng}) | summarize n = count() by Status")
    }
    facts["studioEvents"] = q(f"fn6b_StudioEvents({rng}) | count")[0]["Count"]
    keys = q(
        f"ApiManagementGatewayLogs | where TimeGenerated > ago({days}d) and ApiId == 'foundry-agent' | mv-expand t = todynamic(tostring(TraceRecords)) | mv-expand k = bag_keys(t.metadata) | extend Key = tostring(k) | where isnotempty(Key) | distinct Key"
    )
    facts["privacy"] = {
        "llmMessages": q(
            f"ApiManagementGatewayLlmLog | where TimeGenerated > ago({days}d) | where strlen(tostring(RequestMessages)) > 2 or strlen(tostring(ResponseMessages)) > 2 | count"
        )[0]["Count"],
        "studioText": q(
            f"AppEvents | where TimeGenerated > ago({days}d) and Name startswith 'foundry.call.' | where isnotempty(Properties.text) or isnotempty(Properties.message) | count"
        )[0]["Count"],
        "gatewayBodies": q(
            f"ApiManagementGatewayLogs | where TimeGenerated > ago({days}d) and ApiId == 'foundry-agent' | where isnotempty(RequestBody) or isnotempty(ResponseBody) or isnotempty(BackendRequestBody) or isnotempty(BackendResponseBody) | count"
        )[0]["Count"],
        "unexpectedTraceKeys": sorted({r["Key"] for r in keys} - TRACE_KEYS_ALLOWED),
    }
    pt = q(
        f"ApiManagementGatewayLogs | where TimeGenerated > ago({days}d) and ApiId == 'foundry-agent'"
        " | mv-apply t = todynamic(tostring(TraceRecords)) on (where tostring(t.message) == 'gateway-call'"
        " | summarize mode = take_any(tostring(t.metadata.authMode)))"
        " | where mode == 'userPassthrough' | summarize ok = countif(toint(ResponseCode) == 200), total = count()"
    )
    facts["passthroughCalls"] = pt[0] if pt else {}
    facts["callerIps"] = [
        r["CallerIpAddress"]
        for r in q(f"fn6b_GatewayCalls({rng}) | distinct CallerIpAddress")
        if r["CallerIpAddress"]
    ]
    facts["delegatedPrefixes"] = [
        values.get("PP_VNET1_PREFIX", "10.251.0.0/24"),
        values.get("PP_VNET2_PREFIX", "10.252.0.0/24"),
    ]
    in_subnets = " or ".join(
        f"ipv4_is_in_range(CallerIpAddress, '{p}')" for p in facts["delegatedPrefixes"]
    )
    facts["studioCalls"] = q(
        f"fn6b_GatewayCalls({rng}) | where {in_subnets}"
        " | summarize ok = countif(ResponseCode == 200), attributed = countif(ResponseCode == 200 and isnotempty(UserOid)), users = dcountif(UserOid, isnotempty(UserOid))"
    )[0]

    def appi_props(resource_id: str) -> Json:
        if not resource_id:
            return {}
        return (
            az_json(
                [
                    "resource",
                    "show",
                    "--ids",
                    resource_id,
                    "--query",
                    "properties.{disableLocalAuth: DisableLocalAuth, ingestion: publicNetworkAccessForIngestion}",
                ]
            )
            or {}
        )

    facts["appInsights"] = appi_props(values.get("APPLICATIONINSIGHTS_ID", ""))
    targets = q(
        f"AppEvents | where TimeGenerated > ago({days}d) and Name startswith 'foundry.call.'"
        " | summarize n = count() by _ResourceId"
    )
    facts["studioEventsAll"] = sum(int(t["n"]) for t in targets)
    facts["studioTelemetry"] = [
        {
            "name": str(t["_ResourceId"]).rstrip("/").split("/")[-1],
            "n": int(t["n"]),
            **appi_props(str(t["_ResourceId"])),
        }
        for t in targets
    ]
    if probe:
        oids = [u["oid"] for u in probe.get("users", []) if u.get("oid")]
        oid_list = ", ".join(f"'{o}'" for o in oids)
        # The gateway-call trace is written before llm-token-limit, so the probe's 429s carry the user.
        facts["probeLogged"] = q(
            f"fn6b_GatewayCalls(datetime({probe['startedAt']}) - 1m, datetime({probe['endedAt']}) + 1m)"
            f" | where UserOid in ({oid_list}) | count"
        )[0]["Count"]

    apim_id = values.get("APIM_ID", "")
    facts["sampling"] = {}
    facts["bodyBytes"] = {}
    for d in ("applicationinsights", "azuremonitor"):
        diag = az_json(
            [
                "rest",
                "--method",
                "get",
                "--url",
                f"https://management.azure.com{apim_id}/apis/foundry-agent/diagnostics/{d}?api-version={APIM_API_VERSION}",
            ]
        )
        if diag:
            props = diag["properties"]
            facts["sampling"][d] = int(props.get("sampling", {}).get("percentage", 0))
            facts["bodyBytes"][d] = max(
                int(
                    (props.get(side) or {}).get(msg, {}).get("body", {}).get("bytes")
                    or 0
                )
                for side in ("frontend", "backend")
                for msg in ("request", "response")
            )
    ledger_path = (
        REPO_ROOT / ".azure" / values.get("AZURE_ENV_NAME", "") / "reuse-ledger.json"
    )
    children = (
        json.loads(ledger_path.read_text(encoding="utf-8")).get("children", [])
        if ledger_path.exists()
        else []
    )
    facts["policyLinked"] = any(
        ch.get("type") == "powerPlatformPolicyLink" for ch in children
    )
    arm = [
        ch["childId"]
        for ch in children
        if str(ch.get("childId", "")).startswith("/subscriptions/")
    ]
    missing = []
    for child in arm:
        if not arm_exists(child):
            missing.append(child.split("/")[-1])
    facts["ledgerChildren"] = {"checked": len(arm), "missing": missing}
    rg = values.get("AZURE_RESOURCE_GROUP", "")
    facts["provisionTimes"] = {
        "this": latest_provision(rg, values.get("AZURE_ENV_NAME", "")),
        "companion": latest_provision(
            values.get("COMPANION_RESOURCE_GROUP") or rg,
            values.get("COMPANION_ENV_NAME", ""),
        ),
    }
    return facts


def latest_provision(resource_group: str, env_name: str) -> str | None:
    """UTC ISO time of the last successful azd provision of env_name in the resource group.

    azd tags its resource group deployments with azd-env-name.
    """
    if not (resource_group and env_name):
        return None
    deployments = (
        az_json(["deployment", "group", "list", "--resource-group", resource_group])
        or []
    )
    times = [
        datetime.fromisoformat(d["properties"]["timestamp"]).astimezone(UTC)
        for d in deployments
        if (d.get("tags") or {}).get("azd-env-name") == env_name
        and d.get("properties", {}).get("provisioningState") == "Succeeded"
    ]
    return max(times).isoformat() if times else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Write out/findings.md (T1-T8, V1-V10)."
    )
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument(
        "--probe", type=Path, help="out/probe-results.json from scripts/60-probe.py"
    )
    parser.add_argument(
        "--diagnose",
        type=Path,
        default=REPO_ROOT / "out" / "v3-diagnose.json",
        help="V3 result from scripts/15-enterprise-policy.ps1 -Diagnose (used if it exists)",
    )
    parser.add_argument("--environment")
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "out")
    args = parser.parse_args(argv)
    try:
        values = get_azd_env(args.environment)
    except AzdEnvError as exc:
        parser.error(str(exc))
    probe = json.loads(args.probe.read_text(encoding="utf-8")) if args.probe else None
    try:
        facts = gather(values, args.days, probe)
    except QueryError as exc:
        print(f"Query failed: {exc}", file=sys.stderr)
        return 1
    if args.diagnose.exists():
        diagnose = json.loads(args.diagnose.read_text(encoding="utf-8-sig"))
        if diagnose.get("environment") == values.get("AZURE_ENV_NAME"):
            facts["diagnose"] = diagnose
    findings = evaluate(facts)
    args.out.mkdir(parents=True, exist_ok=True)
    window = f"last {args.days} days"
    (args.out / "findings.md").write_text(render(findings, window), encoding="utf-8")
    (args.out / "findings.json").write_text(
        json.dumps([asdict(x) for x in findings], indent=2) + "\n", encoding="utf-8"
    )
    for x in findings:
        print(f"{x.id:4} {x.status:9} {x.title}")
    print(f"Wrote {args.out / 'findings.md'}.")
    return 1 if any(x.status == "FAIL" for x in findings) else 0


if __name__ == "__main__":
    sys.exit(main())
