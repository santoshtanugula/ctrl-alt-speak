"""Local WebSocket server for tests: a unix socket on macOS/Linux (no TCP),
loopback TCP on Windows (asyncio there has no unix sockets)."""
from __future__ import annotations

import os
import re
from contextlib import asynccontextmanager

from websockets.asyncio.client import connect, unix_connect
from websockets.asyncio.server import serve, unix_serve


@asynccontextmanager
async def ws_server(handler, tmp: str, name: str = "ws"):
    """Yield connect(uri) for a server running `handler`. uri keeps its path."""
    if os.name != "nt":
        path = f"{tmp}/{name}"
        async with unix_serve(handler, path):
            yield lambda uri: unix_connect(path, uri=uri)
        return
    async with serve(handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        yield lambda uri: connect(re.sub(r"^ws://[^/]+", f"ws://127.0.0.1:{port}", uri), proxy=None)
