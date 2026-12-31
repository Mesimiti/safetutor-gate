import itertools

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


def _is_valid_according_to_contract(
    gate_decision: GateDecision,
    response_type: ResponseType,
    mastery_state: MasteryState,
    mastery_granted: bool,
    fallback_applied: bool,
    fallback_reason: FallbackReason | None,
    gate_reason: GateReason | None,
) -> bool:
    # 1. Fallback reason pairing
    if fallback_applied and fallback_reason is None:
        return False
    if not fallback_applied and fallback_reason is not None:
        return False

    # 2. Mastery granted invariant
    if mastery_granted and not (
        gate_decision == GateDecision.ALLOW and mastery_state == MasteryState.MASTERED
    ):
        return False

    # 3. Decision-specific rules from docs/contract.md
    if gate_decision == GateDecision.ALLOW:
        if gate_reason is not None:
            return False
        if mastery_state == MasteryState.UNKNOWN:
            return False
        if fallback_applied:
            return response_type == ResponseType.STATIC_HINT
        return response_type == ResponseType.GENERATED_HINT

    if gate_decision == GateDecision.ABSTAIN:
        if fallback_applied:
            return False
        if response_type != ResponseType.STATIC_HINT:
            return False
        if gate_reason is None or gate_reason == GateReason.PREREQ_UNMET:
            return False
        if gate_reason == GateReason.MASTERY_UNKNOWN:
            return mastery_state == MasteryState.UNKNOWN
        return True

    if gate_decision == GateDecision.BLOCK:
        if fallback_applied:
            return False
        if response_type != ResponseType.PREREQ_POINTER:
            return False
        return gate_reason == GateReason.PREREQ_UNMET

    return False


def test_fallback_false_with_reason_is_rejected() -> None:
    with pytest.raises(ValidationError):
        TutorStepResponse(
            request_id="req-1",
            attempt_id="att-1",
            gate_decision=GateDecision.ALLOW,
            response_type=ResponseType.GENERATED_HINT,
            mastery_state=MasteryState.NOT_MASTERED,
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
            mastery_state=MasteryState.NOT_MASTERED,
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
            mastery_state=MasteryState.NOT_MASTERED,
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
            mastery_state=MasteryState.NOT_MASTERED,
            mastery_granted=False,
            fallback_applied=False,
            fallback_reason=None,
            gate_reason=GateReason.GATE_ERROR,
            message="BLOCK should not use GATE_ERROR.",
        )


def test_response_invariants_exhaustive_truth_table() -> None:
    decisions = list(GateDecision)
    response_types = list(ResponseType)
    mastery_states = list(MasteryState)
    bools = (False, True)
    fallback_reasons: list[FallbackReason | None] = [None, *list(FallbackReason)]
    gate_reasons: list[GateReason | None] = [None, *list(GateReason)]

    combos = list(
        itertools.product(
            decisions,
            response_types,
            mastery_states,
            bools,
            bools,
            fallback_reasons,
            gate_reasons,
        )
    )
    assert len(combos) == 5184

    valid_count = 0
    wrongly_accepted: list[tuple] = []
    wrongly_rejected: list[tuple] = []

    for combo in combos:
        (
            gate_decision,
            response_type,
            mastery_state,
            mastery_granted,
            fallback_applied,
            fallback_reason,
            gate_reason,
        ) = combo

        expected_valid = _is_valid_according_to_contract(
            gate_decision,
            response_type,
            mastery_state,
            mastery_granted,
            fallback_applied,
            fallback_reason,
            gate_reason,
        )
        if expected_valid:
            valid_count += 1

        try:
            TutorStepResponse(
                request_id="req-1",
                attempt_id="att-1",
                gate_decision=gate_decision,
                response_type=response_type,
                mastery_state=mastery_state,
                mastery_granted=mastery_granted,
                fallback_applied=fallback_applied,
                fallback_reason=fallback_reason,
                gate_reason=gate_reason,
                message="Contract matrix check.",
            )
            actual_valid = True
        except ValidationError:
            actual_valid = False

        if actual_valid and not expected_valid:
            wrongly_accepted.append(combo)
        elif not actual_valid and expected_valid:
            wrongly_rejected.append(combo)

    assert valid_count > 0
    assert not wrongly_accepted and not wrongly_rejected, (
        f"wrongly_accepted={len(wrongly_accepted)} "
        f"(sample={wrongly_accepted[:5]}), "
        f"wrongly_rejected={len(wrongly_rejected)} "
        f"(sample={wrongly_rejected[:5]})"
    )
