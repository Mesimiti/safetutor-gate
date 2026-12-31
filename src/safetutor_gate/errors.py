from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

_ALLOWED_LOC_FIELDS = frozenset(
    {
        "body",
        "query",
        "path",
        "header",
        "request_id",
        "attempt_id",
        "learner_id",
        "skill_id",
        "graph_version",
        "item_id",
        "answer",
        "prompt",
    }
)


def _sanitize_loc(loc: tuple[object, ...]) -> list[str]:
    sanitized: list[str] = []
    for part in loc:
        if isinstance(part, int):
            sanitized.append(str(part))
        elif isinstance(part, str) and part in _ALLOWED_LOC_FIELDS:
            sanitized.append(part)
    return sanitized


async def request_validation_error_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    _ = request
    issues: list[dict[str, object]] = []
    for err in exc.errors():
        raw_loc = err.get("loc", ())
        loc = raw_loc if isinstance(raw_loc, tuple) else ()
        issues.append(
            {
                "loc": _sanitize_loc(loc),
                "type": str(err.get("type", "validation_error")),
            }
        )
    return JSONResponse(
        status_code=422,
        content={
            "error": "VALIDATION_ERROR",
            "issues": issues,
        },
    )


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(RequestValidationError, request_validation_error_handler)
