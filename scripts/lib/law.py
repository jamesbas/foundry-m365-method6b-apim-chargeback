"""Log Analytics queries through the Azure CLI's sign-in (az rest to the query API).

Used by scripts/70-findings.py, scripts/80-export-chargeback.py and tests/kql/run_kql_tests.py.
Needs Log Analytics Reader on the workspace. Standard library only.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any


class QueryError(RuntimeError):
    """The query API rejected the query or the CLI call failed."""


def run_query(
    workspace_id: str, query: str, timespan: str | None = None
) -> list[dict[str, Any]]:
    """Rows of the first result table. No timespan by default: the query's own filters apply,
    and reference tables loaded long ago stay visible."""
    with tempfile.NamedTemporaryFile(
        "w", suffix=".json", delete=False, encoding="utf-8"
    ) as f:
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
        raise QueryError(result.stderr.strip()[:2000])
    table = json.loads(result.stdout)["tables"][0]
    columns = [c["name"] for c in table["columns"]]
    return [dict(zip(columns, row, strict=True)) for row in table["rows"]]


def workspace_from_azd(values: dict[str, str] | None = None) -> str:
    if values is not None:
        return values.get("LOG_ANALYTICS_WORKSPACE_CUSTOMER_ID", "")
    result = subprocess.run(
        ["azd", "env", "get-value", "LOG_ANALYTICS_WORKSPACE_CUSTOMER_ID"],
        capture_output=True,
        text=True,
        check=False,
        shell=sys.platform == "win32",
    )
    return result.stdout.strip() if result.returncode == 0 else ""
