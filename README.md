# safetutor-gate

Auditable, fail-safe AI tutoring policy gate (FastAPI, deterministic fallback, SQLite audit).

## Test Network Guard
`tests/conftest.py` patches `socket.socket.connect` with a loopback allowlist (`127.0.0.1`, `::1`) as a lightweight guard against accidental outbound connections - not a full network sandbox (it does not cover `connect_ex`, DNS lookups, or UDP `sendto`).
