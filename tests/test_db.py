import sqlite3
from pathlib import Path

import pytest

from safetutor_gate.db import (
    claim_idempotency,
    complete_attempt_atomic,
    connect,
    init_schema,
    set_active_policy,
)


def test_pragmas_and_schema(tmp_path: Path) -> None:
    conn = connect(tmp_path / "gate.db")
    try:
        init_schema(conn)
        assert str(conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower() == "wal"
        assert int(conn.execute("PRAGMA recursive_triggers;").fetchone()[0]) == 1
    finally:
        conn.close()


def test_mismatch_expired_lease_returns_conflict_no_takeover(tmp_path: Path) -> None:
    conn = connect(tmp_path / "gate.db")
    try:
        init_schema(conn)
        first = claim_idempotency(
            conn,
            idempotency_key="idem-1",
            learner_id="learner-1",
            attempt_id="att-1",
            request_hmac="hmac-1",
            lease_token="tok-1",
            lease_expires_at_utc="2026-12-31T10:00:00.000000Z",
            now_utc="2026-12-31T09:59:00.000000Z",
        )
        assert first.status == "ACQUIRED"

        conflict = claim_idempotency(
            conn,
            idempotency_key="idem-1",
            learner_id="learner-1",
            attempt_id="att-1",
            request_hmac="hmac-2",
            lease_token="tok-2",
            lease_expires_at_utc="2026-12-31T11:00:00.000000Z",
            now_utc="2026-12-31T10:05:00.000000Z",
        )
        assert conflict.status == "CONFLICT"
        assert conn.execute("SELECT lease_token FROM idempotency_leases").fetchone()[0] == "tok-1"
    finally:
        conn.close()


def test_new_key_same_learner_attempt_while_inflight_blocked(tmp_path: Path) -> None:
    conn = connect(tmp_path / "gate.db")
    try:
        init_schema(conn)
        first = claim_idempotency(
            conn,
            idempotency_key="idem-a",
            learner_id="learner-1",
            attempt_id="att-1",
            request_hmac="hmac-1",
            lease_token="tok-1",
            lease_expires_at_utc="2026-12-31T11:00:00.000000Z",
            now_utc="2026-12-31T10:00:00.000000Z",
        )
        assert first.status == "ACQUIRED"

        second = claim_idempotency(
            conn,
            idempotency_key="idem-b",
            learner_id="learner-1",
            attempt_id="att-1",
            request_hmac="hmac-1",
            lease_token="tok-2",
            lease_expires_at_utc="2026-12-31T11:00:00.000000Z",
            now_utc="2026-12-31T10:01:00.000000Z",
        )
        assert second.status == "IN_FLIGHT"
    finally:
        conn.close()


def test_expired_lease_takeover_and_stale_completion_noop(tmp_path: Path) -> None:
    conn = connect(tmp_path / "gate.db")
    try:
        init_schema(conn)
        first = claim_idempotency(
            conn,
            idempotency_key="idem-1",
            learner_id="learner-1",
            attempt_id="att-1",
            request_hmac="hmac-1",
            lease_token="tok-old",
            lease_expires_at_utc="2026-12-31T10:00:00.000000Z",
            now_utc="2026-12-31T09:59:00.000000Z",
        )
        assert first.status == "ACQUIRED"

        takeover = claim_idempotency(
            conn,
            idempotency_key="idem-1",
            learner_id="learner-1",
            attempt_id="att-1",
            request_hmac="hmac-1",
            lease_token="tok-new",
            lease_expires_at_utc="2026-12-31T11:00:00.000000Z",
            now_utc="2026-12-31T10:05:00.000000Z",
        )
        assert takeover.status == "ACQUIRED"
        assert takeover.lease_token == "tok-new"

        stale_ok = complete_attempt_atomic(
            conn,
            idempotency_key="idem-1",
            learner_id="learner-1",
            attempt_id="att-1",
            request_hmac="hmac-1",
            lease_token="tok-old",
            response_payload={"request_id": "req-old", "attempt_id": "att-1"},
            skill_id="skill-1",
            correctness=1,
            gate_decision="ALLOW",
            gate_reason=None,
            policy_version_id="pol-1",
            record_evidence=True,
            now_utc="2026-12-31T10:06:00.000000Z",
        )
        assert stale_ok is False
        assert conn.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM mastery_evidence").fetchone()[0] == 0
    finally:
        conn.close()


def test_rollback_on_failure_and_cross_learner_attempt_reuse(tmp_path: Path) -> None:
    conn = connect(tmp_path / "gate.db")
    try:
        init_schema(conn)
        for learner in ("learner-1", "learner-2"):
            claim = claim_idempotency(
                conn,
                idempotency_key=f"idem-{learner}",
                learner_id=learner,
                attempt_id="shared-attempt",
                request_hmac="hmac-1",
                lease_token=f"tok-{learner}",
                lease_expires_at_utc="2026-12-31T11:00:00.000000Z",
                now_utc="2026-12-31T10:00:00.000000Z",
            )
            assert claim.status == "ACQUIRED"

        with pytest.raises(RuntimeError):
            complete_attempt_atomic(
                conn,
                idempotency_key="idem-learner-1",
                learner_id="learner-1",
                attempt_id="shared-attempt",
                request_hmac="hmac-1",
                lease_token="tok-learner-1",
                response_payload={"request_id": "req-1", "attempt_id": "shared-attempt"},
                skill_id="skill-1",
                correctness=1,
                gate_decision="ALLOW",
                gate_reason=None,
                policy_version_id="pol-1",
                record_evidence=True,
                now_utc="2026-12-31T10:01:00.000000Z",
                fail_before_commit=True,
            )

        assert conn.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM mastery_evidence").fetchone()[0] == 0
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM audit_events WHERE event_type = 'ATTEMPT_COMPLETED'"
            ).fetchone()[0]
            == 0
        )

        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO mastery_evidence (
                    learner_id, attempt_id, skill_id, correctness, gate_decision, gate_reason, recorded_at_utc
                ) VALUES ('learner-1', 'att-x', 'skill-1', 0, 'ABSTAIN', 'GATE_ERROR', '2026-12-31T10:02:00.000000Z')
                """
            )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO mastery_evidence (
                    learner_id, attempt_id, skill_id, correctness, gate_decision, gate_reason, recorded_at_utc
                ) VALUES ('learner-1', 'att-y', 'skill-1', 0, 'BLOCK', 'MASTERY_UNKNOWN', '2026-12-31T10:03:00.000000Z')
                """
            )
    finally:
        conn.close()


def test_abstain_mastery_unknown_records_evidence(tmp_path: Path) -> None:
    conn = connect(tmp_path / "gate.db")
    try:
        init_schema(conn)
        claim = claim_idempotency(
            conn,
            idempotency_key="idem-cold-1",
            learner_id="learner-cold",
            attempt_id="att-cold-1",
            request_hmac="hmac-cold-1",
            lease_token="tok-cold-1",
            lease_expires_at_utc="2026-12-31T11:00:00.000000Z",
            now_utc="2026-12-31T10:00:00.000000Z",
        )
        assert claim.status == "ACQUIRED"

        ok = complete_attempt_atomic(
            conn,
            idempotency_key="idem-cold-1",
            learner_id="learner-cold",
            attempt_id="att-cold-1",
            request_hmac="hmac-cold-1",
            lease_token="tok-cold-1",
            response_payload={"request_id": "req-cold-1", "attempt_id": "att-cold-1"},
            skill_id="skill-1",
            correctness=0,
            gate_decision="ABSTAIN",
            gate_reason="MASTERY_UNKNOWN",
            policy_version_id="pol-1",
            record_evidence=True,
            now_utc="2026-12-31T10:01:00.000000Z",
        )
        assert ok is True
        ev_count = conn.execute(
            "SELECT COUNT(*) FROM mastery_evidence WHERE learner_id = 'learner-cold' AND attempt_id = 'att-cold-1'"
        ).fetchone()[0]
        assert ev_count == 1
    finally:
        conn.close()


@pytest.mark.parametrize(
    ("gate_decision", "gate_reason"),
    [
        ("ABSTAIN", None),
        ("ALLOW", "GATE_ERROR"),
    ],
)
def test_mastery_evidence_check_rejects_invalid_combinations(
    tmp_path: Path,
    gate_decision: str,
    gate_reason: str | None,
) -> None:
    conn = connect(tmp_path / "gate.db")
    try:
        init_schema(conn)
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO mastery_evidence (
                    learner_id, attempt_id, skill_id, correctness, gate_decision, gate_reason, recorded_at_utc
                ) VALUES ('learner-chk', 'att-chk', 'skill-1', 1, ?, ?, '2026-12-31T10:00:00.000000Z')
                """,
                (gate_decision, gate_reason),
            )
    finally:
        conn.close()


def test_expired_lease_takeover_with_new_key_can_complete(tmp_path: Path) -> None:
    conn = connect(tmp_path / "gate.db")
    try:
        init_schema(conn)
        first = claim_idempotency(
            conn,
            idempotency_key="idem-old",
            learner_id="learner-tk",
            attempt_id="att-tk",
            request_hmac="hmac-tk",
            lease_token="tok-old",
            lease_expires_at_utc="2026-12-31T10:00:00.000000Z",
            now_utc="2026-12-31T09:59:00.000000Z",
        )
        assert first.status == "ACQUIRED"

        takeover = claim_idempotency(
            conn,
            idempotency_key="idem-new",
            learner_id="learner-tk",
            attempt_id="att-tk",
            request_hmac="hmac-tk",
            lease_token="tok-new",
            lease_expires_at_utc="2026-12-31T11:00:00.000000Z",
            now_utc="2026-12-31T10:05:00.000000Z",
        )
        assert takeover.status == "ACQUIRED"
        assert takeover.lease_token == "tok-new"

        assert takeover.idempotency_key == "idem-old"
        ok = complete_attempt_atomic(
            conn,
            idempotency_key=takeover.idempotency_key or "idem-old",
            learner_id="learner-tk",
            attempt_id="att-tk",
            request_hmac="hmac-tk",
            lease_token="tok-new",
            response_payload={"request_id": "req-new", "attempt_id": "att-tk"},
            skill_id="skill-1",
            correctness=1,
            gate_decision="ALLOW",
            gate_reason=None,
            policy_version_id="pol-1",
            record_evidence=True,
            now_utc="2026-12-31T10:06:00.000000Z",
        )
        assert ok is True
        assert conn.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM mastery_evidence").fetchone()[0] == 1
    finally:
        conn.close()


def test_mastery_evidence_correctness_check_and_roundtrip(tmp_path: Path) -> None:
    conn = connect(tmp_path / "gate.db")
    try:
        init_schema(conn)
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO mastery_evidence (
                    learner_id, attempt_id, skill_id, correctness, gate_decision, gate_reason, recorded_at_utc
                ) VALUES ('learner-c', 'att-c1', 'skill-1', 2, 'ALLOW', NULL, '2026-12-31T10:00:00.000000Z')
                """
            )
        claim = claim_idempotency(
            conn,
            idempotency_key="idem-c2",
            learner_id="learner-c",
            attempt_id="att-c2",
            request_hmac="hmac-c2",
            lease_token="tok-c2",
            lease_expires_at_utc="2026-12-31T11:00:00.000000Z",
            now_utc="2026-12-31T10:00:00.000000Z",
        )
        assert claim.status == "ACQUIRED"
        ok = complete_attempt_atomic(
            conn,
            idempotency_key="idem-c2",
            learner_id="learner-c",
            attempt_id="att-c2",
            request_hmac="hmac-c2",
            lease_token="tok-c2",
            response_payload={"request_id": "req-c2", "attempt_id": "att-c2"},
            skill_id="skill-1",
            correctness=0,
            gate_decision="ALLOW",
            gate_reason=None,
            policy_version_id="pol-1",
            record_evidence=True,
            now_utc="2026-12-31T10:01:00.000000Z",
        )
        assert ok is True
        row = conn.execute(
            "SELECT correctness FROM mastery_evidence WHERE learner_id = 'learner-c' AND attempt_id = 'att-c2'"
        ).fetchone()
        assert row["correctness"] == 0
    finally:
        conn.close()


def test_policy_versions_immutable_and_active_pointer_audited(tmp_path: Path) -> None:
    conn = connect(tmp_path / "gate.db")
    try:
        init_schema(conn)
        conn.execute(
            "INSERT INTO policy_versions (version_id, created_at_utc) VALUES ('pol-1', '2026-12-31T10:00:00Z')"
        )
        conn.execute(
            "INSERT INTO policy_versions (version_id, created_at_utc) VALUES ('pol-2', '2026-12-31T10:01:00Z')"
        )

        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "UPDATE policy_versions SET created_at_utc = 'x' WHERE version_id = 'pol-1'"
            )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("DELETE FROM policy_versions WHERE version_id = 'pol-1'")

        set_active_policy(conn, version_id="pol-1", now_utc="2026-12-31T10:02:00Z")
        set_active_policy(conn, version_id="pol-2", now_utc="2026-12-31T10:03:00Z")

        active = conn.execute("SELECT version_id FROM active_policy WHERE id = 1").fetchone()
        assert active["version_id"] == "pol-2"

        flips = conn.execute(
            "SELECT policy_version_id, payload_json FROM audit_events WHERE event_type = 'POLICY_POINTER_FLIPPED' ORDER BY id"
        ).fetchall()
        assert len(flips) == 2
        assert flips[0]["policy_version_id"] == "pol-1"
        assert flips[1]["policy_version_id"] == "pol-2"
    finally:
        conn.close()


def test_claim_split_key_attempt_collision_and_audit_immutability(tmp_path: Path) -> None:
    conn = connect(tmp_path / "gate.db")
    try:
        init_schema(conn)
        first = claim_idempotency(
            conn,
            idempotency_key="idem-a",
            learner_id="learner-a",
            attempt_id="att-a",
            request_hmac="hmac-a",
            lease_token="tok-a",
            lease_expires_at_utc="2026-12-31T10:00:00.000000Z",
            now_utc="2026-12-31T09:59:00.000000Z",
        )
        assert first.status == "ACQUIRED"

        # Distinct key + distinct attempt establishes a second lease row for split testing.
        second = claim_idempotency(
            conn,
            idempotency_key="idem-b",
            learner_id="learner-a",
            attempt_id="att-b",
            request_hmac="hmac-b",
            lease_token="tok-b",
            lease_expires_at_utc="2026-12-31T11:00:00.000000Z",
            now_utc="2026-12-31T10:00:00.000000Z",
        )
        assert second.status == "ACQUIRED"

        # Key matches existing row (idem-a -> att-a), attempt matches another row (att-b) -> 409 CONFLICT.
        split = claim_idempotency(
            conn,
            idempotency_key="idem-a",
            learner_id="learner-a",
            attempt_id="att-b",
            request_hmac="hmac-a",
            lease_token="tok-split",
            lease_expires_at_utc="2026-12-31T11:00:00.000000Z",
            now_utc="2026-12-31T10:01:00.000000Z",
        )
        assert split.status == "CONFLICT"

        # Takeover logs LEASE_TAKEOVER without leaking lease_token in payload_json.
        takeover = claim_idempotency(
            conn,
            idempotency_key="idem-a-v2",
            learner_id="learner-a",
            attempt_id="att-a",
            request_hmac="hmac-a",
            lease_token="tok-a-v2",
            lease_expires_at_utc="2026-12-31T11:30:00.000000Z",
            now_utc="2026-12-31T10:05:00.000000Z",
        )
        assert takeover.status == "ACQUIRED"

        audit_row = conn.execute(
            "SELECT id, payload_json FROM audit_events WHERE event_type = 'LEASE_TAKEOVER' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert audit_row is not None
        assert "tok-a-v2" not in audit_row["payload_json"]
        assert "lease_token" not in audit_row["payload_json"]

        # audit_events rejects UPDATE and DELETE.
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "UPDATE audit_events SET event_type = 'TAMPERED' WHERE id = ?", (audit_row["id"],)
            )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("DELETE FROM audit_events WHERE id = ?", (audit_row["id"],))
    finally:
        conn.close()


def test_takeover_preserves_old_key_against_reuse(tmp_path: Path) -> None:
    conn = connect(tmp_path / "gate.db")
    try:
        init_schema(conn)
        first = claim_idempotency(
            conn,
            idempotency_key="idem-old-keep",
            learner_id="learner-keep",
            attempt_id="att-keep-1",
            request_hmac="hmac-keep-1",
            lease_token="tok-keep-1",
            lease_expires_at_utc="2026-12-31T10:00:00.000000Z",
            now_utc="2026-12-31T09:59:00.000000Z",
        )
        assert first.status == "ACQUIRED"

        takeover = claim_idempotency(
            conn,
            idempotency_key="idem-new-keep",
            learner_id="learner-keep",
            attempt_id="att-keep-1",
            request_hmac="hmac-keep-1",
            lease_token="tok-keep-2",
            lease_expires_at_utc="2026-12-31T11:00:00.000000Z",
            now_utc="2026-12-31T10:05:00.000000Z",
        )
        assert takeover.status == "ACQUIRED"

        reused_old = claim_idempotency(
            conn,
            idempotency_key="idem-old-keep",
            learner_id="learner-keep",
            attempt_id="att-keep-2",
            request_hmac="hmac-keep-2",
            lease_token="tok-keep-3",
            lease_expires_at_utc="2026-12-31T11:30:00.000000Z",
            now_utc="2026-12-31T10:06:00.000000Z",
        )
        assert reused_old.status == "CONFLICT"
    finally:
        conn.close()


def test_fresh_claim_sets_idempotency_key_and_replacement_key_replays(tmp_path: Path) -> None:
    conn = connect(tmp_path / "gate.db")
    try:
        init_schema(conn)
        first = claim_idempotency(
            conn,
            idempotency_key="idem-fresh-1",
            learner_id="learner-r",
            attempt_id="att-r-1",
            request_hmac="hmac-r-1",
            lease_token="tok-r-1",
            lease_expires_at_utc="2026-12-31T10:00:00.000000Z",
            now_utc="2026-12-31T09:59:00.000000Z",
        )
        assert first.status == "ACQUIRED"
        assert first.idempotency_key == "idem-fresh-1"

        takeover = claim_idempotency(
            conn,
            idempotency_key="idem-replacement-1",
            learner_id="learner-r",
            attempt_id="att-r-1",
            request_hmac="hmac-r-1",
            lease_token="tok-r-2",
            lease_expires_at_utc="2026-12-31T11:00:00.000000Z",
            now_utc="2026-12-31T10:05:00.000000Z",
        )
        assert takeover.status == "ACQUIRED"
        assert takeover.idempotency_key == "idem-fresh-1"

        # Replacement key with same attempt & HMAC sees IN_FLIGHT while leased
        inflight = claim_idempotency(
            conn,
            idempotency_key="idem-replacement-1",
            learner_id="learner-r",
            attempt_id="att-r-1",
            request_hmac="hmac-r-1",
            lease_token="tok-r-3",
            lease_expires_at_utc="2026-12-31T12:00:00.000000Z",
            now_utc="2026-12-31T10:06:00.000000Z",
        )
        assert inflight.status == "IN_FLIGHT"

        # Complete using the preserved original idempotency_key
        ok = complete_attempt_atomic(
            conn,
            idempotency_key=takeover.idempotency_key or "idem-fresh-1",
            learner_id="learner-r",
            attempt_id="att-r-1",
            request_hmac="hmac-r-1",
            lease_token="tok-r-2",
            response_payload={"request_id": "req-r-1", "attempt_id": "att-r-1"},
            skill_id="skill-1",
            correctness=1,
            gate_decision="ALLOW",
            gate_reason=None,
            policy_version_id="pol-1",
            record_evidence=True,
            now_utc="2026-12-31T10:07:00.000000Z",
        )
        assert ok is True

        # Replacement key with same attempt & HMAC now replays completed payload
        replay = claim_idempotency(
            conn,
            idempotency_key="idem-replacement-1",
            learner_id="learner-r",
            attempt_id="att-r-1",
            request_hmac="hmac-r-1",
            lease_token="tok-r-4",
            lease_expires_at_utc="2026-12-31T13:00:00.000000Z",
            now_utc="2026-12-31T10:08:00.000000Z",
        )
        assert replay.status == "REPLAY"
        assert replay.response_payload == {"request_id": "req-r-1", "attempt_id": "att-r-1"}
    finally:
        conn.close()
