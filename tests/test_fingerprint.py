from __future__ import annotations

import copy
from pathlib import Path

import pytest

from safetutor_gate.contracts import compute_request_hmac
from safetutor_gate.db import (
    claim_idempotency,
    complete_attempt_atomic,
    connect,
    init_schema,
)


def _base_payload() -> dict[str, str]:
    return {
        "request_id": "req-1",
        "learner_id": "learner-1",
        "attempt_id": "att-1",
        "skill_id": "skill-1",
        "graph_version": "g-2026.12",
        "item_id": "item-1",
        "answer": "42",
        "prompt": "Solve 6 * 7",
    }


def test_request_id_only_change_preserves_fingerprint() -> None:
    secret = "test-secret-not-in-repo"
    p1 = _base_payload()
    p2 = {**p1, "request_id": "req-999"}

    assert compute_request_hmac(p1, secret=secret) == compute_request_hmac(p2, secret=secret)


@pytest.mark.parametrize(
    "field",
    [
        "learner_id",
        "attempt_id",
        "skill_id",
        "graph_version",
        "item_id",
        "answer",
        "prompt",
    ],
)
def test_changing_any_semantic_field_changes_fingerprint(field: str) -> None:
    secret = "test-secret-not-in-repo"
    base = _base_payload()
    mutated = copy.deepcopy(base)
    mutated[field] = f"{base[field]}-mutated"

    assert compute_request_hmac(base, secret=secret) != compute_request_hmac(mutated, secret=secret)


def test_different_secret_key_changes_fingerprint() -> None:
    payload = _base_payload()
    assert compute_request_hmac(payload, secret="secret-one") != compute_request_hmac(
        payload, secret="secret-two"
    )


@pytest.mark.parametrize("bad_secret", [None, "", "   "])
def test_missing_or_empty_secret_raises_without_fallback(bad_secret: str | None) -> None:
    payload = _base_payload()
    with pytest.raises(ValueError):
        compute_request_hmac(payload, secret=bad_secret)  # type: ignore[arg-type]


def test_complete_attempt_atomic_rejects_mismatched_request_hmac(tmp_path: Path) -> None:
    conn = connect(tmp_path / "gate.db")
    try:
        init_schema(conn)
        claim = claim_idempotency(
            conn,
            idempotency_key="idem-hmac-1",
            learner_id="learner-1",
            attempt_id="att-hmac-1",
            request_hmac="hmac-expected",
            lease_token="tok-hmac-1",
            lease_expires_at_utc="2026-12-31T11:00:00.000000Z",
            now_utc="2026-12-31T10:00:00.000000Z",
        )
        assert claim.status == "ACQUIRED"

        ok = complete_attempt_atomic(
            conn,
            idempotency_key="idem-hmac-1",
            learner_id="learner-1",
            attempt_id="att-hmac-1",
            request_hmac="hmac-wrong",
            lease_token="tok-hmac-1",
            response_payload={"request_id": "req-1", "attempt_id": "att-hmac-1"},
            skill_id="skill-1",
            correctness=1,
            gate_decision="ALLOW",
            gate_reason=None,
            policy_version_id="pol-1",
            record_evidence=True,
            now_utc="2026-12-31T10:01:00.000000Z",
        )
        assert ok is False
        assert conn.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM mastery_evidence").fetchone()[0] == 0
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM audit_events WHERE event_type = 'ATTEMPT_COMPLETED'"
            ).fetchone()[0]
            == 0
        )
    finally:
        conn.close()
