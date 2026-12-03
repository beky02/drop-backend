"""A TCP proxy a test can cut or stall (B08: Redis "down" for one gateway, without pausing the session's
container; B30: a pooled connection that went dead while the server stayed up).

`await proxy.start()` listens on 127.0.0.1 and forwards every connection to the target. `await proxy.cut()`
drops every forwarded connection and stops listening (connects are refused); `await proxy.restore()` listens
again on the same port. `proxy.stall()` freezes every connection open now: nothing more is forwarded either
way and nothing is closed, so the client's writes are accepted and no answer ever comes (a half-open
connection whose peer never resets it, or a hung server). Connections made after it are forwarded as usual.
`proxy.stall(new=True)` also freezes every later connection (a server that accepts and never answers);
`proxy.unstall()` lets new connections through again (the frozen ones stay frozen).
"""

from __future__ import annotations

import asyncio
import contextlib


class TcpProxy:
    def __init__(self, target_host: str, target_port: int) -> None:
        self._target = (target_host, target_port)
        self._server: asyncio.base_events.Server | None = None
        self._writers: set[asyncio.StreamWriter] = set()
        self._flows: set[asyncio.Event] = set()  # one per open connection: set while it forwards
        self._stall_new = False
        self.port = 0

    async def start(self) -> int:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", self.port, reuse_address=True)
        self.port = int(self._server.sockets[0].getsockname()[1])
        return self.port

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            up_reader, up_writer = await asyncio.open_connection(*self._target)
        except OSError:
            writer.close()
            return
        self._writers |= {writer, up_writer}
        flow = asyncio.Event()
        if not self._stall_new:
            flow.set()
        self._flows.add(flow)

        async def pipe(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
            with contextlib.suppress(Exception):
                while True:
                    await flow.wait()  # stalled: read nothing, so nothing is forwarded or closed
                    data = await src.read(65536)
                    if not data:
                        break
                    await flow.wait()  # stalled while this chunk was read: it is held, never sent
                    dst.write(data)
                    await dst.drain()
            with contextlib.suppress(Exception):
                dst.close()

        try:
            await asyncio.gather(pipe(reader, up_writer), pipe(up_reader, writer))
        finally:
            self._writers -= {writer, up_writer}
            self._flows.discard(flow)

    def stall(self, *, new: bool = False) -> None:
        for flow in self._flows:
            flow.clear()
        self._stall_new = self._stall_new or new

    def unstall(self) -> None:
        self._stall_new = False

    async def cut(self) -> None:
        server, self._server = self._server, None
        if server is not None:
            server.close()  # stop listening first
        for writer in list(self._writers):  # then drop what is open (wait_closed waits for these on 3.12)
            with contextlib.suppress(Exception):
                writer.transport.abort()
        self._writers.clear()
        for flow in self._flows:
            flow.set()  # a stalled pipe wakes up, finds its connection gone and ends
        if server is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(server.wait_closed(), timeout=5)

    async def restore(self) -> None:
        await self.start()

    async def aclose(self) -> None:
        await self.cut()
