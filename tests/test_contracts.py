import pytest
from pydantic import ValidationError

from safetutor_gate.contracts import (
    FallbackReason,
    GateDecision,
    MasteryState,
    ResponseType,
    TutorStepResponse,
)


def test_fallback_false_with_reason_is_rejected() -> None:
    with pytest.raises(ValidationError):
        TutorStepResponse(
            request_id="req-1",
            attempt_id="att-1",
            gate_decision=GateDecision.ALLOW,
            response_type=ResponseType.GENERATED_HINT,
            mastery_state=MasteryState.UNKNOWN,
            mastery_granted=False,
            fallback_applied=False,
            fallback_reason=FallbackReason.LLM_ERROR,
            gate_reason=None,
            message="Try factoring out the common term.",
        )
