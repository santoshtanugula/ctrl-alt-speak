"""Owner-only local control channel between `freefall mcp` and a running brain.

macOS/Linux: a unix socket in a 0700 directory, so only the owner can connect.
Windows: asyncio has no unix sockets there, so the brain listens on loopback
TCP with a random port and a random 256-bit token, both written to a file in
the user's own profile folder (private to the user by default ACLs). A client
must send the token as its first line or it is dropped without an answer.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

LIMIT = 16 << 20
WINDOWS = os.name == "nt"


@asynccontextmanager
async def control_server(handler, path):
    if not WINDOWS:
        async with await asyncio.start_unix_server(handler, path):
            yield
        return
    token = secrets.token_hex(32)

    async def guarded(reader, writer):
        try:
            line = await asyncio.wait_for(reader.readline(), 5)
        except (asyncio.TimeoutError, ConnectionError):
            writer.close()
            return
        if not hmac.compare_digest(line.strip(), token.encode()):
            writer.close()
            return
        await handler(reader, writer)

    server = await asyncio.start_server(guarded, "127.0.0.1", 0, limit=LIMIT)
    port = server.sockets[0].getsockname()[1]
    path = Path(path)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"port": port, "token": token}))
    os.replace(tmp, path)
    try:
        async with server:
            yield
    finally:
        try:
            path.unlink()
        except OSError:
            pass


async def open_control(path):
    """(reader, writer) to a running brain. FileNotFoundError / ConnectionRefusedError if none."""
    if not WINDOWS:
        return await asyncio.open_unix_connection(path, limit=LIMIT)
    info = json.loads(Path(path).read_text())  # FileNotFoundError when no brain runs
    reader, writer = await asyncio.open_connection("127.0.0.1", int(info["port"]), limit=LIMIT)
    writer.write(info["token"].encode() + b"\n")
    await writer.drain()
    return reader, writer
