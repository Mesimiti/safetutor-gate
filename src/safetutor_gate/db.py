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
    gate_decision TEXT NOT NULL,
    gate_reason TEXT,
    recorded_at_utc TEXT NOT NULL,
    UNIQUE (learner_id, attempt_id)
);
"""


@dataclass(frozen=True)
class LeaseClaim:
    status: str  # "ACQUIRED" | "IN_FLIGHT" | "CONFLICT" | "REPLAY"
    lease_token: str | None = None
    response_payload: dict[str, Any] | None = None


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
        statements = [stmt.strip() for stmt in SCHEMA_SQL.split(";") if stmt.strip()]
        for stmt in statements:
            conn.execute(stmt)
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
    now_utc: str,
) -> LeaseClaim:
    conn.execute("BEGIN IMMEDIATE;")
    try:
        row = conn.execute(
            """
            SELECT request_hmac, lease_token, state, response_json
            FROM idempotency_leases
            WHERE idempotency_key = ? OR (learner_id = ? AND attempt_id = ?)
            """,
            (idempotency_key, learner_id, attempt_id),
        ).fetchone()

        if row is not None:
            if row["request_hmac"] != request_hmac:
                conn.execute("COMMIT;")
                return LeaseClaim(status="CONFLICT")
            if row["state"] == "IN_FLIGHT":
                conn.execute("COMMIT;")
                return LeaseClaim(status="IN_FLIGHT")
            payload = json.loads(row["response_json"]) if row["response_json"] else None
            conn.execute("COMMIT;")
            return LeaseClaim(status="REPLAY", response_payload=payload)

        conn.execute(
            """
            INSERT INTO idempotency_leases (
                idempotency_key, learner_id, attempt_id, request_hmac,
                lease_token, state, response_json, created_at_utc, updated_at_utc
            ) VALUES (?, ?, ?, ?, ?, 'IN_FLIGHT', NULL, ?, ?)
            """,
            (
                idempotency_key,
                learner_id,
                attempt_id,
                request_hmac,
                lease_token,
                now_utc,
                now_utc,
            ),
        )
        conn.execute("COMMIT;")
        return LeaseClaim(status="ACQUIRED", lease_token=lease_token)
    except sqlite3.IntegrityError:
        conn.execute("ROLLBACK;")
        return LeaseClaim(status="CONFLICT")
    except Exception:
        conn.execute("ROLLBACK;")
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
    gate_decision: str,
    gate_reason: str | None,
    record_evidence: bool,
    now_utc: str,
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
              AND state = 'IN_FLIGHT'
            """,
            (serialized, now_utc, idempotency_key, learner_id, attempt_id, lease_token),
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
                    learner_id, attempt_id, skill_id, gate_decision, gate_reason, recorded_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (learner_id, attempt_id, skill_id, gate_decision, gate_reason, now_utc),
            )

        conn.execute("COMMIT;")
        return True
    except Exception:
        conn.execute("ROLLBACK;")
        raise
