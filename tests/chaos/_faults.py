"""B12 chaos: the faults, and the switch a failover needs (plan §4.2, D4).

- `Switch`: a TCP proxy that stands for a service address (Postgres' VIP or DNS name, Redis' host). `cut()`
  drops every connection through it and refuses new ones; `retarget()` points it at another server;
  `restore()` listens again on the same port. Threads, not asyncio: it outlives each test's event loop.
- `PostgresPair`: a primary and a **synchronous** streaming replica (D4 = A) on one Docker network, behind
  a `Switch`. `fail_over()` kills the primary (SIGKILL), cuts the switch, waits `hold_s` (an outage long
  enough for a deadline to fall in it), promotes the replica, points the switch at it and restores it: what
  Patroni and a VIP do, in that order.
- `leader(run)`: the engine process that holds lock 42 now, from what each engine logged.
"""

from __future__ import annotations

import contextlib
import socket
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from testcontainers.core.container import DockerContainer
from testcontainers.core.network import Network

from tests._db import POSTGRES_IMAGE
from tests._stack import Proc
from tests.load._scenario import Run

REPLICATION_SQL = Path(__file__).with_name("replication.sh")
PASSWORD = "drop"  # dev/test only, as tests/_db.py's
PG_DATA = "/var/lib/postgresql/data/pgdata"


class Switch:
    def __init__(self, target: tuple[str, int]) -> None:
        self.target = target
        self.port = 0
        self._server: socket.socket | None = None
        self._conns: set[socket.socket] = set()
        self._lock = threading.Lock()

    def start(self) -> int:
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("127.0.0.1", self.port))
        server.listen(1024)
        self.port = int(server.getsockname()[1])
        self._server = server
        threading.Thread(target=self._accept, args=(server,), daemon=True).start()
        return self.port

    def _accept(self, server: socket.socket) -> None:
        while True:
            try:
                client, _ = server.accept()
            except OSError:
                return  # cut: the listening socket is closed
            try:
                upstream = socket.create_connection(self.target, timeout=5)
            except OSError:
                client.close()
                continue
            upstream.settimeout(None)
            with self._lock:
                self._conns |= {client, upstream}
            for src, dst in ((client, upstream), (upstream, client)):
                threading.Thread(target=self._pipe, args=(src, dst), daemon=True).start()

    def _pipe(self, src: socket.socket, dst: socket.socket) -> None:
        try:
            while data := src.recv(65536):
                dst.sendall(data)
        except OSError:
            pass
        finally:
            for end in (src, dst):
                with contextlib.suppress(OSError):
                    end.shutdown(socket.SHUT_RDWR)
                end.close()
            with self._lock:
                self._conns -= {src, dst}

    def cut(self) -> None:
        server, self._server = self._server, None
        if server is not None:
            server.close()  # refuse new connections first
        with self._lock:
            conns, self._conns = list(self._conns), set()
        for conn in conns:  # then drop the open ones, as a dead host's would be
            with contextlib.suppress(OSError):
                conn.shutdown(socket.SHUT_RDWR)
            conn.close()

    def retarget(self, target: tuple[str, int]) -> None:
        self.target = target

    def restore(self) -> None:
        self.start()

    def close(self) -> None:
        self.cut()


def leader(run: Run) -> Proc:
    """The live engine whose last leadership event is an acquisition (B07 logs every change)."""
    holders = []
    for proc in run.engines:
        events = [line for line in proc.lines() if str(line.get("event", "")).startswith("engine_leader_")]
        if proc.alive() and events and events[-1]["event"] == "engine_leader_acquired":
            holders.append(proc)
    assert len(holders) == 1, f"leaders: {[p.name for p in holders]}"
    return holders[0]


@dataclass
class PostgresPair:
    network: Network
    primary: DockerContainer
    replica: DockerContainer
    switch: Switch
    timeline: list[tuple[str, float]] = field(default_factory=list)  # (step, host s)

    @property
    def admin_url(self) -> str:
        return f"postgresql+asyncpg://drop:{PASSWORD}@127.0.0.1:{self.switch.port}/drop"

    def query(self, container: DockerContainer, sql: str) -> str:
        """`psql` inside the container, over its local socket: works whatever the switch is doing."""
        out = container.exec(["psql", "-U", "drop", "-d", "drop", "-At", "-c", sql])
        assert out.exit_code == 0, out.output
        return bytes(out.output).decode().strip()

    def wait_streaming(self, within: float = 60) -> None:
        deadline = time.monotonic() + within
        sql = "SELECT count(*) FROM pg_stat_replication WHERE state = 'streaming'"
        while self.query(self.primary, sql) != "1":
            if time.monotonic() > deadline:
                raise AssertionError("the replica never streamed")
            time.sleep(0.5)

    def make_synchronous(self) -> None:
        """Every commit waits for the replica from now on (TDD §1.4): an acknowledged bid is on both."""
        self.query(self.primary, "ALTER SYSTEM SET synchronous_standby_names = '*'")
        self.query(self.primary, "SELECT pg_reload_conf()")
        deadline = time.monotonic() + 30
        while self.query(self.primary, "SELECT sync_state FROM pg_stat_replication") != "sync":
            if time.monotonic() > deadline:
                raise AssertionError("the replica never became synchronous")
            time.sleep(0.2)

    def fail_over(self, hold_s: float = 0.0) -> None:
        self.timeline.append(("primary killed", time.time()))
        self.primary.get_wrapped_container().kill()  # SIGKILL: no shutdown, no last checkpoint
        self.switch.cut()
        self.timeline.append(("switch cut", time.time()))
        time.sleep(hold_s)  # nothing answers at the address meanwhile
        out = self.replica.exec(["su-exec", "postgres", "pg_ctl", "promote", "-w", "-D", PG_DATA])
        assert out.exit_code == 0, out.output
        deadline = time.monotonic() + 60
        while self.query(self.replica, "SELECT pg_is_in_recovery()") != "f":
            if time.monotonic() > deadline:
                raise AssertionError("the replica never left recovery")
            time.sleep(0.2)
        self.timeline.append(("replica promoted", time.time()))
        self.switch.retarget((self.replica.get_container_host_ip(), int(self.replica.get_exposed_port(5432))))
        self.switch.restore()
        self.timeline.append(("switch restored", time.time()))


@contextlib.contextmanager
def postgres_pair(max_connections: int = 400) -> Iterator[PostgresPair]:
    settings = (
        f"-c max_connections={max_connections} -c wal_level=replica -c max_wal_senders=5 -c hot_standby=on"
    )
    with Network() as network:
        primary = (
            DockerContainer(POSTGRES_IMAGE)
            .with_network(network)
            .with_network_aliases("pg-primary")
            .with_env("POSTGRES_USER", "drop")
            .with_env("POSTGRES_PASSWORD", PASSWORD)
            .with_env("POSTGRES_DB", "drop")
            .with_volume_mapping(str(REPLICATION_SQL), "/docker-entrypoint-initdb.d/20-replication.sh", "ro")
            .with_exposed_ports(5432)
            .with_command(f"postgres {settings}")
        )
        with primary:
            _until_ready(primary)
            replica = (
                DockerContainer(POSTGRES_IMAGE)
                .with_network(network)
                .with_env("PGPASSWORD", PASSWORD)
                .with_exposed_ports(5432)
                .with_kwargs(entrypoint=["sh", "-c"])
                .with_command(
                    [
                        f"until su-exec postgres pg_basebackup -h pg-primary -U replicator -D {PG_DATA} -R "
                        f"-X stream; do rm -rf {PG_DATA}; sleep 1; done; "
                        f"exec su-exec postgres postgres -D {PG_DATA} {settings}"
                    ]
                )
            )
            with replica:
                _until_ready(replica)
                switch = Switch((primary.get_container_host_ip(), int(primary.get_exposed_port(5432))))
                switch.start()
                pair = PostgresPair(network, primary, replica, switch)
                pair.wait_streaming()
                try:
                    yield pair
                finally:
                    switch.close()


def _until_ready(container: DockerContainer, within: float = 90) -> None:
    deadline = time.monotonic() + within
    while True:
        out = container.exec(["pg_isready", "-U", "drop", "-d", "drop", "-h", "127.0.0.1"])
        if out.exit_code == 0:
            return
        if time.monotonic() > deadline:
            raise AssertionError(f"postgres never got ready: {out.output!r}")
        time.sleep(0.5)
