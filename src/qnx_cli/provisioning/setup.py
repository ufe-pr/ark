"""Discover and verify a reusable QNX SDP installation."""

import base64
import platform
import re
import subprocess
from importlib.resources import as_file, files
from io import BytesIO
from pathlib import PurePosixPath

from ..compiler import VARIANTS, verify_elf
from ..environment import BuildEnvironment, EnvironmentError, read_environment, run, save_environment

_INSTANCE_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*")
_FIND_SDP = r'''
for root in "$HOME/qnx800" /opt/qnx800 /mnt/lima-*/qnx800; do
    if [ -f "$root/qnxsdp-env.sh" ]; then
        realpath -- "$root"
    fi
done
exit 0
'''
_SMOKE_BUILD = r'''
set -e
scratch=$(mktemp -d /tmp/qnx-smoke.XXXXXX)
trap 'rm -f -- "$scratch/main.c" "$scratch/hello"; rmdir -- "$scratch"' EXIT
cd "$scratch"
printf '%s\n' "$1" > main.c
qcc -V "$2" main.c -o hello >&2
base64 hello
'''


class LimaSelection(EnvironmentError):
    def __init__(self, names: list[str]) -> None:
        super().__init__("Run qnx up in a terminal to select or create a Lima build VM.")
        self.names = names


class MissingSdp(EnvironmentError):
    def __init__(self, instance: str | None, architecture: str, destination: str | None) -> None:
        super().__init__("No QNX SDP installation was found.")
        self.instance = instance
        self.architecture = architecture
        self.destination = destination


def _probe_os(instance: str | None) -> tuple[str, str]:
    result = run(instance, ["uname", "-sm"], capture=True)
    if result.returncode:
        raise EnvironmentError(f"Cannot reach Lima instance {instance}. Start it and retry qnx up.")
    system, _, architecture = result.stdout.strip().partition(" ")
    if system != "Linux" or architecture not in {"x86_64", "aarch64"}:
        raise EnvironmentError(f"Expected an x86-64 or AArch64 Linux build environment, got {system} {architecture}.")
    return system, architecture


def _select_lima() -> str:
    try:
        result = subprocess.run(
            ["limactl", "list", "--format", "{{.Name}}"], capture_output=True, text=True, check=False
        )
    except FileNotFoundError:
        raise EnvironmentError("Install Lima and prepare a Linux instance before running qnx up.") from None
    names = result.stdout.split()
    if result.returncode:
        raise EnvironmentError("Could not list Lima instances. Check limactl list.")
    if "qnx-dev" in names:
        return "qnx-dev"
    if len(names) != 1:
        raise LimaSelection(names)
    return names[0]


def create_lima(instance: str) -> None:
    if platform.machine() != "arm64":
        raise EnvironmentError("The managed Lima template requires Apple Silicon. Use an existing x86-64 Linux VM.")
    with as_file(files("qnx_cli").joinpath("templates", "lima.yaml")) as path:
        result = run(None, ["limactl", "start", "--tty=false", "--name", instance, str(path)], capture=True)
    if result.returncode:
        details = "\n".join(result.stderr.strip().splitlines()[-8:])
        raise EnvironmentError(f"Could not create the build environment {instance}.\n{details}")


def _canonical_root(instance: str | None, root: str | None) -> str:
    if root is None:
        result = run(instance, ["bash", "-c", _FIND_SDP], capture=True)
        candidates = list(dict.fromkeys(result.stdout.splitlines()))
        if result.returncode:
            raise EnvironmentError("Could not inspect the build environment for SDP installations.")
        if len(candidates) > 1:
            raise EnvironmentError("Multiple SDP installations found. Choose one with --sdp-root.")
        if not candidates:
            raise FileNotFoundError
        return candidates[0]

    if not PurePosixPath(root).is_absolute() or ".." in PurePosixPath(root).parts:
        raise EnvironmentError("Provide an absolute --sdp-root path in the build environment.")
    result = run(
        instance, ["bash", "-c", 'test -f "$1/qnxsdp-env.sh" || exit 3; realpath -e -- "$1"', "qnx-sdp", root],
        capture=True,
    )
    if result.returncode == 3:
        raise FileNotFoundError
    if result.returncode:
        raise EnvironmentError(f"Cannot resolve SDP root {root} in the build environment.")
    return result.stdout.rstrip("\n")


def probe_compiler(environment: BuildEnvironment) -> str:
    result = environment.run_qnx(["qcc", "-V"], capture=True)
    variants = f"{result.stdout}\n{result.stderr}"
    if result.returncode or not all(
        re.search(rf",{re.escape(variant)}(?:\s|$)", variants) for variant in VARIANTS.values()
    ):
        raise EnvironmentError(
            "SDP compiler probe failed. Check the qnxsdp-env.sh path, x86-64 Linux runtime and guest license."
        )
    macros = environment.run_qnx(
        ["qcc", "-V", VARIANTS["aarch64le"], "-E", "-dM", "-x", "c", "/dev/null"], capture=True
    )
    if macros.returncode or not re.search(r"(?m)^#define __QNX__ 800$", macros.stdout):
        raise EnvironmentError("The compiler did not identify itself as SDP 8.0. Check qnx up --sdp-root.")
    version = re.search(r"(?m)^\s*([\d.]+),gcc_ntoaarch64le(?:\s|$)", variants)
    return version.group(1) if version else "available"


def smoke_build(environment: BuildEnvironment) -> None:
    source = files("qnx_cli").joinpath("templates", "hello-world", "main.c").read_text(encoding="utf-8")
    result = environment.run_qnx(
        ["bash", "-c", _SMOKE_BUILD, "qnx-smoke", source, VARIANTS["aarch64le"]], capture=True
    )
    if result.returncode:
        raise EnvironmentError(f"QNX compiler smoke test failed (exit {result.returncode}). Check the SDK and license.")
    try:
        output = base64.b64decode("".join(result.stdout.splitlines()), validate=True)
    except ValueError:
        raise EnvironmentError("The compiler smoke test returned an unreadable artifact.") from None
    verify_elf(BytesIO(output), "aarch64le")


def ensure_environment(
    *, instance: str | None = None, sdp_root: str | None = None
) -> tuple[BuildEnvironment, str]:
    existing = read_environment()
    if instance is None and existing is not None:
        instance = existing.instance
    if instance is None and platform.system() == "Darwin":
        instance = _select_lima()
    if instance is not None:
        if not _INSTANCE_NAME.fullmatch(instance):
            raise EnvironmentError("Provide a valid Lima instance name.")
        if run(instance, ["true"], capture=True).returncode:
            started = run(None, ["limactl", "start", "--tty=false", instance], capture=True)
            if started.returncode:
                details = "\n".join(started.stderr.strip().splitlines()[-8:])
                raise EnvironmentError(f"Could not start the build environment {instance}.\n{details}")
    _, architecture = _probe_os(instance)
    if instance is None and architecture != "x86_64":
        raise EnvironmentError("Native builds require x86-64 Linux. Use an existing x86-capable Lima instance.")

    if sdp_root is None and existing is not None and existing.instance == instance:
        sdp_root = existing.root
    try:
        root = _canonical_root(instance, sdp_root)
    except FileNotFoundError:
        raise MissingSdp(instance, architecture, sdp_root) from None
    environment = BuildEnvironment(
        backend="lima" if instance else "native",
        instance=instance,
        root=root,
        script=str(PurePosixPath(root, "qnxsdp-env.sh")),
        guest_architecture=architecture,
    )
    version = probe_compiler(environment)
    smoke_build(environment)
    save_environment(environment)
    return environment, version
