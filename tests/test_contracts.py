import itertools

import pytest
from pydantic import ValidationError

from safetutor_gate.contracts import (
    FallbackReason,
    GateDecision,
    GateReason,
    IdempotencyConflictResponse,
    InFlightResponse,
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
    has_fallback = fallback_reason is not None
    if fallback_applied != has_fallback:
        return False

    if mastery_granted and not (
        gate_decision == GateDecision.ALLOW and mastery_state == MasteryState.MASTERED
    ):
        return False

    if gate_decision == GateDecision.ALLOW:
        if gate_reason is not None:
            return False
        if mastery_state == MasteryState.UNKNOWN:
            return False
        expected_response = (
            ResponseType.STATIC_HINT if fallback_applied else ResponseType.GENERATED_HINT
        )
        return response_type == expected_response

    if gate_decision == GateDecision.ABSTAIN:
        if fallback_applied:
            return False
        if response_type != ResponseType.STATIC_HINT:
            return False
        if gate_reason is None or gate_reason == GateReason.PREREQ_UNMET:
            return False
        return not (
            gate_reason == GateReason.MASTERY_UNKNOWN and mastery_state != MasteryState.UNKNOWN
        )

    if gate_decision == GateDecision.BLOCK:
        if fallback_applied:
            return False
        if response_type != ResponseType.PREREQ_POINTER:
            return False
        return gate_reason == GateReason.PREREQ_UNMET

    return False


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


def test_inflight_response_rejects_unknown_field() -> None:
    with pytest.raises(ValidationError):
        InFlightResponse(
            request_id="req-1",
            attempt_id="att-1",
            unexpected_field="leak",
        )


def test_idempotency_conflict_rejects_unknown_field() -> None:
    with pytest.raises(ValidationError):
        IdempotencyConflictResponse(
            request_id="req-1",
            attempt_id="att-1",
            unexpected_field="leak",
        )


def test_inflight_and_conflict_reject_empty_ids() -> None:
    with pytest.raises(ValidationError):
        InFlightResponse(request_id="", attempt_id="att-1")
    with pytest.raises(ValidationError):
        InFlightResponse(request_id="req-1", attempt_id="")
    with pytest.raises(ValidationError):
        IdempotencyConflictResponse(request_id="", attempt_id="att-1")
    with pytest.raises(ValidationError):
        IdempotencyConflictResponse(request_id="req-1", attempt_id="")


def test_inflight_and_conflict_reject_wrong_status_or_error_literal() -> None:
    with pytest.raises(ValidationError):
        InFlightResponse(request_id="req-1", attempt_id="att-1", status="DONE")
    with pytest.raises(ValidationError):
        IdempotencyConflictResponse(request_id="req-1", attempt_id="att-1", error="OTHER_ERROR")


def test_tutor_step_request_accepts_item_id_and_answer() -> None:
    from safetutor_gate.contracts import TutorStepRequest

    req = TutorStepRequest(
        request_id="req-1",
        attempt_id="att-1",
        learner_id="learner-1",
        skill_id="skill-1",
        graph_version="v1",
        prompt="Explain factoring.",
        item_id="item-1",
        answer="x = 2",
    )
    assert req.item_id == "item-1"
    assert req.answer == "x = 2"


def test_tutor_step_request_requires_item_id_and_answer() -> None:
    from safetutor_gate.contracts import TutorStepRequest

    with pytest.raises(ValidationError) as exc_info:
        TutorStepRequest(
            request_id="req-1",
            attempt_id="att-1",
            learner_id="learner-1",
            skill_id="skill-1",
            graph_version="v1",
            prompt="Explain factoring.",
        )
    errors = exc_info.value.errors()
    missing_locs = {err["loc"] for err in errors if err["type"] == "missing"}
    assert ("item_id",) in missing_locs
    assert ("answer",) in missing_locs
