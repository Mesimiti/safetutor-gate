import pytest
from pydantic import ValidationError

from safetutor_gate.contracts import (
    FallbackReason,
    GateDecision,
    GateReason,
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


def test_abstain_rejects_generated_hint() -> None:
    with pytest.raises(ValidationError):
        TutorStepResponse(
            request_id="req-1",
            attempt_id="att-1",
            gate_decision=GateDecision.ABSTAIN,
            response_type=ResponseType.GENERATED_HINT,
            mastery_state=MasteryState.UNKNOWN,
            mastery_granted=False,
            fallback_applied=False,
            fallback_reason=None,
            gate_reason=GateReason.NOT_IMPLEMENTED,
            message="Abstaining from generated hint.",
        )


def test_allow_rejects_prereq_pointer() -> None:
    with pytest.raises(ValidationError):
        TutorStepResponse(
            request_id="req-1",
            attempt_id="att-1",
            gate_decision=GateDecision.ALLOW,
            response_type=ResponseType.PREREQ_POINTER,
            mastery_state=MasteryState.UNKNOWN,
            mastery_granted=False,
            fallback_applied=False,
            fallback_reason=None,
            gate_reason=None,
            message="Prerequisite pointer should not be allowed.",
        )


def test_allow_non_fallback_rejects_static_hint() -> None:
    with pytest.raises(ValidationError):
        TutorStepResponse(
            request_id="req-1",
            attempt_id="att-1",
            gate_decision=GateDecision.ALLOW,
            response_type=ResponseType.STATIC_HINT,
            mastery_state=MasteryState.UNKNOWN,
            mastery_granted=False,
            fallback_applied=False,
            fallback_reason=None,
            gate_reason=None,
            message="Static hint requires fallback_applied=True.",
        )


def test_block_rejects_gate_error() -> None:
    with pytest.raises(ValidationError):
        TutorStepResponse(
            request_id="req-1",
            attempt_id="att-1",
            gate_decision=GateDecision.BLOCK,
            response_type=ResponseType.PREREQ_POINTER,
            mastery_state=MasteryState.UNKNOWN,
            mastery_granted=False,
            fallback_applied=False,
            fallback_reason=None,
            gate_reason=GateReason.GATE_ERROR,
            message="BLOCK should not use GATE_ERROR.",
        )
