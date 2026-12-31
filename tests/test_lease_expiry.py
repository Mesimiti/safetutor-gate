from __future__ import annotations

import sqlite3
from pathlib import Path

from safetutor_gate.db import (
    claim_idempotency,
    complete_attempt_atomic,
    connect,
    init_schema,
)


def test_expired_lease_cannot_be_completed_with_stale_token(tmp_path: Path) -> None:
    db_path = tmp_path / "gate_d4.db"
    conn = connect(db_path)
    try:
        init_schema(conn)
        claim = claim_idempotency(
            conn,
            idempotency_key="idem-exp-1",
            learner_id="learner-1",
            attempt_id="att-exp-1",
            request_hmac="hmac-1",
            lease_token="old-token-secret",
            lease_expires_at_utc="2027-01-01T00:00:01.000000Z",
            now_utc="2027-01-01T00:00:00.000000Z",
        )
        assert claim.status == "ACQUIRED"

        # Simulate takeover after lease expiry using a new token
        takeover = claim_idempotency(
            conn,
            idempotency_key="idem-exp-1",
            learner_id="learner-1",
            attempt_id="att-exp-1",
            request_hmac="hmac-1",
            lease_token="new-token-secret",
            lease_expires_at_utc="2027-01-01T00:05:00.000000Z",
            now_utc="2027-01-01T00:02:00.000000Z",
        )
        assert takeover.status == "ACQUIRED"
        assert takeover.idempotency_key == "idem-exp-1"

        # Old worker must be rejected
        stale_done = complete_attempt_atomic(
            conn,
            idempotency_key="idem-exp-1",
            learner_id="learner-1",
            attempt_id="att-exp-1",
            request_hmac="hmac-1",
            lease_token="old-token-secret",
            response_payload={"status": "stale"},
            skill_id="skill-1",
            correctness=0,
            gate_decision="ABSTAIN",
            gate_reason="MASTERY_UNKNOWN",
            policy_version_id="pol-v1",
            record_evidence=False,
            now_utc="2027-01-01T00:02:05.000000Z",
        )
        assert not stale_done

        # Current owner completes cleanly
        fresh_done = complete_attempt_atomic(
            conn,
            idempotency_key="idem-exp-1",
            learner_id="learner-1",
            attempt_id="att-exp-1",
            request_hmac="hmac-1",
            lease_token="new-token-secret",
            response_payload={
                "request_id": "req-1",
                "attempt_id": "att-exp-1",
                "gate_decision": "ALLOW",
                "response_type": "GENERATED_HINT",
                "mastery_state": "MASTERED",
                "mastery_granted": True,
                "fallback_applied": False,
                "fallback_reason": None,
                "gate_reason": None,
                "message": "ok",
            },
            skill_id="skill-1",
            correctness=1,
            gate_decision="ALLOW",
            gate_reason=None,
            policy_version_id="pol-v1",
            record_evidence=True,
            now_utc="2027-01-01T00:02:06.000000Z",
        )
        assert fresh_done

        # Double completion with same token must be rejected
        duplicate_done = complete_attempt_atomic(
            conn,
            idempotency_key="idem-exp-1",
            learner_id="learner-1",
            attempt_id="att-exp-1",
            request_hmac="hmac-1",
            lease_token="new-token-secret",
            response_payload={"status": "dup"},
            skill_id="skill-1",
            correctness=1,
            gate_decision="ALLOW",
            gate_reason=None,
            policy_version_id="pol-v1",
            record_evidence=True,
            now_utc="2027-01-01T00:02:07.000000Z",
        )
        assert not duplicate_done
    finally:
        conn.close()


def test_competing_takeover_and_audit_redaction(tmp_path: Path) -> None:
    db_path = tmp_path / "gate_d4_race.db"
    conn = connect(db_path)
    try:
        init_schema(conn)
        c1 = claim_idempotency(
            conn,
            idempotency_key="idem-race-1",
            learner_id="learner-1",
            attempt_id="att-race-1",
            request_hmac="hmac-race",
            lease_token="token-owner-1",
            lease_expires_at_utc="2027-01-01T00:00:01.000000Z",
            now_utc="2027-01-01T00:00:00.000000Z",
        )
        assert c1.status == "ACQUIRED"

        # First takeover after expiry succeeds and sets new unexpired lease
        t1 = claim_idempotency(
            conn,
            idempotency_key="idem-race-1",
            learner_id="learner-1",
            attempt_id="att-race-1",
            request_hmac="hmac-race",
            lease_token="token-owner-2",
            lease_expires_at_utc="2027-01-01T00:05:00.000000Z",
            now_utc="2027-01-01T00:02:00.000000Z",
        )
        assert t1.status == "ACQUIRED"
        assert t1.idempotency_key == "idem-race-1"

        # Second takeover while unexpired must not steal ownership
        t2 = claim_idempotency(
            conn,
            idempotency_key="idem-race-1",
            learner_id="learner-1",
            attempt_id="att-race-1",
            request_hmac="hmac-race",
            lease_token="token-owner-3",
            lease_expires_at_utc="2027-01-01T00:06:00.000000Z",
            now_utc="2027-01-01T00:02:10.000000Z",
        )
        assert t2.status in ("IN_FLIGHT", "CONFLICT")

        raw = sqlite3.connect(db_path)
        try:
            audit_rows = raw.execute("SELECT payload_json FROM audit_events").fetchall()
            joined = "\n".join(str(r[0]) for r in audit_rows)
            for secret_token in ("token-owner-1", "token-owner-2", "token-owner-3"):
                assert secret_token not in joined
        finally:
            raw.close()
    finally:
        conn.close()
