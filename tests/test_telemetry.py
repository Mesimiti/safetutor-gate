from __future__ import annotations

from safetutor_gate.contracts import FallbackReason
from safetutor_gate.telemetry import build_fallback_telemetry


def test_fallback_telemetry_records_safe_fields_only() -> None:
    event = build_fallback_telemetry(
        correlation_id="req-99",
        fallback_reason=FallbackReason.LLM_TIMEOUT,
        outcome="ALLOW",
        latency_ms=42.5,
        provider="gemini",
    )
    assert event["fallback_triggered"] is True
    assert event["fallback_reason"] == "LLM_TIMEOUT"
    assert event["outcome"] == "ALLOW"
    assert event["latency_ms"] == 42.5
    assert event["correlation_id"] == "req-99"
    assert event["provider"] == "gemini"

    serialized = str(event)
    for forbidden in ("secret", "lease_token", "prompt", "api_key", "traceback"):
        assert forbidden not in serialized.lower()


def test_non_fallback_telemetry() -> None:
    event = build_fallback_telemetry(
        correlation_id="req-100",
        fallback_reason=None,
        outcome="ALLOW",
        latency_ms=12.0,
    )
    assert event["fallback_triggered"] is False
    assert event["fallback_reason"] is None
