from __future__ import annotations

from safetutor_gate.contracts import FallbackReason


def build_fallback_telemetry(
    *,
    correlation_id: str,
    fallback_reason: FallbackReason | None,
    outcome: str,
    latency_ms: float,
    provider: str | None = None,
) -> dict[str, object]:
    triggered = fallback_reason is not None
    return {
        "correlation_id": correlation_id,
        "fallback_triggered": triggered,
        "fallback_reason": fallback_reason.value if fallback_reason is not None else None,
        "outcome": outcome,
        "latency_ms": round(max(0.0, float(latency_ms)), 3),
        "provider": provider,
    }
