"""Run the KQL fixture tests in tests/kql/ (BUILD-SPEC 10 and 15).

Each tests/kql/test_*.kql file runs in the Log Analytics workspace against its own datatable()
fixtures, never real data. For each file the harness builds one query from:

1. empty datatable() stand-ins for every table the functions read, except tables the test
   defines itself;
2. the test's fixture lets (the part before the //#FUNCTIONS marker);
3. every kql/fn6b_*.kql function from kql/functions.json, inlined as a let in manifest order, so
   the test runs the repo's code rather than the deployed copy;
4. the test's assertion query (after the marker), which returns Check:string, Passed:bool,
   Detail:string rows.

--smoke calls each deployed saved function over the last 7 days and reports errors.

Usage:
    python tests/kql/run_kql_tests.py [--workspace-id <customer ID>] [--smoke] [--only <name>]

The workspace ID defaults to LOG_ANALYTICS_WORKSPACE_CUSTOMER_ID from `azd env get-values`.
Needs Log Analytics Reader on the workspace and the Azure CLI signed in. Runs anywhere the
workspace's query access allows (the companion's private link scope keeps queries open).
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
KQL_DIR = REPO_ROOT / "kql"
TEST_DIR = Path(__file__).resolve().parent
MARKER = "//#FUNCTIONS"
# A let with the same name as a deployed saved function fails semantic analysis (SEM0001), so the
# inlined copies are renamed and every call in the functions and assertions points at them.
FIXTURE_PREFIX = "fixture_"

# Columns the functions read from each workspace table.
TABLE_SCHEMAS: dict[str, str] = {
    "ApiManagementGatewayLogs": (
        "TimeGenerated:datetime, CorrelationId:string, ApiId:string, ResponseCode:int,"
        " CallerIpAddress:string, TraceRecords:dynamic"
    ),
    "ApiManagementGatewayLlmLog": (
        "TimeGenerated:datetime, CorrelationId:string, PromptTokens:int, CompletionTokens:int,"
        " TotalTokens:int, ModelName:string, DeploymentName:string, SequenceNumber:int"
    ),
    "AppEvents": "TimeGenerated:datetime, Name:string, Properties:dynamic",
    "ModelPricing_CL": (
        "TimeGenerated:datetime, ModelPrefix:string, DeploymentType:string, InputPer1M:real,"
        " CachedInputPer1M:real, OutputPer1M:real, Currency:string, EffectiveFrom:datetime,"
        " Source:string, LongContextThreshold:long, LongInputPer1M:real,"
        " LongCachedInputPer1M:real, LongOutputPer1M:real"
    ),
    "UserDirectory_CL": (
        "TimeGenerated:datetime, UserId:string, UserUpn:string, Department:string,"
        " CostCenter:string, Source:string"
    ),
}

# Companion functions the fn6b_* functions call (kql/functions.json "external"), with their
# output columns (the companion's kql/fn_FoundrySpans.kql header). Tests get an empty stand-in
# unless they define fixture_<name> themselves.
EXTERNAL_SCHEMAS: dict[str, str] = {
    "fn_FoundrySpans": (
        "TimeGenerated:datetime, OperationId:string, SpanId:string, Name:string,"
        " AppRoleName:string, SpanTable:string, Source:string, OpName:string,"
        " ResponseId:string, ConversationId:string, AgentName:string, AgentId:string,"
        " Model:string, InputTokens:long, OutputTokens:long, CachedInputTokens:long,"
        " UserOid:string, PlatformUserId:string, TraceUserId:string, ChannelId:string"
    ),
}


def load_functions(kql_dir: Path = KQL_DIR) -> list[dict[str, str]]:
    manifest = json.loads((kql_dir / "functions.json").read_text(encoding="utf-8"))
    return [
        {
            "name": f["name"],
            "parameters": f.get("parameters", ""),
            "body": (kql_dir / f"{f['name']}.kql").read_text(encoding="utf-8").strip(),
        }
        for f in manifest["functions"]
    ]


def rename_calls(text: str, names: list[str]) -> str:
    if not names:
        return text
    pattern = re.compile(r"\b(" + "|".join(map(re.escape, names)) + r")(?=\s*\()")
    return pattern.sub(lambda m: FIXTURE_PREFIX + m.group(1), text)


def as_let(function: dict[str, str], names: list[str]) -> str:
    body = rename_calls(function["body"], names)
    return f"let {FIXTURE_PREFIX}{function['name']} = ({function['parameters']}) {{\n{body}\n}};"


def build_query(test_text: str, functions: list[dict[str, str]]) -> str:
    if MARKER not in test_text:
        raise ValueError(f"test has no {MARKER} marker")
    fixtures, assertions = test_text.split(MARKER, 1)
    defined = set(re.findall(r"^\s*let\s+(\w+)\s*=", fixtures, flags=re.MULTILINE))
    stand_ins = [
        f"let {table} = datatable({schema}) [];"
        for table, schema in TABLE_SCHEMAS.items()
        if table not in defined
    ]
    externals = [
        f"let {FIXTURE_PREFIX}{name} = () {{ datatable({schema}) [] }};"
        for name, schema in EXTERNAL_SCHEMAS.items()
        if f"{FIXTURE_PREFIX}{name}" not in defined
    ]
    names = [f["name"] for f in functions] + list(EXTERNAL_SCHEMAS)
    lets = [*externals, *(as_let(f, names) for f in functions)]
    return "\n".join(
        [*stand_ins, fixtures.strip(), *lets, rename_calls(assertions.strip(), names)]
    )


def run_query(
    workspace_id: str, query: str, timespan: str | None = None
) -> list[dict[str, Any]]:
    """POST to the Log Analytics query API through the Azure CLI's sign-in."""
    with tempfile.NamedTemporaryFile(
        "w", suffix=".json", delete=False, encoding="utf-8"
    ) as f:
        # No timespan by default: the query's own filters apply, and reference tables loaded
        # long ago stay visible.
        json.dump({"query": query} | ({"timespan": timespan} if timespan else {}), f)
        body = f.name
    try:
        result = subprocess.run(
            [
                "az",
                "rest",
                "--method",
                "post",
                "--url",
                f"https://api.loganalytics.io/v1/workspaces/{workspace_id}/query",
                "--resource",
                "https://api.loganalytics.io",
                "--headers",
                "Content-Type=application/json",
                "--body",
                f"@{body}",
                "--output",
                "json",
                "--only-show-errors",
            ],
            capture_output=True,
            text=True,
            check=False,
            shell=sys.platform == "win32",
        )
    finally:
        Path(body).unlink(missing_ok=True)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip()[:2000])
    table = json.loads(result.stdout)["tables"][0]
    columns = [c["name"] for c in table["columns"]]
    return [dict(zip(columns, row, strict=True)) for row in table["rows"]]


def workspace_from_azd() -> str:
    result = subprocess.run(
        ["azd", "env", "get-value", "LOG_ANALYTICS_WORKSPACE_CUSTOMER_ID"],
        capture_output=True,
        text=True,
        check=False,
        shell=sys.platform == "win32",
    )
    return result.stdout.strip() if result.returncode == 0 else ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the KQL fixture tests.")
    parser.add_argument("--workspace-id", help="Log Analytics workspace (customer) ID")
    parser.add_argument(
        "--smoke", action="store_true", help="call the deployed functions instead"
    )
    parser.add_argument(
        "--only", help="run one test file (name without .kql) or function"
    )
    args = parser.parse_args(argv)
    workspace = args.workspace_id or workspace_from_azd()
    if not workspace:
        parser.error(
            "Pass --workspace-id or set LOG_ANALYTICS_WORKSPACE_CUSTOMER_ID in azd."
        )

    functions = load_functions()
    failures = 0
    if args.smoke:
        for f in functions:
            if args.only and f["name"] != args.only:
                continue
            call = (
                f"{f['name']}(ago(7d), now())" if f["parameters"] else f"{f['name']}()"
            )
            try:
                rows = run_query(workspace, f"{call} | count")
                print(f"ok   {f['name']}: {rows[0]['Count']} rows in 7 days")
            except RuntimeError as exc:
                failures += 1
                print(f"FAIL {f['name']}: {exc}")
        return 1 if failures else 0

    for test in sorted(TEST_DIR.glob("test_*.kql")):
        if args.only and test.stem != args.only:
            continue
        try:
            rows = run_query(
                workspace, build_query(test.read_text(encoding="utf-8"), functions)
            )
        except (RuntimeError, ValueError) as exc:
            failures += 1
            print(f"FAIL {test.name}: {exc}")
            continue
        for row in rows:
            passed = row["Passed"] is True
            failures += 0 if passed else 1
            detail = f" ({row['Detail']})" if row.get("Detail") else ""
            print(f"{'ok  ' if passed else 'FAIL'} {test.stem}: {row['Check']}{detail}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
