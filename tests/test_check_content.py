"""Content check: GUID exemption for unpacked Power Platform solutions."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "check_content", ROOT / ".github/scripts/check_content.py"
)
assert _spec and _spec.loader
check_content = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_content)

# Built at runtime so this file doesn't trip the check it tests.
GUID = "12345678-1234-4abc-8def-" + "123456789abc"


def _errors(monkeypatch, rel: str, text: str) -> list[str]:
    monkeypatch.setattr(check_content, "read_text", lambda r: text if r == rel else "")
    return check_content.check_forbidden([rel], [])


def test_solution_structural_ids_are_exempt(monkeypatch) -> None:
    for line in (
        f"  <connectorid>{GUID}</connectorid>",
        f'<RootComponent type="372" id="{{{GUID}}}" schemaName="x" behavior="0" />',
        f"      id: {GUID}",
    ):
        assert (
            _errors(monkeypatch, "copilot-studio/solution-mock/Other/x.xml", line) == []
        )


def test_other_guids_in_a_solution_are_still_caught(monkeypatch) -> None:
    rel = "copilot-studio/solution/bots/b/configuration.json"
    assert _errors(monkeypatch, rel, f'  "tenantId": "{GUID}"')


def test_structural_lines_outside_a_solution_are_still_caught(monkeypatch) -> None:
    assert _errors(monkeypatch, "docs/notes.md", f"<connectorid>{GUID}</connectorid>")
