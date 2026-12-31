from fastapi import FastAPI

from safetutor_gate.contracts import (
    GateDecision,
    GateReason,
    MasteryState,
    ResponseType,
    TutorStepRequest,
    TutorStepResponse,
)
from safetutor_gate.errors import register_exception_handlers


def create_app() -> FastAPI:
    app = FastAPI(title="SafeTutor Gate", version="0.1.0")
    register_exception_handlers(app)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/tutor-step", response_model=TutorStepResponse)
    def tutor_step(payload: TutorStepRequest) -> TutorStepResponse:
        return TutorStepResponse(
            request_id=payload.request_id,
            attempt_id=payload.attempt_id,
            gate_decision=GateDecision.ABSTAIN,
            response_type=ResponseType.STATIC_HINT,
            mastery_state=MasteryState.UNKNOWN,
            mastery_granted=False,
            fallback_applied=False,
            fallback_reason=None,
            gate_reason=GateReason.NOT_IMPLEMENTED,
            message="Tutor step gating is not yet implemented.",
        )

    return app


app = create_app()
