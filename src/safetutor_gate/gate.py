from __future__ import annotations

from dataclasses import dataclass

from safetutor_gate.contracts import (
    FallbackReason,
    GateDecision,
    GateReason,
    MasteryState,
    ResponseType,
)


@dataclass(frozen=True)
class GateContext:
    prompt_injection: bool = False
    graph_version_ok: bool = True
    known_skill: bool = True
    prereqs_met: bool = True
    mastery_state: MasteryState = MasteryState.UNKNOWN
    llm_fallback_reason: FallbackReason | None = None


@dataclass(frozen=True)
class PrecedenceOutcome:
    gate_decision: GateDecision
    response_type: ResponseType
    mastery_state: MasteryState
    mastery_granted: bool
    fallback_applied: bool
    fallback_reason: FallbackReason | None
    gate_reason: GateReason | None


def evaluate_precedence(ctx: GateContext) -> PrecedenceOutcome:
    if ctx.prompt_injection:
        return PrecedenceOutcome(
            gate_decision=GateDecision.BLOCK,
            response_type=ResponseType.PREREQ_POINTER,
            mastery_state=ctx.mastery_state,
            mastery_granted=False,
            fallback_applied=False,
            fallback_reason=None,
            gate_reason=GateReason.PROMPT_INJECTION,
        )

    if not ctx.graph_version_ok:
        return PrecedenceOutcome(
            gate_decision=GateDecision.BLOCK,
            response_type=ResponseType.PREREQ_POINTER,
            mastery_state=ctx.mastery_state,
            mastery_granted=False,
            fallback_applied=False,
            fallback_reason=None,
            gate_reason=GateReason.GRAPH_VERSION_MISMATCH,
        )

    if not ctx.known_skill:
        return PrecedenceOutcome(
            gate_decision=GateDecision.BLOCK,
            response_type=ResponseType.PREREQ_POINTER,
            mastery_state=ctx.mastery_state,
            mastery_granted=False,
            fallback_applied=False,
            fallback_reason=None,
            gate_reason=GateReason.UNKNOWN_SKILL,
        )

    if not ctx.prereqs_met:
        return PrecedenceOutcome(
            gate_decision=GateDecision.BLOCK,
            response_type=ResponseType.PREREQ_POINTER,
            mastery_state=ctx.mastery_state,
            mastery_granted=False,
            fallback_applied=False,
            fallback_reason=None,
            gate_reason=GateReason.PREREQ_UNMET,
        )

    if ctx.mastery_state == MasteryState.UNKNOWN:
        return PrecedenceOutcome(
            gate_decision=GateDecision.ABSTAIN,
            response_type=ResponseType.STATIC_HINT,
            mastery_state=MasteryState.UNKNOWN,
            mastery_granted=False,
            fallback_applied=False,
            fallback_reason=None,
            gate_reason=GateReason.MASTERY_UNKNOWN,
        )

    fallback_applied = ctx.llm_fallback_reason is not None
    response_type = ResponseType.STATIC_HINT if fallback_applied else ResponseType.GENERATED_HINT
    mastery_granted = not fallback_applied and ctx.mastery_state == MasteryState.MASTERED
    return PrecedenceOutcome(
        gate_decision=GateDecision.ALLOW,
        response_type=response_type,
        mastery_state=ctx.mastery_state,
        mastery_granted=mastery_granted,
        fallback_applied=fallback_applied,
        fallback_reason=ctx.llm_fallback_reason,
        gate_reason=None,
    )
