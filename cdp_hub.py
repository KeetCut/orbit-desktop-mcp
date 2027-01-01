"""Local JSON-lines CDP service. Chrome connects on demand."""
import asyncio
import json
import os

import cdp_backend
from cdp_client import SOCKET, LIMIT


async def handle(reader, writer):
    try:
        while line := await reader.readline():
            try:
                request = json.loads(line)
                operation = cdp_backend.OPERATIONS[request["method"]]
                result = await operation(**request.get("params", {}))
                response = {"result": result}
            except Exception as exc:
                response = {"error": str(exc) or type(exc).__name__}
            writer.write((json.dumps(response) + "\n").encode())
            await writer.drain()
    except (OSError, ValueError):
        pass
    finally:
        writer.close()


async def main():
    cdp_backend._owner_pid = os.getpid()
    os.umask(0o077)
    SOCKET.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    SOCKET.parent.chmod(0o700)
    server = await asyncio.start_unix_server(handle, path=str(SOCKET), limit=LIMIT)
    SOCKET.chmod(0o600)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
