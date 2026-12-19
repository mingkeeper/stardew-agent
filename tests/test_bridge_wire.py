"""Force receive boundaries that a real loopback socket may coalesce."""

import socket
from unittest.mock import Mock

import pytest

from stardew_agent.backends import agentcontrol, stardojo


@pytest.mark.parametrize("line", [True, False])
def test_split_utf8_and_response_boundaries(monkeypatch, line):
    sock = Mock()
    monkeypatch.setattr(socket, "create_connection", lambda *args, **kwargs: sock)
    payload = '{"name":"农场"}'.encode()
    end = [b'\nignored'] if line else [b'<E', b'OF>']
    sock.recv.side_effect = [payload[:10], payload[10:], *end]
    if line:
        assert agentcontrol.SocketTransport(agentcontrol.AgentControlConfig()).request({}) == {"name": "农场"}
    else:
        assert stardojo.SocketTransport(stardojo.LiveConfig()).request("observe_v2") == payload.decode()
    sock.close.assert_called_once()
