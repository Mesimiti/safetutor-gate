import asyncio
import socket

import pytest


def test_outbound_network_is_blocked():
    with pytest.raises(RuntimeError, match="network blocked"):
        socket.create_connection(("192.0.2.1", 80), timeout=1)


def test_event_loop_still_starts():
    asyncio.run(asyncio.sleep(0))
