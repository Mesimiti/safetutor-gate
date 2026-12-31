import socket

import pytest


def _is_loopback(address: object) -> bool:
    if not isinstance(address, tuple) or not address:
        return False
    host = address[0]
    if not isinstance(host, str):
        return False
    host = host.split("%", 1)[0].strip("[]")
    return host in {"127.0.0.1", "::1"}


@pytest.fixture(autouse=True)
def block_outbound_network(monkeypatch: pytest.MonkeyPatch) -> None:
    original_connect = socket.socket.connect

    def _guarded_connect(self: socket.socket, address: object) -> None:
        if _is_loopback(address):
            return original_connect(self, address)
        raise RuntimeError(f"network blocked: {address}")

    monkeypatch.setattr(socket.socket, "connect", _guarded_connect)
