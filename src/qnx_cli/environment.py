"""Run tools on a Linux host or in an existing Lima instance."""

from __future__ import annotations

import os
import platform
import re
import secrets
import subprocess
import tempfile
from pathlib import Path, PurePosixPath
from typing import BinaryIO, Literal, Self, Sequence

from pydantic import BaseModel, ConfigDict, ValidationError, model_validator
from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError


class EnvironmentError(RuntimeError):
    pass


class BuildEnvironment(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    backend: Literal["native", "lima"]
    instance: str | None = None
    sdp: Literal["8.0"] = "8.0"
    root: str
    script: str
    guest_architecture: Literal["aarch64", "x86_64"]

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
        return run(self.instance, argv, cwd=cwd, capture=capture)

    def run_qnx(
        self, argv: Sequence[str], *, cwd: Path | None = None, capture: bool = False
    ) -> subprocess.CompletedProcess[str]:
        return self.run(self._qnx_command(argv), cwd=cwd, capture=capture)

    def open_shell(self) -> subprocess.CompletedProcess[str]:
        shell = ["bash", "--noprofile", "--norc"]
        if self.instance is None:
            return self.run_qnx(shell)
        guest_shell = ["bash", "-c", 'cd -- "$HOME" && exec "$@"', "qnx-shell", *shell]
        command = ["limactl", "shell", "--start", "--workdir", "/", self.instance, "--"]
        return run(None, [*command, *self._qnx_command(guest_shell)])

    def _qnx_command(self, argv: Sequence[str]) -> list[str]:
        return ["bash", "-c", _QNX_WRAPPER, "qnx-wrapper", self.script, self.root, *argv]

    def verify_mount(self, cwd: Path) -> None:
        if self.backend == "native":
            return
        token = secrets.token_hex(16)
        with tempfile.TemporaryDirectory(prefix=".qnx-mount-", dir=cwd) as directory:
            probe = Path(directory, "probe")
            probe.write_text(token, encoding="ascii")
            result = self.run(
                ["bash", "-c", 'test "$(cat -- "$1")" = "$2" && printf %s "$3" > "$1"',
                 "qnx-mount", str(probe.relative_to(cwd)), token, token[::-1]],
                cwd=cwd,
                capture=True,
            )
            if result.returncode or probe.read_text(encoding="ascii") != token[::-1]:
                raise EnvironmentError(f"Mount {cwd} read/write at the same path in Lima instance {self.instance}.")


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
        command = ["limactl", "shell", "--workdir", str(cwd) if cwd else "/", instance, "--", *argv]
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


def record_path() -> Path:
    config = os.environ.get("XDG_CONFIG_HOME")
    return (Path(config) if config else Path.home() / ".config") / "qnx" / "environment.yaml"


def read_environment() -> BuildEnvironment | None:
    path = record_path()
    try:
        with path.open(encoding="utf-8") as stream:
            return BuildEnvironment.model_validate(YAML(typ="safe").load(stream))
    except FileNotFoundError:
        return None
    except (OSError, ValidationError, YAMLError, UnicodeError):
        raise EnvironmentError(f"Invalid environment record at {path}. Check it and rerun qnx up.") from None


def save_environment(environment: BuildEnvironment) -> None:
    path = record_path()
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
