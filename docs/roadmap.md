# SafeTutor Gate — 10-Day Execution Roadmap

- **Repo:** `safetutor-gate` (`main`)
- **Window:** Dec 31, 2026 – Jan 9, 2027
- **Daily Done Gate:** `ruff check . && ruff format --check . && pytest -q` + clean `git status` (LF line endings)

## Status Snapshot (as of Dec 31, 2026)
- [x] Commit 1 (`28fff21`): `docs/contract.md`, environment, `.gitignore`, `.gitattributes`, smoke tests
- [~] Commit 2 (in progress): `contracts.py`, `errors.py`, `main.py` stub, `tests/test_contracts.py`

## Day-by-Day Plan

### Day 1 — Dec 31, 2026: Contracts, Sanitized 422 & Stub (Commit 2)
- [ ] Add `tests/test_errors.py` (canary leak checks for malformed JSON, extra fields, headers)
- [ ] Expand `tests/test_contracts.py` (remaining `mastery_granted`, `gate_reason`, `fallback_applied`, `BLOCK` invariants)
- [ ] Commit 2: `feat: add v0.1 contracts, sanitized 422 handler, and tutor-step stub`

### Day 2 — Jan 1, 2027: SQLite Storage Layer & Schema
- [ ] Implement `src/safetutor_gate/db.py` (WAL mode, `recursive_triggers=ON`, `BEGIN IMMEDIATE`, microsecond UTC timestamps)
- [ ] Add idempotency & attempt tables with strict deduplication constraints
- [ ] Add `tests/test_db.py` (concurrent/atomic transaction & constraint tests)

### Day 3 — Jan 2, 2027: HMAC Fingerprinting & Precedence Wiring
- [ ] Implement request canonicalization + HMAC fingerprint (explicitly excluding `request_id`)
- [ ] Wire precedence skeleton (`Validation > Idempotency > Gating > Logic`)
- [ ] Add `tests/test_idempotency_fingerprint.py`

### Day 4 — Jan 3, 2027: Idempotency Replay, `202` In-Flight & `409` Conflict
- [ ] Implement lease acquisition, `202 IN_FLIGHT`, `409 IDEMPOTENCY_CONFLICT`, and replay with replay's `request_id`
- [ ] Add `tests/test_idempotency_flow.py`

### Day 5 — Jan 4, 2027: Deterministic Gating Rules
- [ ] Implement prompt-injection checks, skill/graph version validation, prerequisite checks, and mastery state rules
- [ ] Map every `ALLOW` / `ABSTAIN` / `BLOCK` outcome to contract-valid `gate_reason` and `response_type`
- [ ] Add `tests/test_gating.py`

### Day 6 — Jan 5, 2027: Evidence Recording & Atomic Counters
- [ ] Record mastery evidence exactly-once on `ALLOW` and `BLOCK` (`UNMET_PREREQUISITE`); skip on `ABSTAIN`
- [ ] Implement atomic SQL counter updates and replay non-duplication checks
- [ ] Add `tests/test_evidence.py`

### Day 7 — Jan 6, 2027: LLM Client, Fallback Ladder & Leak Guard
- [ ] Implement tutor-step generation with timeouts, invalid-output handling, disabled flag, and leak detection
- [ ] Enforce fallback invariants (`fallback_applied`, `fallback_reason`, `STATIC_HINT` on fallback)
- [ ] Add `tests/test_fallback.py`

### Day 8 — Jan 7, 2027: End-to-End `POST /tutor-step` Integration
- [ ] Connect DB, idempotency, gating, evidence, and fallback inside `create_app()`
- [ ] Test crash/restart recovery, WAL behavior, and full response-schema invariants
- [ ] Add `tests/test_tutor_step_e2e.py`

### Day 9 — Jan 8, 2027: CI Workflow, Security Hardening & Docs
- [ ] Verify `.github/workflows` runs `ruff` and `pytest` cleanly
- [ ] Audit logs and error responses for PII/canary leaks; update `README.md` with run/test commands
- [ ] Fix any edge-case regressions

### Day 10 — Jan 9, 2027: Release Readiness & Tag
- [ ] Full clean-room verification (`ruff check .`, `ruff format --check .`, `pytest -v`)
- [ ] Push all commits to `origin/main` and tag `v0.1.0`
- [ ] Record final scope/deviation notes
