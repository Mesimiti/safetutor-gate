from pathlib import Path

from safetutor_gate.db import claim_idempotency, complete_attempt_atomic, connect, init_schema


def test_pragmas_and_schema(tmp_path: Path) -> None:
    conn = connect(tmp_path / "gate.db")
    try:
        init_schema(conn)
        journal_mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        rec_triggers = conn.execute("PRAGMA recursive_triggers;").fetchone()[0]
        assert str(journal_mode).lower() == "wal"
        assert int(rec_triggers) == 1
    finally:
        conn.close()


def test_lease_completion_requires_matching_token_and_records_evidence_once(tmp_path: Path) -> None:
    conn = connect(tmp_path / "gate.db")
    try:
        init_schema(conn)
        claim = claim_idempotency(
            conn,
            idempotency_key="idem-1",
            learner_id="learner-1",
            attempt_id="att-1",
            request_hmac="hmac-1",
            lease_token="tok-valid",
            now_utc="2026-12-31T13:30:00.000001Z",
        )
        assert claim.status == "ACQUIRED"

        # Mismatched lease token must not complete or write evidence
        wrong_complete = complete_attempt_atomic(
            conn,
            idempotency_key="idem-1",
            learner_id="learner-1",
            attempt_id="att-1",
            request_hmac="hmac-1",
            lease_token="tok-wrong",
            response_payload={"request_id": "req-1", "attempt_id": "att-1"},
            skill_id="skill-1",
            gate_decision="ALLOW",
            gate_reason=None,
            record_evidence=True,
            now_utc="2026-12-31T13:30:01.000001Z",
        )
        assert wrong_complete is False

        ok = complete_attempt_atomic(
            conn,
            idempotency_key="idem-1",
            learner_id="learner-1",
            attempt_id="att-1",
            request_hmac="hmac-1",
            lease_token="tok-valid",
            response_payload={"request_id": "req-1", "attempt_id": "att-1"},
            skill_id="skill-1",
            gate_decision="ALLOW",
            gate_reason=None,
            record_evidence=True,
            now_utc="2026-12-31T13:30:02.000001Z",
        )
        assert ok is True

        replay = claim_idempotency(
            conn,
            idempotency_key="idem-1",
            learner_id="learner-1",
            attempt_id="att-1",
            request_hmac="hmac-1",
            lease_token="tok-replay",
            now_utc="2026-12-31T13:30:03.000001Z",
        )
        assert replay.status == "REPLAY"
        assert replay.response_payload == {"request_id": "req-1", "attempt_id": "att-1"}

        ev_count = conn.execute("SELECT COUNT(*) FROM mastery_evidence").fetchone()[0]
        assert ev_count == 1
    finally:
        conn.close()


def test_conflict_and_in_flight_states(tmp_path: Path) -> None:
    conn = connect(tmp_path / "gate.db")
    try:
        init_schema(conn)
        first = claim_idempotency(
            conn,
            idempotency_key="idem-2",
            learner_id="learner-1",
            attempt_id="att-2",
            request_hmac="hmac-a",
            lease_token="tok-1",
            now_utc="2026-12-31T13:30:00.000001Z",
        )
        assert first.status == "ACQUIRED"

        inflight = claim_idempotency(
            conn,
            idempotency_key="idem-2",
            learner_id="learner-1",
            attempt_id="att-2",
            request_hmac="hmac-a",
            lease_token="tok-2",
            now_utc="2026-12-31T13:30:01.000001Z",
        )
        assert inflight.status == "IN_FLIGHT"

        conflict = claim_idempotency(
            conn,
            idempotency_key="idem-2",
            learner_id="learner-1",
            attempt_id="att-2",
            request_hmac="hmac-different",
            lease_token="tok-3",
            now_utc="2026-12-31T13:30:02.000001Z",
        )
        assert conflict.status == "CONFLICT"
    finally:
        conn.close()
