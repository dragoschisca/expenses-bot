"""Endpoint HTTP minimal pentru Render și UptimeRobot.

Rulează în același event loop cu botul, deci nu răspunde dacă acesta s-a blocat.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from contextlib import suppress

logger = logging.getLogger(__name__)

READ_TIMEOUT = 5


async def start_health_server(port: int, is_healthy: Callable[[], bool]) -> asyncio.Server:
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            async with asyncio.timeout(READ_TIMEOUT):
                request = await reader.readuntil(b"\r\n\r\n")
                status, body = (
                    ("200 OK", b"ok") if is_healthy() else ("503 Service Unavailable", b"down")
                )
                agent = re.search(rb"(?im)^user-agent:[ \t]*([^\r\n]*)", request)
                # Render verifică singur la 5 secunde; la INFO ar îneca restul logului.
                from_render = agent and agent[1].startswith(b"Render/")
                logger.log(
                    logging.DEBUG if from_render else logging.INFO,
                    "Ping %r de la %r: %s",
                    request.split(b" ", 1)[0][:10].decode("latin-1"),
                    agent[1][:100].decode("latin-1") if agent else "necunoscut",
                    status,
                )
                head = (
                    f"HTTP/1.1 {status}\r\nContent-Type: text/plain\r\n"
                    f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n"
                )
                # UptimeRobot poate folosi HEAD, care nu are voie să primească body.
                writer.write(head.encode() + (b"" if request.startswith(b"HEAD ") else body))
                await writer.drain()
        except (TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, OSError):
            pass  # client lent, întrerupt sau care nu vorbește HTTP
        finally:
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()

    return await asyncio.start_server(handle, "0.0.0.0", port)
