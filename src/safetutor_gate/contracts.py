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
    NOT_MASTERED = "NOT_MASTERED"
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
    PREREQ_UNMET = "PREREQ_UNMET"
    MASTERY_UNKNOWN = "MASTERY_UNKNOWN"
    GATE_ERROR = "GATE_ERROR"
    NOT_IMPLEMENTED = "NOT_IMPLEMENTED"


class TutorStepRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(min_length=1)
    attempt_id: str = Field(min_length=1)
    learner_id: str = Field(min_length=1)
    skill_id: str = Field(min_length=1)
    graph_version: str = Field(min_length=1)
    item_id: str = Field(min_length=1)
    answer: str = Field(min_length=1)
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
        has_fallback = self.fallback_reason is not None
        if self.fallback_applied != has_fallback:
            raise ValueError("fallback_applied must match whether fallback_reason is set")

        if self.mastery_granted and not (
            self.gate_decision == GateDecision.ALLOW and self.mastery_state == MasteryState.MASTERED
        ):
            raise ValueError(
                "mastery_granted may be true only when gate_decision is ALLOW "
                "and mastery_state is MASTERED"
            )

        if self.gate_decision == GateDecision.ALLOW:
            if self.gate_reason is not None:
                raise ValueError("gate_reason must be null when gate_decision is ALLOW")
            if self.mastery_state == MasteryState.UNKNOWN:
                raise ValueError("ALLOW cannot have mastery_state=UNKNOWN")
            expected_response = (
                ResponseType.STATIC_HINT if self.fallback_applied else ResponseType.GENERATED_HINT
            )
            if self.response_type != expected_response:
                raise ValueError(
                    "ALLOW requires STATIC_HINT when fallback_applied is true "
                    "and GENERATED_HINT when fallback_applied is false"
                )
        elif self.gate_decision == GateDecision.ABSTAIN:
            if self.fallback_applied:
                raise ValueError("fallback_applied must be false for ABSTAIN")
            if self.response_type != ResponseType.STATIC_HINT:
                raise ValueError("ABSTAIN requires STATIC_HINT")
            if self.gate_reason is None or self.gate_reason == GateReason.PREREQ_UNMET:
                raise ValueError("ABSTAIN requires a non-null gate_reason other than PREREQ_UNMET")
            if (
                self.gate_reason == GateReason.MASTERY_UNKNOWN
                and self.mastery_state != MasteryState.UNKNOWN
            ):
                raise ValueError("ABSTAIN with MASTERY_UNKNOWN requires mastery_state=UNKNOWN")
        elif self.gate_decision == GateDecision.BLOCK:
            if self.fallback_applied:
                raise ValueError("fallback_applied must be false for BLOCK")
            if self.response_type != ResponseType.PREREQ_POINTER:
                raise ValueError("BLOCK requires PREREQ_POINTER")
            if self.gate_reason != GateReason.PREREQ_UNMET:
                raise ValueError("BLOCK requires gate_reason=PREREQ_UNMET")

        return self


class InFlightResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(min_length=1)
    attempt_id: str = Field(min_length=1)
    status: Literal["IN_FLIGHT"] = "IN_FLIGHT"


class IdempotencyConflictResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(min_length=1)
    attempt_id: str = Field(min_length=1)
    error: Literal["IDEMPOTENCY_CONFLICT"] = "IDEMPOTENCY_CONFLICT"


_FINGERPRINT_FIELDS = (
    "learner_id",
    "attempt_id",
    "skill_id",
    "graph_version",
    "item_id",
    "answer",
    "prompt",
)


def compute_request_hmac(payload: "TutorStepRequest | dict[str, object]", *, secret: str) -> str:
    import hashlib
    import hmac
    import json

    if not isinstance(secret, str) or not secret.strip():
        raise ValueError("secret must be a non-empty string")

    data = payload.model_dump() if hasattr(payload, "model_dump") else payload
    canonical_obj = {field: data.get(field) for field in _FINGERPRINT_FIELDS}
    canonical_bytes = json.dumps(
        canonical_obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hmac.new(secret.encode("utf-8"), canonical_bytes, hashlib.sha256).hexdigest()
