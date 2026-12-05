"""Export a month of chargeback at cost-center level, with no user IDs, for FinOps (BUILD-SPEC 11).

Run from anywhere the workspace's query access allows:
    python scripts/80-export-chargeback.py [--month YYYY-MM]

Runs fn6b_Chargeback for the month and writes out/chargeback-costcenter-<yyyy-MM>.csv grouped by
cost center, department, agent, model, currency, attribution method and confidence. User object
IDs and UPNs never leave the workspace. Checks that the exported cost and tokens equal the
function's totals for the month (within rounding) and exits 1 if they don't.
"""

from __future__ import annotations

import argparse
import csv
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.lib.azd_env import AzdEnvError, get_azd_env
from scripts.lib.law import QueryError, run_query

REPO_ROOT = Path(__file__).resolve().parents[1]
GROUP_BY = (
    "CostCenter",
    "Department",
    "AgentName",
    "Model",
    "Currency",
    "AttributionMethod",
    "Confidence",
)
MEASURES = (
    "Calls",
    "InputTokens",
    "CachedInputTokens",
    "OutputTokens",
    "TotalTokens",
    "Cost",
)
COLUMNS = ("Month", *GROUP_BY, *MEASURES)
USER_COLUMNS = ("UserOid", "UserUpn")
TOLERANCE = 1e-6


def month_range(month: str) -> tuple[datetime, datetime]:
    """[first instant of the month, first instant of the next month) in UTC."""
    start = datetime.strptime(month, "%Y-%m").replace(tzinfo=UTC)
    end = (
        start.replace(year=start.year + 1, month=1)
        if start.month == 12
        else start.replace(month=start.month + 1)
    )
    return start, end


def query(start: datetime, end: datetime) -> str:
    """Grouped rows (RowKind 'group') plus one totals row (RowKind 'total') from the same snapshot."""
    # The fn6b_* functions use "between (start .. end)", which is inclusive: stop a tick early.
    args = f"datetime({start:%Y-%m-%dT%H:%M:%SZ}), datetime({end:%Y-%m-%dT%H:%M:%SZ}) - 1tick"
    sums = ", ".join(f"{m} = sum({m})" for m in MEASURES)
    return (
        f"let cb = materialize(fn6b_Chargeback({args}));"
        f" union (cb | summarize {sums} by {', '.join(GROUP_BY)}"
        f" | extend Month = '{start:%Y-%m}', RowKind = 'group' | project RowKind, {', '.join(COLUMNS)}),"
        " (cb | summarize Cost = sum(Cost), TotalTokens = sum(TotalTokens) | extend RowKind = 'total')"
        " | order by RowKind asc, CostCenter asc, Cost desc"
    )


def split_rows(
    result: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    rows = [r for r in result if r.get("RowKind") == "group"]
    totals = next((r for r in result if r.get("RowKind") == "total"), {})
    return rows, totals


def check_totals(rows: list[dict[str, Any]], totals: dict[str, Any]) -> list[str]:
    problems = []
    for measure in ("Cost", "TotalTokens"):
        exported = sum(float(r.get(measure) or 0) for r in rows)
        expected = float(totals.get(measure) or 0)
        if abs(exported - expected) > TOLERANCE:
            problems.append(
                f"{measure}: exported {exported}, function total {expected}"
            )
    leaked = [c for c in USER_COLUMNS if rows and c in rows[0]]
    if leaked:
        problems.append(f"user columns in the export: {leaked}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Export cost-center chargeback for a month."
    )
    parser.add_argument(
        "--month",
        default=f"{datetime.now(UTC):%Y-%m}",
        help="YYYY-MM (default: this month)",
    )
    parser.add_argument("--environment")
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "out")
    args = parser.parse_args(argv)
    try:
        values = get_azd_env(args.environment)
        start, end = month_range(args.month)
    except (AzdEnvError, ValueError) as exc:
        parser.error(str(exc))
    workspace = values.get("LOG_ANALYTICS_WORKSPACE_CUSTOMER_ID", "")
    try:
        rows, totals = split_rows(run_query(workspace, query(start, end)))
    except QueryError as exc:
        print(f"Query failed: {exc}", file=sys.stderr)
        return 1
    problems = check_totals(rows, totals)
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / f"chargeback-costcenter-{args.month}.csv"
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows({c: r.get(c) for c in COLUMNS} for r in rows)
    print(
        f"Wrote {len(rows)} rows to {path}: cost {totals.get('Cost')}, tokens {totals.get('TotalTokens')}."
    )
    for p in problems:
        print(f"Totals check failed: {p}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
