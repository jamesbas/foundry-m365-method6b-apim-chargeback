"""Children this repo adds to reused resources, recorded in the reuse ledger (BUILD-SPEC 4.3).

01-discover.ps1 writes the ledger's resources and before snapshots. Everything a later step adds
to a reused parent (VNet peerings, DNS zone links, APIM APIs, role assignments, the Power Platform
policy link) is appended to its "children" list here, in creation order, so teardown can remove
them in reverse order. Adding a child that's already recorded changes nothing.

Usage:
  python -m scripts.lib.ledger check --ledger L --environment E
  python -m scripts.lib.ledger add-children --ledger L --children JSON --source S
  python -m scripts.lib.ledger remove-children --ledger L --child-id ID [--child-id ID ...]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from scripts.lib.discovery import dump_json

Json = dict[str, Any]
REQUIRED_CHILD_FIELDS = ("childId", "parentResourceId", "type")


class LedgerError(ValueError):
    """The ledger is missing or a child entry is malformed."""


def load(path: Path) -> Json:
    if not path.exists():
        raise LedgerError(
            f"No reuse ledger at {path}. Run scripts/01-discover.ps1 first."
        )
    ledger: Json = json.loads(path.read_text(encoding="utf-8"))
    return ledger


def save(path: Path, ledger: Json) -> bool:
    """Write the ledger only if it changed. True if written."""
    text = dump_json(ledger)
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return False
    path.write_text(text, encoding="utf-8")
    return True


def add_children(ledger: Json, children: list[Json], source: str) -> list[Json]:
    """Append children not yet recorded (matched on childId, case-insensitively). Returns the new ones."""
    recorded = ledger.setdefault("children", [])
    known = {str(c.get("childId", "")).lower() for c in recorded}
    added = []
    for child in children:
        missing = [f for f in REQUIRED_CHILD_FIELDS if not child.get(f)]
        if missing:
            raise LedgerError(f"Child entry {child!r} is missing {', '.join(missing)}.")
        if str(child["childId"]).lower() in known:
            continue
        entry = {f: str(child[f]) for f in REQUIRED_CHILD_FIELDS} | {"source": source}
        entry.update({k: str(v) for k, v in child.items() if k not in entry})
        recorded.append(entry)
        known.add(str(child["childId"]).lower())
        added.append(entry)
    return added


def remove_children(ledger: Json, child_ids: list[str]) -> list[Json]:
    wanted = {c.lower() for c in child_ids}
    recorded = ledger.get("children") or []
    removed = [c for c in recorded if str(c.get("childId", "")).lower() in wanted]
    ledger["children"] = [c for c in recorded if c not in removed]
    return removed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Reuse ledger children (BUILD-SPEC 4.3)."
    )
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser(
        "check", help="fail unless discovery wrote a ledger for this environment"
    )
    check.add_argument("--ledger", required=True, type=Path)
    check.add_argument("--environment", required=True)
    add = sub.add_parser("add-children")
    add.add_argument("--ledger", required=True, type=Path)
    add.add_argument(
        "--children",
        required=True,
        help="JSON array of { childId, parentResourceId, type }",
    )
    add.add_argument(
        "--source", required=True, help="what added them, for example azd provision"
    )
    remove = sub.add_parser("remove-children")
    remove.add_argument("--ledger", required=True, type=Path)
    remove.add_argument("--child-id", required=True, action="append")
    args = parser.parse_args(argv)

    try:
        ledger = load(args.ledger)
        if args.command == "check":
            if ledger.get("environmentName") != args.environment:
                raise LedgerError(
                    f"{args.ledger} belongs to environment '{ledger.get('environmentName')}'."
                )
            print(
                f"Reuse ledger found: {len(ledger.get('resources') or [])} resources, APIM path {ledger.get('apimPath')}."
            )
            return 0
        if args.command == "add-children":
            children = json.loads(args.children or "[]")
            if not isinstance(children, list):
                raise LedgerError("--children must be a JSON array.")
            changed = add_children(ledger, children, args.source)
            verb = "Recorded"
        else:
            changed = remove_children(ledger, args.child_id)
            verb = "Removed"
    except (OSError, json.JSONDecodeError, LedgerError) as exc:
        print(f"Ledger error: {exc}", file=sys.stderr)
        return 1
    save(args.ledger, ledger)
    for child in changed:
        print(f"{verb} {child['type']}: {child['childId']}")
    print(f"{verb} {len(changed)} child(ren) in {args.ledger}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
