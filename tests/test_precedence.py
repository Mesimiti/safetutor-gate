from __future__ import annotations

import pytest

from safetutor_gate.contracts import (
    FallbackReason,
    GateDecision,
    GateReason,
    MasteryState,
    ResponseType,
)
from safetutor_gate.gate import GateContext, evaluate_precedence


def _ctx(**overrides: object) -> GateContext:
    base = {
        "prompt_injection": False,
        "graph_version_ok": True,
        "known_skill": True,
        "prereqs_met": True,
        "mastery_state": MasteryState.MASTERED,
        "llm_fallback_reason": None,
    }
    base.update(overrides)
    return GateContext(**base)  # type: ignore[arg-type]


def test_prompt_injection_beats_all_downstream_checks() -> None:
    decision = evaluate_precedence(
        _ctx(
            prompt_injection=True,
            graph_version_ok=False,
            known_skill=False,
            prereqs_met=False,
            mastery_state=MasteryState.UNKNOWN,
        )
    )
    assert decision.gate_decision == GateDecision.BLOCK
    assert decision.gate_reason == GateReason.PROMPT_INJECTION
    assert decision.response_type == ResponseType.PREREQ_POINTER


def test_graph_version_mismatch_beats_skill_prereq_and_mastery() -> None:
    decision = evaluate_precedence(
        _ctx(
            graph_version_ok=False,
            known_skill=False,
            prereqs_met=False,
            mastery_state=MasteryState.UNKNOWN,
        )
    )
    assert decision.gate_decision == GateDecision.BLOCK
    assert decision.gate_reason == GateReason.GRAPH_VERSION_MISMATCH


def test_unknown_skill_beats_prereq_and_mastery() -> None:
    decision = evaluate_precedence(
        _ctx(
            known_skill=False,
            prereqs_met=False,
            mastery_state=MasteryState.UNKNOWN,
        )
    )
    assert decision.gate_decision == GateDecision.BLOCK
    assert decision.gate_reason == GateReason.UNKNOWN_SKILL


def test_prereqs_unmet_beats_unknown_mastery() -> None:
    decision = evaluate_precedence(
        _ctx(
            prereqs_met=False,
            mastery_state=MasteryState.UNKNOWN,
        )
    )
    assert decision.gate_decision == GateDecision.BLOCK
    assert decision.gate_reason == GateReason.PREREQ_UNMET


def test_mastery_unknown_abstains_with_static_hint() -> None:
    decision = evaluate_precedence(_ctx(mastery_state=MasteryState.UNKNOWN))
    assert decision.gate_decision == GateDecision.ABSTAIN
    assert decision.gate_reason == GateReason.MASTERY_UNKNOWN
    assert decision.response_type == ResponseType.STATIC_HINT
    assert decision.fallback_applied is False


@pytest.mark.parametrize("mastery", [MasteryState.NOT_MASTERED, MasteryState.MASTERED])
def test_allow_without_fallback_uses_generated_hint(mastery: MasteryState) -> None:
    decision = evaluate_precedence(_ctx(mastery_state=mastery))
    assert decision.gate_decision == GateDecision.ALLOW
    assert decision.gate_reason is None
    assert decision.response_type == ResponseType.GENERATED_HINT
    assert decision.fallback_applied is False
    assert decision.mastery_granted == (mastery == MasteryState.MASTERED)


def test_allow_with_fallback_uses_static_hint_and_no_mastery_grant() -> None:
    decision = evaluate_precedence(
        _ctx(
            mastery_state=MasteryState.MASTERED,
            llm_fallback_reason=FallbackReason.LLM_TIMEOUT,
        )
    )
    assert decision.gate_decision == GateDecision.ALLOW
    assert decision.gate_reason is None
    assert decision.response_type == ResponseType.STATIC_HINT
    assert decision.fallback_applied is True
    assert decision.fallback_reason == FallbackReason.LLM_TIMEOUT
    assert decision.mastery_granted is False
