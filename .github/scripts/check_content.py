"""Content checks for the validate workflow (BUILD-SPEC section 15, "content" job).

Checks: workbook JSON parses; APIM policy XML parses; the connector swagger and the APIM
OpenAPI definition validate; every kql/fn6b_*.kql starts with a header comment; no TODO
without VERIFY; and no file contains a subscription, tenant or resource group ID or a companion
resource name.

The names to block come from the CONTENT_DENYLIST environment variable (comma or newline
separated; a repository secret in CI) and, with --from-azd, from this repo's and the companion's
azd environments (read-only, kept in memory). Matches are reported by label, never by value.
gitleaks runs as a separate workflow step.

Usage: python .github/scripts/check_content.py [--from-azd]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from pathlib import Path

from openapi_spec_validator import validate as validate_openapi

ROOT = Path(__file__).resolve().parents[2]
SPEC = "docs/BUILD-SPEC.md"
THIS_FILE = ".github/scripts/check_content.py"
WORKFLOW = ".github/workflows/validate.yml"

GUID_RE = re.compile(r"\b[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}\b")
# Public, well-known GUIDs that may appear in the repo. Add an entry only with its source.
ALLOWED_GUIDS = {
    "00000000-0000-0000-0000-000000000000": "all-zero placeholder",
    "eed3b665-ab3a-47b6-8f48-c9382fb1dad6": "Foundry Agent Consumer role definition ID (BUILD-SPEC 3)",
    "3913510d-42f4-4e42-8a64-420c390055eb": "Monitoring Metrics Publisher role definition ID (built-in)",
    "73c42c96-874c-492b-b04d-ab87d138a893": "Log Analytics Reader role definition ID (built-in)",
    "04b07795-8ddb-461a-bbee-02f9e1bf7b46": "Azure CLI public client app ID (first-party)",
    "18a66f5f-dbdf-4c17-9dd7-1634712a9cbe": "Azure Machine Learning Services app ID (first-party, owns https://ai.azure.com)",
}
# Values shorter than this are too generic to block by substring.
# Workbook item IDs: version-5 (name-based) GUIDs on an "id" line in workbooks/*.json. Subscription,
# tenant and object IDs are version 4, so they're still caught.
WORKBOOK_ITEM_ID_RE = re.compile(
    r'^\s*"id": "[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-5[0-9a-fA-F]{3}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",?\s*$'
)
# Unpacked Power Platform solutions (scripts/35-import-solution.ps1 -Export) carry Dataverse record
# and topic node IDs. Only these structural lines are exempt from the GUID check; a tenant, user or
# environment ID anywhere else in the export is still caught, and the denylist still applies.
SOLUTION_DIR_RE = re.compile(r"^copilot-studio/solution(?:-mock)?/")
SOLUTION_ID_LINE_RE = re.compile(
    r"^\s*(?:<connectorid>[0-9a-fA-F-]{36}</connectorid>"
    r'|<RootComponent type="\d+" id="\{[0-9a-fA-F-]{36}\}"'
    r"|id: [0-9a-fA-F-]{36}\s*$)"
)
MIN_DENY_LEN = 6
# azd keys whose values are resource names or IDs. Model names aren't companion resource names, and
# PUBLISH_* keys hold publishing metadata (for example a developer display name), not resources.
AZD_KEY_RE = re.compile(r"(_NAME|_NAMES|_ID|_IDS|RESOURCE_GROUP)$")
AZD_KEY_SKIP_RE = re.compile(r"MODEL|^PUBLISH_")


def repo_files() -> list[str]:
    """Tracked plus untracked, not-ignored files, relative to the repo root."""
    out = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return sorted(
        {line for line in out.splitlines() if line and (ROOT / line).is_file()}
    )


def read_text(rel: str) -> str | None:
    try:
        return (ROOT / rel).read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return None


def check_workbooks(files: Iterable[str]) -> list[str]:
    errors = []
    for rel in files:
        if rel.startswith("workbooks/") and rel.endswith(".json"):
            try:
                json.loads(read_text(rel) or "")
            except json.JSONDecodeError as exc:
                errors.append(f"{rel}: workbook JSON doesn't parse: {exc}")
    return errors


def check_policy_xml(files: Iterable[str]) -> list[str]:
    errors = []
    for rel in files:
        if rel.startswith("apim/policies/") and rel.endswith(".xml"):
            try:
                ET.parse(ROOT / rel)
            except ET.ParseError as exc:
                errors.append(f"{rel}: policy XML doesn't parse: {exc}")
    return errors


def check_api_definitions(files: Iterable[str]) -> list[str]:
    errors = []
    targets = [
        rel
        for rel in files
        if rel == "copilot-studio/connector/apiDefinition.swagger.json"
        or (rel.startswith("apim/openapi/") and rel.endswith(".json"))
    ]
    for rel in targets:
        try:
            validate_openapi(json.loads(read_text(rel) or ""))
        except Exception as exc:  # noqa: BLE001 - report every validator failure the same way
            errors.append(f"{rel}: API definition doesn't validate: {exc}")
    return errors


def check_kql_headers(files: Iterable[str]) -> list[str]:
    errors = []
    for rel in files:
        if re.fullmatch(r"kql/fn6b_[^/]+\.kql", rel):
            first = next(
                (ln for ln in (read_text(rel) or "").splitlines() if ln.strip()), ""
            )
            if not first.lstrip().startswith("//"):
                errors.append(f"{rel}: missing header comment")
    return errors


def check_todo(files: Iterable[str]) -> list[str]:
    errors = []
    # The spec mentions TODO in prose; this file and the workflow hold the search pattern.
    skip = {SPEC, THIS_FILE, WORKFLOW}
    for rel in files:
        if rel in skip:
            continue
        for n, line in enumerate((read_text(rel) or "").splitlines(), 1):
            if "TODO" in line and "VERIFY" not in line:
                errors.append(f"{rel}:{n}: TODO without VERIFY")
    return errors


def parse_azd_values(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in text.splitlines():
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip('"')
    return values


def arm_id_names(value: str) -> list[str]:
    """Subscription, resource group and resource names from an ARM resource ID."""
    parts = [p for p in value.split("/") if p]
    names: list[str] = []
    i = 0
    while i < len(parts) - 1:
        key = parts[i].lower()
        if key in ("subscriptions", "resourcegroups"):
            names.append(parts[i + 1])
            i += 2
        elif key == "providers":
            i += 2  # skip the namespace; then (type, name) pairs follow
            while i < len(parts) - 1 and parts[i].lower() != "providers":
                names.append(parts[i + 1])
                i += 2
        else:
            i += 1
    return names


def terms_from_azd_values(values: dict[str, str], source: str) -> list[tuple[str, str]]:
    terms: list[tuple[str, str]] = []
    for key, value in values.items():
        if not value or not AZD_KEY_RE.search(key) or AZD_KEY_SKIP_RE.search(key):
            continue
        for item in re.split(r"[,;\s]+", value):
            candidates = (
                arm_id_names(item) if item.startswith("/subscriptions/") else [item]
            )
            terms.extend((c, f"{source} {key}") for c in candidates)
    return terms


def azd_values(args: list[str]) -> dict[str, str]:
    result = subprocess.run(
        ["azd", "env", "get-values", *args],
        check=False,
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        print(
            f"warning: azd env get-values {' '.join(args[:1])}... failed; skipped",
            file=sys.stderr,
        )
        return {}
    return parse_azd_values(result.stdout)


def load_denylist(from_azd: bool) -> list[tuple[str, str]]:
    raw = os.environ.get("CONTENT_DENYLIST", "")
    terms = [
        (t.strip(), f"CONTENT_DENYLIST entry {i}")
        for i, t in enumerate(re.split(r"[,\n]", raw), 1)
        if t.strip()
    ]
    if from_azd:
        own = azd_values([])
        terms += [
            (own[k], f"this repo's azd {k}")
            for k in (
                "AZURE_SUBSCRIPTION_ID",
                "AZURE_RESOURCE_GROUP",
                "AZURE_TENANT_ID",
                "COMPANION_RESOURCE_GROUP",
            )
            if own.get(k)
        ]
        path, env = own.get("COMPANION_REPO_PATH"), own.get("COMPANION_ENV_NAME")
        if path and env:
            terms += terms_from_azd_values(
                azd_values(["--cwd", path, "--environment", env]), "companion azd"
            )
    return terms


def check_forbidden(files: Iterable[str], deny: list[tuple[str, str]]) -> list[str]:
    spec_text = (read_text(SPEC) or "").lower()
    usable: dict[str, str] = {}
    for term, label in deny:
        low = term.lower()
        # Generic names the spec itself uses (for example a subnet name) aren't companion-specific.
        if GUID_RE.fullmatch(term) or (
            len(low) >= MIN_DENY_LEN and low not in spec_text
        ):
            usable.setdefault(low, label)
    errors = []
    for rel in files:
        text = read_text(rel)
        if text is None:
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if rel.startswith("workbooks/") and WORKBOOK_ITEM_ID_RE.match(line):
                continue
            solution_id_line = bool(
                SOLUTION_DIR_RE.match(rel) and SOLUTION_ID_LINE_RE.match(line)
            )
            for guid in GUID_RE.findall(line):
                if guid.lower() not in ALLOWED_GUIDS and not solution_id_line:
                    errors.append(
                        f"{rel}:{n}: GUID not on the allowlist (subscription, tenant or other ID?)"
                    )
            low = line.lower()
            errors.extend(
                f"{rel}:{n}: matches {label}"
                for term, label in usable.items()
                if term in low
            )
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--from-azd",
        action="store_true",
        help="also block values from this repo's and the companion's azd environments (read-only)",
    )
    args = parser.parse_args()

    files = repo_files()
    deny = load_denylist(args.from_azd)
    if not deny:
        print(
            "::warning::No denylist (CONTENT_DENYLIST unset, no --from-azd); only the GUID check runs."
        )

    checks = {
        "workbook JSON parses": check_workbooks(files),
        "APIM policy XML parses": check_policy_xml(files),
        "API definitions validate": check_api_definitions(files),
        "kql/fn6b_*.kql header comments": check_kql_headers(files),
        "no TODO without VERIFY": check_todo(files),
        "no subscription, tenant or resource group IDs or companion names": check_forbidden(
            files, deny
        ),
    }
    failed = False
    for name, errors in checks.items():
        print(f"{'FAIL' if errors else 'ok  '} {name}")
        for err in errors:
            print(f"::error::{err}")
        failed = failed or bool(errors)
    print(f"{len(files)} files checked, {len(deny)} denylist terms.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
