"""Agent reuse-or-create decision in scripts/20-ensure-agent.py (BUILD-SPEC 4.2)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

_spec = importlib.util.spec_from_file_location(
    "ensure_agent",
    Path(__file__).resolve().parents[1] / "scripts" / "20-ensure-agent.py",
)
assert _spec is not None and _spec.loader is not None
ensure_agent = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = ensure_agent
_spec.loader.exec_module(ensure_agent)


def agent(name: str, kind: str) -> dict[str, Any]:
    return {"name": name, "versions": {"latest": {"definition": {"kind": kind}}}}


def test_named_agent_is_reused_created_or_refused() -> None:
    agents = [
        agent("demo-prompt-agent", "prompt"),
        agent("demo-hosted-agent", "hosted"),
    ]
    assert ensure_agent.choose(agents, "Demo-Prompt-Agent", "x") == (
        "reuse",
        "demo-prompt-agent",
    )
    assert ensure_agent.choose(agents, "new-one", "x") == ("create", "new-one")
    action, _ = ensure_agent.choose(agents, "demo-hosted-agent", "x")
    assert action.startswith("Agent 'demo-hosted-agent' is a hosted agent")


def test_without_a_name_only_a_single_prompt_agent_is_reused() -> None:
    one = [agent("a1", "prompt"), agent("h1", "hosted")]
    assert ensure_agent.choose(one, "", "fm6b-6b-agent") == ("reuse", "a1")
    assert ensure_agent.choose([agent("h1", "hosted")], "", "fm6b-6b-agent") == (
        "create",
        "fm6b-6b-agent",
    )
    action, _ = ensure_agent.choose(one + [agent("a2", "prompt")], "", "x")
    assert "2 prompt agents" in action


def test_without_a_name_a_partial_agent_list_stops() -> None:
    action, _ = ensure_agent.choose([agent("a1", "prompt")], "", "x", has_more=True)
    assert "more agents than one page" in action
