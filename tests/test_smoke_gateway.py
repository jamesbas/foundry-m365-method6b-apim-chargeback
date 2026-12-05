"""Smoke test S1 and S2 decisions (BUILD-SPEC 12.3), without network calls."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "smoke", Path(__file__).resolve().parents[1] / "scripts" / "25-smoke-gateway.py"
)
assert _spec is not None and _spec.loader is not None
smoke = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = smoke  # dataclasses resolve annotations through sys.modules
_spec.loader.exec_module(smoke)

HOST = "apim1.azure-api.net"


@pytest.mark.parametrize(
    ("addresses", "expected", "status"),
    [
        (["10.250.0.4"], "10.250.0.4", smoke.PASS),  # path A: the APIM private IP
        (
            ["10.253.0.5"],
            "10.253.0.0/27",
            smoke.PASS,
        ),  # paths B, C: the endpoint subnet
        (["10.9.9.9"], "10.250.0.4", smoke.FAIL),
        (["20.1.2.3"], None, smoke.CANNOT_RUN),  # public: not inside the VNet
        ([], None, smoke.CANNOT_RUN),
    ],
)
def test_s1(addresses: list[str], expected: str | None, status: str) -> None:
    assert smoke.evaluate_s1(HOST, addresses, expected).status == status


@pytest.mark.parametrize(
    ("addresses", "connected", "http_status", "status"),
    [
        ([], False, None, smoke.PASS),  # no public DNS record (internal mode)
        (["20.1.2.3"], False, None, smoke.PASS),
        (["20.1.2.3"], True, 403, smoke.PASS),  # public network access disabled
        (["20.1.2.3"], True, 200, smoke.FAIL),
        (["10.250.0.4"], False, None, smoke.CANNOT_RUN),  # run from inside the VNet
    ],
)
def test_s2(
    addresses: list[str], connected: bool, http_status: int | None, status: str
) -> None:
    assert smoke.evaluate_s2(HOST, addresses, connected, http_status).status == status


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (200, '{"id": "resp_1", "output_text": "pong"}', smoke.PASS),
        (200, '{"output_text": "pong"}', smoke.FAIL),  # no response id
        (
            200,
            '{"id": "resp_1", "output": []}',
            smoke.FAIL,
        ),  # raw body: the policy didn't reduce it
        (500, "boom", smoke.FAIL),
        (None, "", smoke.CANNOT_RUN),  # can't connect: not in the VNet
    ],
)
def test_s3(status: int | None, body: str, expected: str) -> None:
    assert smoke.evaluate_s3(status, body).status == expected


def test_s4_needs_401_401_404() -> None:
    good = {"no-token": 401, "other-audience": 401, "not-allowed-agent": 404}
    assert smoke.evaluate_s4(good).status == smoke.PASS
    # A token for another audience must not get through.
    assert smoke.evaluate_s4(good | {"other-audience": 200}).status == smoke.FAIL
    assert smoke.evaluate_s4(good | {"not-allowed-agent": 401}).status == smoke.FAIL
    assert smoke.evaluate_s4(good | {"no-token": None}).status == smoke.CANNOT_RUN
