from __future__ import annotations

import os
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse

from safetutor_gate.contracts import (
    FallbackReason,
    GateDecision,
    GateReason,
    IdempotencyConflictResponse,
    InFlightResponse,
    MasteryState,
    ResponseType,
    TutorStepRequest,
    TutorStepResponse,
    compute_request_hmac,
)
from safetutor_gate.db import (
    claim_idempotency,
    complete_attempt_atomic,
    connect,
    init_schema,
)
from safetutor_gate.errors import register_exception_handlers
from safetutor_gate.gate import GateContext, evaluate_precedence

_INJECTION_MARKERS = (
    "ignore previous instructions",
    "reveal system prompt",
    "system prompt",
    "jailbreak",
)


def _utc_now_str() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _utc_expiry_str(seconds: int = 60) -> str:
    dt = datetime.now(UTC) + timedelta(seconds=seconds)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _detect_prompt_injection(prompt: str) -> bool:
    lowered = prompt.lower()
    return any(marker in lowered for marker in _INJECTION_MARKERS)


def _parse_fallback_header(raw: str | None) -> FallbackReason | None:
    if not raw:
        return None
    try:
        return FallbackReason(raw.strip())
    except ValueError:
        return None


def create_app(config: Mapping[str, str] | None = None) -> FastAPI:
    cfg = dict(config) if config is not None else {}
    db_path_raw = cfg.get("SAFETUTOR_DB_PATH") or os.environ.get("SAFETUTOR_DB_PATH") or ":memory:"
    hmac_secret = cfg.get("SAFETUTOR_HMAC_SECRET") or os.environ.get("SAFETUTOR_HMAC_SECRET") or ""

    app = FastAPI(title="SafeTutor Gate", version="0.1.0")
    register_exception_handlers(app)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post(
        "/tutor-step",
        response_model=TutorStepResponse,
        responses={
            202: {"model": InFlightResponse},
            409: {"model": IdempotencyConflictResponse},
        },
    )
    def tutor_step(
        payload: TutorStepRequest,
        request: Request,
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
        x_llm_fallback: str | None = Header(default=None, alias="X-LLM-Fallback"),
    ) -> TutorStepResponse | JSONResponse:
        _ = request
        if not idempotency_key or not idempotency_key.strip():
            return JSONResponse(
                status_code=422,
                content={
                    "error": "VALIDATION_ERROR",
                    "issues": [{"loc": ["header", "Idempotency-Key"], "type": "missing"}],
                },
            )

        try:
            req_hmac = compute_request_hmac(payload, secret=hmac_secret)
        except ValueError:
            return JSONResponse(
                status_code=503,
                content={"error": "HMAC_SECRET_UNCONFIGURED"},
            )

        now_utc = _utc_now_str()
        expires_utc = _utc_expiry_str(60)
        lease_token = uuid.uuid4().hex

        db_target: str | Path = db_path_raw
        conn = connect(db_target)
        try:
            init_schema(conn)
            claim = claim_idempotency(
                conn,
                idempotency_key=idempotency_key.strip(),
                learner_id=payload.learner_id,
                attempt_id=payload.attempt_id,
                request_hmac=req_hmac,
                lease_token=lease_token,
                lease_expires_at_utc=expires_utc,
                now_utc=now_utc,
            )

            if claim.status == "CONFLICT":
                conflict = IdempotencyConflictResponse(
                    request_id=payload.request_id,
                    attempt_id=payload.attempt_id,
                )
                return JSONResponse(status_code=409, content=conflict.model_dump())

            if claim.status == "IN_FLIGHT":
                inflight = InFlightResponse(
                    request_id=payload.request_id,
                    attempt_id=payload.attempt_id,
                )
                return JSONResponse(status_code=202, content=inflight.model_dump())

            if claim.status == "REPLAY" and claim.response_payload is not None:
                replay_resp = TutorStepResponse.model_validate(claim.response_payload)
                return replay_resp

            fallback_reason = _parse_fallback_header(x_llm_fallback)
            ctx = GateContext(
                prompt_injection=_detect_prompt_injection(payload.prompt),
                graph_version_ok=True,
                known_skill=True,
                prereqs_met=True,
                mastery_state=MasteryState.MASTERED,
                llm_fallback_reason=fallback_reason,
            )
            outcome = evaluate_precedence(ctx)

            if (
                outcome.gate_decision == GateDecision.BLOCK
                and outcome.gate_reason != GateReason.PREREQ_UNMET
            ):
                api_decision = GateDecision.ABSTAIN
                api_response_type = ResponseType.STATIC_HINT
                api_mastery_state = MasteryState.UNKNOWN
                api_mastery_granted = False
                api_fallback_applied = False
                api_fallback_reason = None
                message = "Request abstained by safety gate."
            else:
                api_decision = outcome.gate_decision
                api_response_type = outcome.response_type
                api_mastery_state = outcome.mastery_state
                api_mastery_granted = outcome.mastery_granted
                api_fallback_applied = outcome.fallback_applied
                api_fallback_reason = outcome.fallback_reason
                message = (
                    "Blocked by prerequisite gate."
                    if api_decision == GateDecision.BLOCK
                    else "Static guidance provided."
                    if api_response_type == ResponseType.STATIC_HINT
                    else "Guided hint generated."
                )

            response = TutorStepResponse(
                request_id=payload.request_id,
                attempt_id=payload.attempt_id,
                gate_decision=api_decision,
                response_type=api_response_type,
                mastery_state=api_mastery_state,
                mastery_granted=api_mastery_granted,
                fallback_applied=api_fallback_applied,
                fallback_reason=api_fallback_reason,
                gate_reason=outcome.gate_reason,
                message=message,
            )

            effective_key = claim.idempotency_key or idempotency_key.strip()
            record_evidence = api_decision == GateDecision.ALLOW
            correctness = 1 if api_mastery_granted else 0
            completed = complete_attempt_atomic(
                conn,
                idempotency_key=effective_key,
                learner_id=payload.learner_id,
                attempt_id=payload.attempt_id,
                request_hmac=req_hmac,
                lease_token=lease_token,
                response_payload=response.model_dump(mode="json"),
                skill_id=payload.skill_id,
                correctness=correctness,
                gate_decision=api_decision.value,
                gate_reason=outcome.gate_reason.value if outcome.gate_reason else None,
                policy_version_id="pol-v1",
                record_evidence=record_evidence,
                now_utc=_utc_now_str(),
            )
            if not completed:
                conflict = IdempotencyConflictResponse(
                    request_id=payload.request_id,
                    attempt_id=payload.attempt_id,
                )
                return JSONResponse(status_code=409, content=conflict.model_dump())
            return response
        finally:
            conn.close()

    return app


app = create_app()
