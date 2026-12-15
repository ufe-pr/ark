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
    pid: Annotated[int, Field(gt=1)] | None = None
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


def _process_command(pid: int) -> str:
    result = run(None, ["ps", "-ww", "-p", str(pid), "-o", "command="], capture=True)
    if result.returncode == 0 and result.stdout.strip():
        return result.stdout.strip()
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return ""
    except PermissionError:
        pass
    raise StrategyError(f"Could not inspect process {pid} with ps. Check host process access and retry.")


def _matches(command: str, identity: str) -> bool:
    executable, separator, arguments = command.partition(" -name ")
    return bool(separator) and Path(executable).name == "qemu-system-x86_64" and arguments.split()[:1] == [identity]


def _session_pid(directory: Path, state: Session) -> int | None:
    if state.pid is not None:
        return state.pid if _matches(_process_command(state.pid), state.identity) else None

    # Recovery after the daemon launched but before its PID was recorded.
    pid_file = directory / "qemu.pid"
    try:
        pid = int(pid_file.read_text()) if not pid_file.is_symlink() else 0
    except (OSError, ValueError):
        pid = 0
    if pid > 1 and _matches(_process_command(pid), state.identity):
        return pid
    result = run(None, ["ps", "-ww", "-A", "-o", "pid=", "-o", "command="], capture=True)
    if result.returncode or not result.stdout.strip():
        raise StrategyError(f"Could not recover the QEMU process identity {state.identity} with ps. Check {directory}.")
    for line in result.stdout.splitlines():
        candidate, _, command = line.strip().partition(" ")
        if candidate.isdecimal() and int(candidate) > 1 and _matches(command.lstrip(), state.identity):
            return int(candidate)
    return None


def _stop(directory: Path, state: Session) -> bool:
    pid = _session_pid(directory, state)
    if pid is None:
        return False
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return False
    except OSError as exc:
        raise StrategyError(f"Could not stop QEMU process {pid}: {exc.strerror}.") from None
    deadline = monotonic() + 10
    while monotonic() < deadline:
        if not _matches(_process_command(pid), state.identity):
            return True
        sleep(0.1)
    raise StrategyError(f"QEMU process {pid} did not exit. Check {directory / 'serial.log'} and retry stop.")


def _ready(state: Session, pid: int, timeout: int) -> bool:
    deadline = monotonic() + timeout
    while monotonic() < deadline and _matches(_process_command(pid), state.identity):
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
    directory = _directory(root, target, name)
    state = _read(directory)
    pid = _session_pid(directory, state) if state is not None else None
    if pid is None:
        raise StrategyError(f"QEMU session '{name}' for target '{target}' is stale or missing. Run the declared boot action.")
    if _ready(state, pid, 3):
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
        pid = _session_pid(state_dir, state) if state is not None else None
        if pid is not None:
            if (state.disk, state.format, state.machine, state.port, state.memory_mib) != (
                str(disk), format, machine, port, memory_mib,
            ):
                raise StrategyError(f"Stop QEMU session '{session}' before changing its boot settings.")
        else:
            _process_command(os.getpid())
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
            state = Session(disk=str(disk), format=format, machine=machine, port=port, memory_mib=memory_mib, identity=identity)
            _write(state_dir, state)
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
            pid = _session_pid(state_dir, state)
            if pid is None:
                raise StrategyError(f"QEMU exited during launch. Check {serial} before retrying boot.")
        if state.pid is None:
            state = state.model_copy(update={"pid": pid})
            _write(state_dir, state)
        if not _ready(state, pid, ssh_timeout):
            raise StrategyError(
                f"QEMU SSH is unavailable on port {port}. Check {state_dir / 'serial.log'} or run the declared stop action."
            )
    return StrategyResult(True, f"QEMU session {session} is ready on 127.0.0.1:{port}.",
                          data={"session": session, "port": port})


def stop(context: StrategyContext, *, session: Name = "default") -> StrategyResult:
    """Stop a QEMU session identified by its saved process identity."""
    state_dir = _directory(context.project_root, context.target_name, session)
    with _locked(state_dir):
        state = _read(state_dir)
        stopped = state is not None and _stop(state_dir, state)
        (state_dir / "session.json").unlink(missing_ok=True)
    message = f"Stopped QEMU session {session}." if stopped else f"QEMU session {session} was already stopped."
    return StrategyResult(True, message)


def logs(context: StrategyContext, *, session: Name = "default") -> StrategyResult:
    """Read serial output from the current or most recent QEMU session."""
    serial = _directory(context.project_root, context.target_name, session) / "serial.log"
    if serial.is_symlink() or not serial.is_file():
        raise StrategyError(f"QEMU serial log is unavailable at {serial}.")
    return StrategyResult(True, serial.read_text(encoding="utf-8", errors="replace"))
