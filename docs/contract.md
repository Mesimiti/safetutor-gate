# SafeTutor Gate Contract (v0.1)

## 1. Precedence Order
1. **Validation (`422`)**: Schema or malformed JSON fails with a sanitized `422` response (allowlisted fields only; never echo raw payloads, extra field names, headers, or malformed JSON).
2. **Idempotency claim (`200` replay, `202`, or `409`)**: Resolve `Idempotency-Key` and `(learner, attempt_id)` before gating:
   - Completed match with matching payload fingerprint -> `200` replay of the stored outcome.
   - Completed match with conflicting fingerprint -> `409` conflict.
   - Active lease still held -> `202` in-flight.
3. **Injection, unknown skill, or `graph_version` mismatch (`ABSTAIN`)**: Evaluated in that order; any match returns `200` with `gate_decision=ABSTAIN` and its corresponding `gate_reason`.
4. **Unmet prerequisite (`BLOCK`)**: Returns `200` with `gate_decision=BLOCK` and `gate_reason=PREREQ_UNMET`.
5. **Unknown mastery (`ABSTAIN`)**: Learner has no mastery row for the skill; returns `200` with `gate_decision=ABSTAIN` and `gate_reason=MASTERY_UNKNOWN`.
6. **`ALLOW`**: Proceed to tutoring generation.

Notes:
- PII redaction is not a gate step.
- A gate exception yields `ABSTAIN` (with an explicit `gate_reason`).
- A persistence or audit failure yields `500` (never silently fabricate mastery or `ALLOW`).

## 2. Response Table (`gate_decision` + Condition)
| `gate_decision` | Condition / LLM Outcome | `response_type` | `fallback_applied` | `fallback_reason` | `gate_reason` |
|---|---|---|---|---|---|
| `ALLOW` | Valid LLM output | `GENERATED_HINT` | `false` | `null` | `null` |
| `ALLOW` | LLM error / invalid / disabled / timeout / leak | `STATIC_HINT` | `true` | `LLM_ERROR` \| `LLM_INVALID_OUTPUT` \| `LLM_DISABLED` \| `LLM_TIMEOUT` \| `LEAK_DETECTED` | `null` |
| `ABSTAIN` | Any / skipped | `STATIC_HINT` | `false` | `null` | `<gate_reason>` |
| `BLOCK` | Any / skipped | `PREREQ_POINTER` | `false` | `null` | `<gate_reason>` |

## 3. Enums and Identifiers
- **`fallback_reason`** (only valid when `fallback_applied=true`):
  `LLM_ERROR`, `LLM_INVALID_OUTPUT`, `LLM_DISABLED`, `LLM_TIMEOUT`, `LEAK_DETECTED`.
- **`gate_reason`** (separate enum; required on `ABSTAIN` and `BLOCK`, `null` on `ALLOW`):
  `PROMPT_INJECTION`, `UNKNOWN_SKILL`, `GRAPH_VERSION_MISMATCH`, `PREREQ_UNMET`, `MASTERY_UNKNOWN`, `GATE_ERROR`, `NOT_IMPLEMENTED` (temporary stub value for Commit 2).
- **Identifiers**: Keep `request_id` and `attempt_id` distinct. `transaction_id` is dropped.

## 4. Hard Invariants
- `mastery_granted` may be `true` only when `gate_decision == ALLOW` and `mastery_state == MASTERED`.
- `fallback_applied == false` requires `fallback_reason is null`; `fallback_applied == true` requires a non-null `fallback_reason`.
- `202` (in-flight lease) and `409` (idempotency payload conflict) use dedicated response schemas.

## 5. Evidence, Idempotency, and Replay Rules
- **Prior evidence only**: Gating reads only evidence committed prior to the current attempt.
- **Evidence recording**: Record evidence exactly once on `ALLOW` and on `ABSTAIN` + `MASTERY_UNKNOWN`. Skip `BLOCK` and all other `ABSTAIN` cases.
- **Delivery guarantees**: LLM calls are at-least-once; evidence recording is exactly-once.
- **Atomic persistence**: Evidence joins the single persist transaction alongside the outcome and idempotency completion record.
- **Lease completion**: A claim completes only if its `lease_token` still matches the active lease row.
- **Replay `request_id`**: An idempotent replay returns the stored outcome payload with the replay response's own `request_id` (not the original request's `request_id`), while keeping the original `attempt_id` intact.

## 6. SQLite Rules (Locked for Storage Commit)
- Enable `PRAGMA journal_mode=WAL;` and `PRAGMA recursive_triggers=ON;`.
- Perform write transactions with `BEGIN IMMEDIATE`.
- Deduplicate on `(learner, attempt_id)` and `Idempotency-Key`.
- Exclude `request_id` from the HMAC request fingerprint.
- Use atomic SQL count updates (no read-modify-write races).
- Any update to the mutable active-version pointer must write an audit row in the same transaction.
- Store timestamps as microsecond UTC.
- **Idempotency conflicts (`409`)**: Return `409` whenever the request fingerprint mismatches an existing lease or completed record, whether still in-flight or after lease expiry (no takeover on mismatch).

### Takeover & M3 Mastery Rules
- After a takeover, the lease keeps its original `Idempotency-Key`. A replacement key is not reserved: it is matched only through `(learner_id, attempt_id)`.
- `ALLOW` never has mastery `UNKNOWN`.
- `ABSTAIN` with reason `MASTERY_UNKNOWN` requires mastery `UNKNOWN`.
