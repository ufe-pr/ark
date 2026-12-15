"""Run tools on a Linux host or in an existing Lima instance."""

from __future__ import annotations

import fcntl
import os
import platform
import re
import signal
import subprocess
import tempfile
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import BinaryIO, Iterator, Literal, Self, Sequence

from pydantic import BaseModel, ConfigDict, PrivateAttr, ValidationError, model_validator
from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError


class EnvironmentError(RuntimeError):
    def __init__(self, message: str, *, exit_code: int = 1) -> None:
        super().__init__(message)
        self.exit_code = exit_code


class InvalidEnvironmentRecord(EnvironmentError):
    pass


class BuildEnvironment(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    backend: Literal["native", "lima"]
    instance: str | None = None
    sdp: Literal["8.0"] = "8.0"
    root: str
    script: str
    guest_architecture: Literal["aarch64", "x86_64"]
    _checkout: Path | None = PrivateAttr(default=None)

    @model_validator(mode="after")
    def check_paths(self) -> Self:
        if self.backend == "lima":
            if not self.instance or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", self.instance):
                raise ValueError("A valid Lima instance name is required")
        elif self.instance is not None:
            raise ValueError("Native environments do not have a Lima instance")
        root = PurePosixPath(self.root)
        script = PurePosixPath(self.script)
        if not root.is_absolute() or ".." in root.parts:
            raise ValueError("Use absolute SDP paths under the installation root")
        if script.parent != root or script.name != "qnxsdp-env.sh":
            raise ValueError("The SDP root must contain qnxsdp-env.sh")
        return self

    def run(
        self, argv: Sequence[str], *, cwd: Path | None = None, capture: bool = False
    ) -> subprocess.CompletedProcess[str]:
        if self.instance is None:
            return run(None, argv, cwd=cwd, capture=capture)
        return _run_lima_command(self.instance, argv, cwd=cwd, capture=capture)

    def run_qnx(
        self, argv: Sequence[str], *, cwd: Path | None = None, capture: bool = False
    ) -> subprocess.CompletedProcess[str]:
        command = self._qnx_command(argv)
        if self.instance is None or self._checkout is None:
            return self.run(command, cwd=cwd, capture=capture)
        from .checkout_access import CheckoutCleanupError, checkout_access

        result = None
        try:
            with checkout_access(self.instance, self._checkout):
                result = self.run(command, cwd=cwd or self._checkout, capture=capture)
                return result
        except CheckoutCleanupError as exc:
            if result is not None and result.returncode:
                code = result.returncode if result.returncode > 0 else 128 - result.returncode
                tool = argv[0] if argv else "SDK command"
                raise EnvironmentError(f"{tool} exited with status {code}. {exc}", exit_code=code) from None
            raise

    def for_checkout(self, root: Path) -> Self:
        environment = self.model_copy()
        environment._checkout = root
        return environment

    def open_shell(self) -> subprocess.CompletedProcess[str]:
        shell = ["bash", "--noprofile", "--norc"]
        if self.instance is None:
            return self.run_qnx(shell)
        guest_shell = ["bash", "-c", 'cd -- "$HOME" && exec "$@"', "qnx-shell", *shell]
        command = ["limactl", "shell", "--start", "--workdir", "/", self.instance, "--"]
        return run(None, [*command, *self._qnx_command(guest_shell)])

    def _qnx_command(self, argv: Sequence[str]) -> list[str]:
        return ["bash", "-c", _QNX_WRAPPER, "qnx-wrapper", self.script, self.root, *argv]

_QNX_WRAPPER = r'''
script=$1
root=$2
shift 2
if ! source "$script" >/dev/null; then
    echo "Cannot load the SDP environment script." >&2
    exit 1
fi
if [[ "$QNX_HOST" != "$root/host/linux/x86_64" ||
      "$QNX_TARGET" != "$root/target/qnx" ||
      ! -d "$QNX_TARGET" ||
      "$(command -v qcc)" != "$QNX_HOST/usr/bin/qcc" ||
      ! -x "$QNX_HOST/usr/bin/qcc" ]]; then
    echo "The SDK environment does not resolve to the selected Linux QNX compiler and sysroot." >&2
    exit 1
fi
exec "$@"
'''


# The host owns the SSH input pipe for the lifetime of a noninteractive command.
# EOF, including a disconnection, tells the guest supervisor to stop its process group.
_LIMA_SUPERVISOR = """
import os, select, signal, subprocess, sys, time
try:
    child = subprocess.Popen(sys.argv[1:], stdin=subprocess.DEVNULL, start_new_session=True)
except FileNotFoundError:
    print(f'Could not start {sys.argv[1]}.', file=sys.stderr)
    sys.exit(127)
while child.poll() is None:
    if select.select([0], [], [], 0.05)[0] and not os.read(0, 1):
        try:
            os.killpg(child.pid, signal.SIGTERM)
            time.sleep(0.25)
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        child.wait()
        sys.exit(130)
sys.exit(child.returncode if child.returncode >= 0 else 128 - child.returncode)
"""


def _run_lima_command(
    instance: str, argv: Sequence[str], *, cwd: Path | None, capture: bool,
) -> subprocess.CompletedProcess[str]:
    command = lima_shell(instance, ["python3", "-c", _LIMA_SUPERVISOR, *argv], cwd=cwd)
    mode = subprocess.PIPE if capture else None
    try:
        with subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=mode, stderr=mode, text=True, errors="replace",
            start_new_session=True,
        ) as process:
            # communicate must leave the pipe open during ordinary execution.
            cancellation, process.stdin = process.stdin, None
            with cancellation:
                try:
                    stdout, stderr = process.communicate()
                except KeyboardInterrupt:
                    cancellation.close()
                    try:
                        process.communicate(timeout=4)
                    except subprocess.TimeoutExpired:
                        try:
                            os.killpg(process.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                    raise
            return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)
    except OSError as exc:
        raise EnvironmentError(f"Could not start limactl: {exc.strerror}") from None


def lima_shell(instance: str, argv: Sequence[str], *, cwd: Path | None = None) -> list[str]:
    return ["limactl", "shell", "--workdir", str(cwd) if cwd else "/", instance, "--", *argv]


def run(
    instance: str | None,
    argv: Sequence[str],
    *,
    cwd: Path | None = None,
    capture: bool = False,
    stdin: BinaryIO | None = None,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    if instance is None:
        command = list(argv)
    else:
        command = lima_shell(instance, argv, cwd=cwd)
    try:
        return subprocess.run(
            command,
            cwd=cwd if instance is None else None,
            capture_output=capture,
            stdin=stdin,
            input=input_text,
            text=True,
            errors="replace",
            check=False,
        )
    except OSError as exc:
        raise EnvironmentError(f"Could not start {command[0]}: {exc.strerror}") from None


def _record_directory() -> Path:
    config = os.environ.get("XDG_CONFIG_HOME")
    return (Path(config) if config else Path.home() / ".config") / "qnx"


def selected_instance(override: str | None = None) -> str | None:
    if override is not None:
        return override
    return "qnx-dev" if platform.system() == "Darwin" else None


def environment_path(instance: str | None) -> Path:
    if instance is None:
        return _record_directory() / "environments" / "native.yaml"
    lima_home = Path(os.environ.get("LIMA_HOME") or Path.home() / ".lima").expanduser().resolve()
    inventory = sha256(os.fsencode(lima_home)).hexdigest()[:16]
    return _record_directory() / "environments" / inventory / f"{instance}.yaml"


@contextmanager
def lock_environment(instance: str | None) -> Iterator[None]:
    path = environment_path(instance).with_suffix(".lock")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield


def read_environment(instance: str | None) -> BuildEnvironment | None:
    path = environment_path(instance)
    try:
        with path.open(encoding="utf-8") as stream:
            environment = BuildEnvironment.model_validate(YAML(typ="safe").load(stream))
            if environment.instance != instance:
                raise InvalidEnvironmentRecord(f"Unexpected instance in {path}. Rerun ark up.")
            return environment
    except FileNotFoundError:
        return None
    except (ValidationError, YAMLError, UnicodeError):
        raise InvalidEnvironmentRecord(f"Invalid environment record at {path}. Rerun ark up.") from None
    except OSError as exc:
        raise EnvironmentError(f"Could not read environment record at {path}: {exc.strerror}.") from None


def save_environment(environment: BuildEnvironment) -> None:
    path = environment_path(environment.instance)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            YAML(typ="safe").dump(environment.model_dump(), stream)
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def host_description() -> str:
    return f"{platform.system()} {platform.machine()}"
