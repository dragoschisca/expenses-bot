import asyncio

import pytest

from health import start_health_server


async def _request(port: int, method: str, agent: str = "UptimeRobot/2.0") -> bytes:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(f"{method} / HTTP/1.1\r\nHost: x\r\nUser-Agent: {agent}\r\n\r\n".encode())
    await writer.drain()
    response = await reader.read()
    writer.close()
    return response


@pytest.mark.parametrize("healthy, status", [(True, b"200"), (False, b"503")])
async def test_health_status(healthy, status, caplog):
    caplog.set_level("INFO", logger="health")
    async with await start_health_server(0, lambda: healthy) as server:
        port = server.sockets[0].getsockname()[1]
        get, head = await _request(port, "GET"), await _request(port, "HEAD")
    assert get.split()[1] == head.split()[1] == status
    assert not get.endswith(b"\r\n\r\n")
    assert head.endswith(b"\r\n\r\n")
    assert [r.getMessage().split(":")[0] for r in caplog.records] == [
        "Ping 'GET' de la 'UptimeRobot/2.0'",
        "Ping 'HEAD' de la 'UptimeRobot/2.0'",
    ]


async def test_render_checks_are_not_logged(caplog):
    caplog.set_level("INFO", logger="health")
    async with await start_health_server(0, lambda: True) as server:
        port = server.sockets[0].getsockname()[1]
        response = await _request(port, "GET", agent="Render/1.0")
    assert response.split()[1] == b"200"
    assert caplog.records == []
