"""One JSON line per request: {"method":"list_tabs","params":{}}."""
import asyncio
import json
from pathlib import Path

SOCKET = Path.home() / ".local/state/orbit-cdp/hub.sock"
LIMIT = 64 * 1024 * 1024


class HubUnavailable(ConnectionError):
    """Connection failed before sending the request."""


class HubError(RuntimeError):
    pass


async def call(operation, /, **params):
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_unix_connection(str(SOCKET), limit=LIMIT), 2)
    except OSError as exc:
        raise HubUnavailable(str(exc)) from exc
    try:
        writer.write((json.dumps(dict(method=operation, params=params)) + "\n").encode())
        await writer.drain()
        line = await asyncio.wait_for(reader.readline(), 125)
        if not line:
            raise HubError("Hub disconnected")
        reply = json.loads(line)
        if "error" in reply:
            raise HubError(reply["error"])
        return reply["result"]
    finally:
        writer.close()
