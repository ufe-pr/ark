"""Manage x86-64 QEMU processes on the host."""

import fcntl
import json
import os
import re
import signal
import socket
import tempfile
from contextlib import contextmanager
from pathlib import Path
from time import monotonic, sleep
from typing import Annotated, Iterator, Literal
from uuid import uuid4

from pydantic import Field, ValidationError

from .config import ConfigModel, Name
from .contracts import StrategyContext, StrategyError, StrategyResult
from .environment import run


DiskFormat = Literal["raw", "qcow2", "vmdk"]
Machine = Literal["pc", "q35"]
ForwardPort = Annotated[int, Field(ge=1024, le=65535)]
MemoryMiB = Annotated[int, Field(ge=128, le=8192)]
Timeout = Annotated[int, Field(ge=1, le=180)]


class Session(ConfigModel):
    disk: str
    format: DiskFormat
    machine: Machine
    port: ForwardPort
    memory_mib: MemoryMiB
    pid: Annotated[int, Field(gt=1)]
    identity: Annotated[str, Field(pattern=r"^qnx-[a-f0-9]{32}$")]


def _directory(root: Path, target: str | None, session: str) -> Path:
    if target is None or any(not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]*", label) for label in (target, session)):
        raise StrategyError("Use a named target and valid QEMU session ID.")
    path = root / ".qnx" / "state" / "qemu" / target / session
    if path.resolve() != path:
        raise StrategyError("QEMU state must stay in the project's .qnx/state directory.")
    return path


@contextmanager
def _locked(directory: Path) -> Iterator[None]:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)


def _read(directory: Path) -> Session | None:
    try:
        path = directory / "session.json"
        if path.is_symlink():
            raise StrategyError("QEMU session record must be a regular local file.")
        return Session.model_validate_json(path.read_bytes())
    except FileNotFoundError:
        return None
    except (OSError, ValidationError) as exc:
        raise StrategyError(f"Invalid QEMU session record at {directory / 'session.json'}.") from exc


def _write(directory: Path, state: Session) -> None:
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(state.model_dump_json() + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(directory / "session.json")
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _running(state: Session) -> bool:
    result = run(None, ["ps", "-ww", "-p", str(state.pid), "-o", "command="], capture=True)
    command = result.stdout.strip().split()
    return (result.returncode == 0 and bool(command)
            and Path(command[0]).name == "qemu-system-x86_64" and command[1:3] == ["-name", state.identity])


def _stop(state: Session) -> bool:
    if not _running(state):
        return False
    try:
        os.kill(state.pid, signal.SIGTERM)
    except ProcessLookupError:
        return False
    deadline = monotonic() + 10
    while monotonic() < deadline:
        if not _running(state):
            return True
        sleep(0.1)
    raise StrategyError(f"QEMU process {state.pid} did not exit.")


def _ready(state: Session, timeout: int) -> bool:
    deadline = monotonic() + timeout
    while monotonic() < deadline and _running(state):
        try:
            with socket.create_connection(("127.0.0.1", state.port), timeout=1) as connection:
                with connection.makefile("rb") as banner:
                    if banner.readline(256).startswith(b"SSH-"):
                        return True
        except OSError:
            pass
        sleep(0.25)
    return False


def session_port(root: Path, target: str, name: str) -> int:
    state = _read(_directory(root, target, name))
    if state is None or not _running(state):
        raise StrategyError(f"QEMU session '{name}' for target '{target}' is stale or missing. Run the declared boot action.")
    if _ready(state, 3):
        return state.port
    raise StrategyError(f"QEMU session '{name}' is running, but its SSH endpoint 127.0.0.1:{state.port} is unavailable.")


def boot(
    context: StrategyContext, *, disk: Path, format: DiskFormat, machine: Machine, port: ForwardPort,
    memory_mib: MemoryMiB = 512, ssh_timeout: Timeout = 60, session: Name = "default",
) -> StrategyResult:
    """Boot an x86-64 QNX disk under QEMU and wait for SSH on the loopback forward."""
    if context.target is None or context.target.arch != "x86_64":
        raise StrategyError("QEMU boot requires an x86_64 target.")
    root = context.project_root
    disk = (root / disk).resolve()
    if not disk.is_file():
        raise StrategyError(f"QEMU disk is missing: {disk}.")
    state_dir = _directory(root, context.target_name, session)
    with _locked(state_dir):
        state = _read(state_dir)
        launched_here = state is None or not _running(state)
        if not launched_here:
            if (state.disk, state.format, state.machine, state.port, state.memory_mib) != (
                str(disk), format, machine, port, memory_mib,
            ):
                raise StrategyError(f"Stop QEMU session '{session}' before changing its boot settings.")
        else:
            image = run(None, ["qemu-img", "info", "--output=json", str(disk)], capture=True)
            if image.returncode:
                raise StrategyError(f"Could not inspect QEMU disk {disk} (exit {image.returncode}).",
                                    exit_code=image.returncode)
            try:
                info = json.loads(image.stdout)
            except json.JSONDecodeError:
                raise StrategyError("QEMU returned invalid disk metadata.") from None
            if info.get("format") != format or not info.get("virtual-size"):
                raise StrategyError(f"QEMU disk {disk} must have format {format} and a nonzero size.")
            serial, pid_file = state_dir / "serial.log", state_dir / "qemu.pid"
            if serial.is_symlink() or pid_file.is_symlink():
                raise StrategyError("Use regular files for the QEMU serial log and PID.")
            pid_file.unlink(missing_ok=True)
            identity = "qnx-" + uuid4().hex
            escaped_disk = str(disk).replace(",", ",,")
            launched = run(None, [
                "qemu-system-x86_64", "-name", identity,
                "-machine", f"{machine},accel=tcg", "-cpu", "max", "-m", str(memory_mib),
                "-display", "none", "-monitor", "none", "-serial", f"file:{serial}",
                "-pidfile", str(pid_file), "-daemonize", "-snapshot",
                "-drive", f"file={escaped_disk},format={format}",
                "-netdev", f"user,id=network,hostfwd=tcp:127.0.0.1:{port}-:22", "-device", "virtio-net-pci,netdev=network",
            ], capture=True)
            if launched.returncode:
                raise StrategyError(f"QEMU could not start (exit {launched.returncode}). {launched.stderr.strip()}",
                                    exit_code=launched.returncode)
            try:
                state = Session(
                    disk=str(disk), format=format, machine=machine, port=port,
                    memory_mib=memory_mib, pid=int(pid_file.read_text()), identity=identity,
                )
            except (OSError, ValueError) as exc:
                raise StrategyError(f"QEMU started but its PID could not be read at {pid_file}.") from exc
        try:
            if launched_here:
                _write(state_dir, state)
            if not _ready(state, ssh_timeout):
                raise StrategyError(f"QEMU SSH is unavailable on port {port}. Check {state_dir / 'serial.log'}.")
        except (Exception, KeyboardInterrupt):
            if launched_here:
                _stop(state)
                (state_dir / "session.json").unlink(missing_ok=True)
            raise
    return StrategyResult(True, f"QEMU session {session} is ready on 127.0.0.1:{port}.",
                          data={"session": session, "port": port})


def stop(context: StrategyContext, *, session: Name = "default") -> StrategyResult:
    """Stop a QEMU session identified by its saved process identity."""
    state_dir = _directory(context.project_root, context.target_name, session)
    with _locked(state_dir):
        state = _read(state_dir)
        stopped = state is not None and _stop(state)
        (state_dir / "session.json").unlink(missing_ok=True)
    message = f"Stopped QEMU session {session}." if stopped else f"QEMU session {session} was already stopped."
    return StrategyResult(True, message)


def logs(context: StrategyContext, *, session: Name = "default") -> StrategyResult:
    """Read serial output from the current or most recent QEMU session."""
    serial = _directory(context.project_root, context.target_name, session) / "serial.log"
    if serial.is_symlink() or not serial.is_file():
        raise StrategyError(f"QEMU serial log is unavailable at {serial}.")
    return StrategyResult(True, serial.read_text(encoding="utf-8", errors="replace"))
