from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS idempotency_leases (
    idempotency_key TEXT PRIMARY KEY,
    learner_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    request_hmac TEXT NOT NULL,
    lease_token TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('IN_FLIGHT', 'COMPLETED')),
    lease_expires_at_utc TEXT NOT NULL,
    response_json TEXT,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL,
    UNIQUE (learner_id, attempt_id)
);

CREATE TABLE IF NOT EXISTS attempts (
    learner_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    request_hmac TEXT NOT NULL,
    response_json TEXT NOT NULL,
    created_at_utc TEXT NOT NULL,
    PRIMARY KEY (learner_id, attempt_id)
);

CREATE TABLE IF NOT EXISTS mastery_evidence (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    learner_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    skill_id TEXT NOT NULL,
    correctness INTEGER NOT NULL CHECK (correctness IN (0, 1)),
    gate_decision TEXT NOT NULL CHECK (gate_decision IN ('ALLOW', 'ABSTAIN')),
    gate_reason TEXT,
    recorded_at_utc TEXT NOT NULL,
    CHECK (
        (gate_decision = 'ALLOW' AND gate_reason IS NULL)
        OR (gate_decision = 'ABSTAIN' AND gate_reason IS 'MASTERY_UNKNOWN')
    ),
    UNIQUE (learner_id, attempt_id)
);

CREATE TABLE IF NOT EXISTS policy_versions (
    version_id TEXT PRIMARY KEY,
    created_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS active_policy (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    version_id TEXT NOT NULL REFERENCES policy_versions(version_id),
    updated_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT NOT NULL,
    learner_id TEXT,
    attempt_id TEXT,
    idempotency_key TEXT,
    policy_version_id TEXT,
    payload_json TEXT NOT NULL,
    created_at_utc TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS trg_audit_events_no_update
BEFORE UPDATE ON audit_events
BEGIN
    SELECT RAISE(ABORT, 'audit_events is append-only');
END;

CREATE TRIGGER IF NOT EXISTS trg_audit_events_no_delete
BEFORE DELETE ON audit_events
BEGIN
    SELECT RAISE(ABORT, 'audit_events is append-only');
END;

CREATE TRIGGER IF NOT EXISTS trg_policy_versions_no_update
BEFORE UPDATE ON policy_versions
BEGIN
    SELECT RAISE(ABORT, 'policy_versions is immutable');
END;

CREATE TRIGGER IF NOT EXISTS trg_policy_versions_no_delete
BEFORE DELETE ON policy_versions
BEGIN
    SELECT RAISE(ABORT, 'policy_versions is immutable');
END;
"""


@dataclass(frozen=True)
class LeaseClaim:
    status: str  # "ACQUIRED" | "IN_FLIGHT" | "CONFLICT" | "REPLAY"
    lease_token: str | None = None
    response_payload: dict[str, Any] | None = None
    idempotency_key: str | None = None


def connect(db_path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=5.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA recursive_triggers=ON;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.execute("BEGIN IMMEDIATE;")
    try:
        buf: list[str] = []
        for raw_line in SCHEMA_SQL.splitlines():
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("--"):
                continue
            buf.append(raw_line)
            sql = "\n".join(buf).strip()
            if sqlite3.complete_statement(sql):
                conn.execute(sql)
                buf.clear()
        if buf:
            raise sqlite3.OperationalError("incomplete SQL statement in SCHEMA_SQL")
        conn.execute("COMMIT;")
    except Exception:
        try:
            conn.execute("ROLLBACK;")
        except sqlite3.OperationalError:
            pass
        raise


def set_active_policy(
    conn: sqlite3.Connection,
    *,
    version_id: str,
    now_utc: str,
) -> None:
    conn.execute("BEGIN IMMEDIATE;")
    try:
        exists = conn.execute(
            "SELECT 1 FROM policy_versions WHERE version_id = ?",
            (version_id,),
        ).fetchone()
        if exists is None:
            raise ValueError(f"unknown policy version: {version_id}")

        prev = conn.execute("SELECT version_id FROM active_policy WHERE id = 1").fetchone()
        prev_version_id = prev["version_id"] if prev is not None else None

        conn.execute(
            """
            INSERT INTO active_policy (id, version_id, updated_at_utc)
            VALUES (1, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                version_id = excluded.version_id,
                updated_at_utc = excluded.updated_at_utc
            """,
            (version_id, now_utc),
        )
        conn.execute(
            """
            INSERT INTO audit_events (
                event_type, learner_id, attempt_id, idempotency_key,
                policy_version_id, payload_json, created_at_utc
            ) VALUES ('POLICY_POINTER_FLIPPED', NULL, NULL, NULL, ?, ?, ?)
            """,
            (
                version_id,
                json.dumps(
                    {"from_version_id": prev_version_id, "to_version_id": version_id},
                    sort_keys=True,
                ),
                now_utc,
            ),
        )
        conn.execute("COMMIT;")
    except Exception:
        try:
            conn.execute("ROLLBACK;")
        except sqlite3.OperationalError:
            pass
        raise


def claim_idempotency(
    conn: sqlite3.Connection,
    *,
    idempotency_key: str,
    learner_id: str,
    attempt_id: str,
    request_hmac: str,
    lease_token: str,
    lease_expires_at_utc: str,
    now_utc: str,
) -> LeaseClaim:
    conn.execute("BEGIN IMMEDIATE;")
    try:
        by_key = conn.execute(
            """
            SELECT idempotency_key, learner_id, attempt_id, request_hmac, lease_token,
                   state, lease_expires_at_utc, response_json
            FROM idempotency_leases
            WHERE idempotency_key = ?
            """,
            (idempotency_key,),
        ).fetchone()

        by_attempt = conn.execute(
            """
            SELECT idempotency_key, learner_id, attempt_id, request_hmac, lease_token,
                   state, lease_expires_at_utc, response_json
            FROM idempotency_leases
            WHERE learner_id = ? AND attempt_id = ?
            """,
            (learner_id, attempt_id),
        ).fetchone()

        if (
            by_key is not None
            and by_attempt is not None
            and by_key["idempotency_key"] != by_attempt["idempotency_key"]
        ):
            conn.execute("COMMIT;")
            return LeaseClaim(status="CONFLICT")

        row = by_key if by_key is not None else by_attempt

        if row is not None:
            if (
                row["learner_id"] != learner_id
                or row["attempt_id"] != attempt_id
                or row["request_hmac"] != request_hmac
            ):
                conn.execute("COMMIT;")
                return LeaseClaim(status="CONFLICT")
            if row["state"] == "COMPLETED":
                payload = json.loads(row["response_json"]) if row["response_json"] else None
                conn.execute("COMMIT;")
                return LeaseClaim(status="REPLAY", response_payload=payload)
            if row["lease_expires_at_utc"] <= now_utc:
                cur = conn.execute(
                    """
                    UPDATE idempotency_leases
                    SET lease_token = ?, lease_expires_at_utc = ?, updated_at_utc = ?
                    WHERE idempotency_key = ?
                      AND state = 'IN_FLIGHT'
                      AND request_hmac = ?
                      AND lease_expires_at_utc <= ?
                    """,
                    (
                        lease_token,
                        lease_expires_at_utc,
                        now_utc,
                        row["idempotency_key"],
                        request_hmac,
                        now_utc,
                    ),
                )
                if cur.rowcount == 1:
                    conn.execute(
                        """
                        INSERT INTO audit_events (
                            event_type, learner_id, attempt_id, idempotency_key,
                            policy_version_id, payload_json, created_at_utc
                        ) VALUES ('LEASE_TAKEOVER', ?, ?, ?, NULL, ?, ?)
                        """,
                        (
                            learner_id,
                            attempt_id,
                            row["idempotency_key"],
                            json.dumps(
                                {"lease_expires_at_utc": lease_expires_at_utc}, sort_keys=True
                            ),
                            now_utc,
                        ),
                    )
                    conn.execute("COMMIT;")
                    return LeaseClaim(
                        status="ACQUIRED",
                        lease_token=lease_token,
                        idempotency_key=row["idempotency_key"],
                    )
            conn.execute("COMMIT;")
            return LeaseClaim(status="IN_FLIGHT")

        conn.execute(
            """
            INSERT INTO idempotency_leases (
                idempotency_key, learner_id, attempt_id, request_hmac,
                lease_token, state, lease_expires_at_utc, response_json,
                created_at_utc, updated_at_utc
            ) VALUES (?, ?, ?, ?, ?, 'IN_FLIGHT', ?, NULL, ?, ?)
            """,
            (
                idempotency_key,
                learner_id,
                attempt_id,
                request_hmac,
                lease_token,
                lease_expires_at_utc,
                now_utc,
                now_utc,
            ),
        )
        conn.execute("COMMIT;")
        return LeaseClaim(
            status="ACQUIRED", lease_token=lease_token, idempotency_key=idempotency_key
        )
    except sqlite3.IntegrityError:
        conn.execute("ROLLBACK;")
        return LeaseClaim(status="CONFLICT")
    except Exception:
        try:
            conn.execute("ROLLBACK;")
        except sqlite3.OperationalError:
            pass
        raise


def complete_attempt_atomic(
    conn: sqlite3.Connection,
    *,
    idempotency_key: str,
    learner_id: str,
    attempt_id: str,
    request_hmac: str,
    lease_token: str,
    response_payload: dict[str, Any],
    skill_id: str,
    correctness: int,
    gate_decision: str,
    gate_reason: str | None,
    policy_version_id: str | None,
    record_evidence: bool,
    now_utc: str,
    fail_before_commit: bool = False,
) -> bool:
    serialized = json.dumps(response_payload, sort_keys=True, separators=(",", ":"))
    conn.execute("BEGIN IMMEDIATE;")
    try:
        cur = conn.execute(
            """
            UPDATE idempotency_leases
            SET state = 'COMPLETED', response_json = ?, updated_at_utc = ?
            WHERE idempotency_key = ?
              AND learner_id = ?
              AND attempt_id = ?
              AND lease_token = ?
              AND request_hmac = ?
              AND state = 'IN_FLIGHT'
            """,
            (
                serialized,
                now_utc,
                idempotency_key,
                learner_id,
                attempt_id,
                lease_token,
                request_hmac,
            ),
        )
        if cur.rowcount != 1:
            conn.execute("ROLLBACK;")
            return False

        conn.execute(
            """
            INSERT INTO attempts (
                learner_id, attempt_id, idempotency_key, request_hmac, response_json, created_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (learner_id, attempt_id, idempotency_key, request_hmac, serialized, now_utc),
        )

        if record_evidence:
            conn.execute(
                """
                INSERT INTO mastery_evidence (
                    learner_id, attempt_id, skill_id, correctness, gate_decision, gate_reason, recorded_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    learner_id,
                    attempt_id,
                    skill_id,
                    correctness,
                    gate_decision,
                    gate_reason,
                    now_utc,
                ),
            )

        conn.execute(
            """
            INSERT INTO audit_events (
                event_type, learner_id, attempt_id, idempotency_key,
                policy_version_id, payload_json, created_at_utc
            ) VALUES ('ATTEMPT_COMPLETED', ?, ?, ?, ?, ?, ?)
            """,
            (
                learner_id,
                attempt_id,
                idempotency_key,
                policy_version_id,
                json.dumps(
                    {
                        "gate_decision": gate_decision,
                        "gate_reason": gate_reason,
                        "record_evidence": record_evidence,
                    },
                    sort_keys=True,
                ),
                now_utc,
            ),
        )

        if fail_before_commit:
            raise RuntimeError("simulated mid-transaction failure")

        conn.execute("COMMIT;")
        return True
    except Exception:
        try:
            conn.execute("ROLLBACK;")
        except sqlite3.OperationalError:
            pass
        raise
