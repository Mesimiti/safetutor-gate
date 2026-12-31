import asyncio
import socket

import pytest
from fastapi.testclient import TestClient

from safetutor_gate.main import create_app


def test_outbound_network_is_blocked():
    with pytest.raises(RuntimeError, match="network blocked"):
        socket.create_connection(("192.0.2.1", 80), timeout=1)


def test_event_loop_still_starts():
    asyncio.run(asyncio.sleep(0))


def test_healthz_returns_ok() -> None:
    client = TestClient(create_app())
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
