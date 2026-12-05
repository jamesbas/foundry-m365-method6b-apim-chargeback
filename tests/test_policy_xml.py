"""APIM policy XML tests for apim/policies/foundry-agent.xml (BUILD-SPEC 7.5 and 15)."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

POLICY = Path(__file__).resolve().parents[1] / "apim" / "policies" / "foundry-agent.xml"
TEXT = POLICY.read_text(encoding="utf-8")
ROOT = ET.fromstring(TEXT)
INBOUND = ROOT.find("inbound")
assert INBOUND is not None


def inbound_tags() -> list[str]:
    return [child.tag for child in list(INBOUND)]


def test_token_is_validated_before_anything_uses_the_user() -> None:
    tags = inbound_tags()
    assert tags.index("validate-azure-ad-token") < tags.index("set-variable")
    validate = INBOUND.find("validate-azure-ad-token")
    assert validate is not None
    assert validate.get("output-token-variable-name") == "jwt"
    assert [a.text for a in validate.iter("audience")] == ["{{foundry-agent-audience}}"]


def test_user_oid_comes_only_from_the_validated_token() -> None:
    user = next(v for v in INBOUND.iter("set-variable") if v.get("name") == "userOid")
    value = user.get("value") or ""
    assert 'context.Variables["jwt"]' in value and '"oid"' in value
    # Never from a header the caller can set.
    assert "Headers" not in value


def test_token_limit_is_per_user_and_uses_actual_usage() -> None:
    limit = INBOUND.find("llm-token-limit")
    assert limit is not None
    assert 'context.Variables["userOid"]' in (limit.get("counter-key") or "")
    assert limit.get("estimate-prompt-tokens") == "false"
    assert limit.get("tokens-per-minute") == "{{foundry-agent-tpm-per-user}}"
    # The Bicep module inserts the quota attributes before this one, so it must be unique.
    assert TEXT.count('estimate-prompt-tokens="false"') == 1


def test_trace_metadata_values_are_never_empty() -> None:
    metadata = list(ROOT.iter("metadata"))
    assert metadata
    for item in metadata:
        assert (item.get("value") or "").strip(), item.get("name")
    names = {m.get("name") for m in metadata}
    assert {
        "userOid",
        "agentName",
        "responseId",
        "inputTokens",
        "outputTokens",
    } <= names


def test_managed_identity_only_in_gateway_audience_mode() -> None:
    whens = [
        w
        for w in INBOUND.iter("when")
        if w.find("authentication-managed-identity") is not None
    ]
    assert len(whens) == 1
    assert "gatewayAudience" in (whens[0].get("condition") or "")
    identity = whens[0].find("authentication-managed-identity")
    assert identity is not None and identity.get("resource") == "https://ai.azure.com"


def test_successful_responses_are_reduced_for_the_caller() -> None:
    outbound = ROOT.find("outbound")
    assert outbound is not None
    body = next(outbound.iter("set-body")).text or ""
    for field in ('"id"', '"status"', '"output_text"', '"usage"'):
        assert field in body
    # The agent's instructions and tool configuration never reach the caller.
    assert '"instructions"' not in body and '"tools"' not in body
