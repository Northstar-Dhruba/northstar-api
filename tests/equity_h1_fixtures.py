"""EI-7H H1 process helpers: real operator and E1 processes, real loopback HTTP (tests only).

Nothing here is imported by production code. The helpers start the installed
console scripts as separate operating-system processes:

- ``northstar-equity-operator journey build --database PATH``, in an environment
  without any ``NORTHSTAR_*`` setting, so the operator's protection of a
  configured database is neither triggered nor hidden;
- ``northstar-equity-api --host 127.0.0.1 --port P``, in an environment whose only
  Northstar setting is ``NORTHSTAR_EQUITY_SQLITE_PATH`` (or none, for the
  unconfigured case).

Two test-built worlds come from the accepted Infrastructure fixture chain, run
in this interpreter from the sibling northstar-infrastructure checkout: a live
writer process advanced by explicit stdin/stdout barriers (EI7-N21), and the
accepted Infrastructure N11 lifecycle construction (EI7-N11).

Requests go through the operating system's TCP stack to 127.0.0.1 with
``urllib`` and no proxy. Readiness and shutdown waits use the monotonic clock,
bounded; a process that cannot be stopped gracefully is killed, and only
processes started here are ever signalled. Logs go to files in the test's own
temporary directory.
"""

from __future__ import annotations

import json
import os
import queue
import socket
import subprocess
import sys
import sysconfig
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

READY_SECONDS = 60.0
STOP_SECONDS = 15.0
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never a proxy


def console_script(name: str) -> Path:
    """The installed console script ``name`` of this interpreter's environment."""
    scripts = Path(sysconfig.get_path("scripts"))
    for candidate in (scripts / name, scripts / f"{name}.exe"):
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(f"console script {name} is not installed in {scripts}")


def clean_environment(**northstar: str) -> dict[str, str]:
    """This process's environment without any NORTHSTAR_* setting, plus ``northstar``."""
    environment = {k: v for k, v in os.environ.items() if not k.upper().startswith("NORTHSTAR_")}
    environment.pop("PYTHONPATH", None)
    environment.update(northstar)
    return environment


@dataclass(frozen=True)
class Completed:
    code: int
    out: str
    err: str


def run_console(
    name: str, *arguments: str, cwd: Path, environ: Mapping[str, str], timeout: int = 300
) -> Completed:
    completed = subprocess.run(  # noqa: S603 -- an installed console script, fixed arguments
        [str(console_script(name)), *arguments],
        cwd=cwd,
        env=dict(environ),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    return Completed(completed.returncode, completed.stdout, completed.stderr)


def operator_build(database: Path, *, environ: Mapping[str, str] | None = None) -> Completed:
    """``northstar-equity-operator journey build --database DATABASE`` in its own process."""
    return run_console(
        "northstar-equity-operator",
        "journey",
        "build",
        "--database",
        str(database),
        cwd=database.parent,
        environ=environ if environ is not None else clean_environment(),
    )


def free_loopback_port() -> int:
    """A port the operating system just reported free on 127.0.0.1 (a race is retried)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@dataclass(frozen=True)
class Reply:
    status: int
    body: bytes
    headers: dict[str, str]

    @property
    def json(self) -> Any:
        return json.loads(self.body)

    @property
    def text(self) -> str:
        return self.body.decode("utf-8")


def http(port: int, path: str, method: str = "GET", timeout: float = 30.0) -> Reply:
    """One real HTTP request to 127.0.0.1:``port``; an error status is a Reply, not a raise."""
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method)
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            return Reply(response.status, response.read(), dict(response.headers))
    except urllib.error.HTTPError as error:
        with error:
            return Reply(error.code, error.read(), dict(error.headers))


class E1Server:
    """One running ``northstar-equity-api`` process bound to 127.0.0.1:``port``."""

    def __init__(self, process: subprocess.Popen[bytes], port: int, log: Path) -> None:
        self.process = process
        self.port = port
        self.log = log

    def get(self, path: str, method: str = "GET") -> Reply:
        return http(self.port, path, method)

    def log_text(self) -> str:
        return self.log.read_text(encoding="utf-8", errors="replace")


def _wait_ready(server: E1Server) -> None:
    deadline = time.monotonic() + READY_SECONDS
    while time.monotonic() < deadline:
        if server.process.poll() is not None:
            raise RuntimeError(f"E1 exited with {server.process.returncode}:\n{server.log_text()}")
        try:
            http(server.port, "/equity/health", timeout=2.0)
            return
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError):
            time.sleep(0.1)
    raise TimeoutError(f"E1 was not ready within {READY_SECONDS} s:\n{server.log_text()}")


def stop(process: subprocess.Popen[bytes]) -> int:
    """Stop a process this module started: terminate, wait bounded, then kill."""
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(STOP_SECONDS)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(STOP_SECONDS)
    return process.returncode


def start_e1(
    log_directory: Path, database: Path | None, port: int | None = None
) -> subprocess.Popen[bytes]:
    """Start (not wait for) E1 on ``port``; NORTHSTAR_EQUITY_SQLITE_PATH is its only setting."""
    settings = {} if database is None else {"NORTHSTAR_EQUITY_SQLITE_PATH": str(database)}
    log_directory.mkdir(parents=True, exist_ok=True)
    chosen = port if port is not None else free_loopback_port()
    log = log_directory / f"e1-{chosen}.log"
    with log.open("wb") as sink:
        process = subprocess.Popen(  # noqa: S603 -- the installed console script, fixed arguments
            [str(console_script("northstar-equity-api")), "--host", "127.0.0.1", "--port",
             str(chosen)],
            cwd=log_directory,
            env=clean_environment(**settings),
            stdin=subprocess.DEVNULL,
            stdout=sink,
            stderr=subprocess.STDOUT,
        )  # fmt: skip
    process.port = chosen  # type: ignore[attr-defined]
    process.log = log  # type: ignore[attr-defined]
    return process


@contextmanager
def e1_server(log_directory: Path, database: Path | None) -> Iterator[E1Server]:
    """A running, ready E1 process; always stopped on exit (a port race is retried)."""
    last: BaseException | None = None
    for _attempt in range(3):
        process = start_e1(log_directory, database)
        server = E1Server(process, process.port, process.log)  # type: ignore[attr-defined]
        try:
            _wait_ready(server)
        except BaseException as exc:
            stop(process)
            last = exc
            if "address already in use" in server.log_text().lower() or "10048" in (
                server.log_text()
            ):
                continue
            raise
        try:
            yield server
        finally:
            stop(process)
        return
    raise RuntimeError(f"E1 could not bind a free loopback port: {last}")


# ---------------------------------------------------------------------------
# Test-built worlds for EI7-N21 and EI7-N11, through the accepted Infrastructure chain
# ---------------------------------------------------------------------------
#
# Both run the test's own interpreter with fixed code, in the sibling
# northstar-infrastructure checkout (the layout ``equity_api_fixtures.build_worlds``
# and CI already use). Every authority row is written by the accepted fixture
# chain (tests/equity_read_only_fixtures.py: merged use cases and the accepted
# write-capable adapters); the only raw SQL is the N11 world's single statement,
# which is the accepted Infrastructure N11 lifecycle construction, unchanged.

_N21_WRITER = r"""
import json, sys
from pathlib import Path

from tests.equity_read_only_fixtures import (
    LATER_DECLARATION, base_world, issue_all, propose_strategies,
)


def say(tag, **facts):
    print(tag + " " + json.dumps(facts), flush=True)


def wait_for(tag):
    line = sys.stdin.readline().strip()
    if line != tag:
        raise SystemExit(f"expected {tag!r}, received {line!r}")


world = base_world(Path(sys.argv[1]))  # declared through b (sequence 1); TCS issued (2)
opened, activated, targeted = world.opened(), world.activated(), world.targeted()
assert world.record(opened, activated).state.value == "ACTIVE"
say("BUILT", issuance_id=world.issuance_id)
wait_for("ISSUE")
(issued,) = issue_all(world, propose_strategies(world, range(1, 2)))  # the real issuer
say("ISSUED", issuance_id=issued.recommendation.issuance_id,
    recording_sequence=issued.recording_sequence)
wait_for("DECLARE_AND_APPEND")
declaration = world.world.declare(LATER_DECLARATION).recorded.recording_sequence
appended = world.record(targeted)  # the accepted EI-6B append, TCS only
assert appended.outcome.value == "APPENDED", appended.outcome
say("APPENDED", declaration_sequence=declaration, state=appended.state.value)
wait_for("EXIT")
"""

_N11_BUILDER = r"""
import json, sys
from pathlib import Path

from tests.equity_read_only_fixtures import corrupt, session_world
from tests.equity_recommendation_acceptance_fixtures import CONFIG
from northstar_infrastructure.persistence.sqlite_equity_recommendation_lifecycle_schema import (
    LIFECYCLE_EVENTS,
)

session = session_world(Path(sys.argv[1]))
terminal = session.terminal.recommendation.issuance_id
# The accepted Infrastructure N11 lifecycle case, verbatim
# (test_n11_corrupt_required_authority_fails_the_whole_detail[lifecycle]).
corrupt(
    session.database,
    f"UPDATE {LIFECYCLE_EVENTS} SET evaluated_at_us = 1 "
    "WHERE issuance_id = ? AND event_sequence = 2",
    (terminal,),
    drop=(f"{LIFECYCLE_EVENTS}_no_update",),
    checks=False,
)
print(json.dumps({
    "terminal": terminal,
    "active": session.active.recommendation.issuance_id,
    "quiet": session.quiet.recommendation.issuance_id,
    "strategy": CONFIG.strategy.identity,
}))
"""


def _infrastructure_root() -> Path:
    from equity_api_fixtures import INFRA_ROOT

    assert (INFRA_ROOT / "tests" / "equity_read_only_fixtures.py").is_file(), (
        "the northstar-infrastructure checkout must sit beside northstar-api"
    )
    return INFRA_ROOT


def build_lifecycle_invalid_world(database: Path) -> dict[str, str]:
    """EI7-N11: the session world, then the accepted N11 lifecycle construction (one process)."""
    database.parent.mkdir(parents=True, exist_ok=True)
    completed = subprocess.run(  # noqa: S603 -- this interpreter, fixed code only
        [sys.executable, "-c", _N11_BUILDER, str(database)],
        cwd=_infrastructure_root(),
        env=clean_environment(),
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr[-4000:]
    return json.loads(completed.stdout.strip().splitlines()[-1])  # type: ignore[no-any-return]


class WriterProcess:
    """EI7-N21: one live writer process, advanced only by explicit stdin/stdout barriers.

    The writer prints ``TAG {json}`` when a step is committed and blocks on stdin
    until the test sends the next step's tag. No step depends on timing; every
    wait is bounded by the monotonic clock.
    """

    def __init__(self, process: subprocess.Popen[str]) -> None:
        self.process = process
        self._lines: queue.Queue[str | None] = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        assert self.process.stdout is not None
        for line in self.process.stdout:
            self._lines.put(line.rstrip("\n"))
        self._lines.put(None)

    def expect(self, tag: str, seconds: float = 600.0) -> dict[str, Any]:
        """Block until the writer reports ``tag`` (it has committed that step)."""
        deadline = time.monotonic() + seconds
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"the writer did not report {tag} within {seconds} s")
            try:
                line = self._lines.get(timeout=remaining)
            except queue.Empty:
                continue
            if line is None:
                raise RuntimeError(f"the writer exited ({self.process.wait(STOP_SECONDS)}) "
                                   f"before {tag}")  # fmt: skip
            name, _, payload = line.partition(" ")
            if name == tag:
                return json.loads(payload)  # type: ignore[no-any-return]

    def send(self, tag: str) -> None:
        """Release the writer's next step."""
        assert self.process.stdin is not None
        self.process.stdin.write(tag + "\n")
        self.process.stdin.flush()


@contextmanager
def n21_writer(log_directory: Path, database: Path) -> Iterator[WriterProcess]:
    """The N21 writer over ``database``; released with EXIT and always stopped on exit."""
    log_directory.mkdir(parents=True, exist_ok=True)
    database.parent.mkdir(parents=True, exist_ok=True)
    with (log_directory / "n21-writer.log").open("w", encoding="utf-8") as sink:
        process = subprocess.Popen(  # noqa: S603 -- this interpreter, fixed code only
            [sys.executable, "-c", _N21_WRITER, str(database)],
            cwd=_infrastructure_root(),
            env=clean_environment(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=sink,
            text=True,
            encoding="utf-8",
        )
    writer = WriterProcess(process)
    try:
        yield writer
        writer.send("EXIT")
        assert process.wait(STOP_SECONDS) == 0, (log_directory / "n21-writer.log").read_text()
    finally:
        stop(process)  # type: ignore[arg-type]


def manifest(directory: Path) -> dict[str, str]:
    """Every file in ``directory`` with its SHA-256 (the database and every sidecar)."""
    import hashlib

    return {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(directory.iterdir())
        if p.is_file() and not p.name.endswith(".log")
    }
