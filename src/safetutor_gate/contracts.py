from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class GateDecision(StrEnum):
    ALLOW = "ALLOW"
    ABSTAIN = "ABSTAIN"
    BLOCK = "BLOCK"


class ResponseType(StrEnum):
    GENERATED_HINT = "GENERATED_HINT"
    STATIC_HINT = "STATIC_HINT"
    PREREQ_POINTER = "PREREQ_POINTER"


class MasteryState(StrEnum):
    UNKNOWN = "UNKNOWN"
    IN_PROGRESS = "IN_PROGRESS"
    MASTERED = "MASTERED"


class FallbackReason(StrEnum):
    LLM_ERROR = "LLM_ERROR"
    LLM_INVALID_OUTPUT = "LLM_INVALID_OUTPUT"
    LLM_DISABLED = "LLM_DISABLED"
    LLM_TIMEOUT = "LLM_TIMEOUT"
    LEAK_DETECTED = "LEAK_DETECTED"


class GateReason(StrEnum):
    PROMPT_INJECTION = "PROMPT_INJECTION"
    UNKNOWN_SKILL = "UNKNOWN_SKILL"
    GRAPH_VERSION_MISMATCH = "GRAPH_VERSION_MISMATCH"
    UNMET_PREREQUISITE = "UNMET_PREREQUISITE"
    UNKNOWN_MASTERY = "UNKNOWN_MASTERY"
    GATE_ERROR = "GATE_ERROR"
    NOT_IMPLEMENTED = "NOT_IMPLEMENTED"


class TutorStepRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(min_length=1)
    attempt_id: str = Field(min_length=1)
    learner_id: str = Field(min_length=1)
    skill_id: str = Field(min_length=1)
    graph_version: str = Field(min_length=1)
    prompt: str = Field(min_length=1)


class TutorStepResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(min_length=1)
    attempt_id: str = Field(min_length=1)
    gate_decision: GateDecision
    response_type: ResponseType
    mastery_state: MasteryState
    mastery_granted: bool
    fallback_applied: bool
    fallback_reason: FallbackReason | None = None
    gate_reason: GateReason | None = None
    message: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_invariants(self) -> "TutorStepResponse":
        if not self.fallback_applied and self.fallback_reason is not None:
            raise ValueError("fallback_reason must be null when fallback_applied is false")
        if self.fallback_applied and self.fallback_reason is None:
            raise ValueError("fallback_reason is required when fallback_applied is true")

        if self.gate_decision == GateDecision.ALLOW:
            if self.gate_reason is not None:
                raise ValueError("gate_reason must be null when gate_decision is ALLOW")
            if self.fallback_applied and self.response_type != ResponseType.STATIC_HINT:
                raise ValueError("fallback on ALLOW must use STATIC_HINT")
        else:
            if self.gate_reason is None:
                raise ValueError("gate_reason is required for ABSTAIN and BLOCK")
            if self.fallback_applied:
                raise ValueError("fallback_applied must be false for ABSTAIN and BLOCK")

        if (
            self.gate_decision == GateDecision.BLOCK
            and self.response_type != ResponseType.PREREQ_POINTER
        ):
            raise ValueError("BLOCK must use PREREQ_POINTER")

        if self.mastery_granted and not (
            self.gate_decision == GateDecision.ALLOW and self.mastery_state == MasteryState.MASTERED
        ):
            raise ValueError(
                "mastery_granted may be true only when gate_decision is ALLOW "
                "and mastery_state is MASTERED"
            )

        return self


class InFlightResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(min_length=1)
    attempt_id: str = Field(min_length=1)
    status: Literal["IN_FLIGHT"] = "IN_FLIGHT"
    lease_token: str | None = None


class IdempotencyConflictResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(min_length=1)
    attempt_id: str = Field(min_length=1)
    error: Literal["IDEMPOTENCY_CONFLICT"] = "IDEMPOTENCY_CONFLICT"
