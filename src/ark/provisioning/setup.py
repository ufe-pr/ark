"""Discover and verify a reusable QNX SDP installation."""

import base64
import json
import platform
import re
from importlib.resources import as_file, files
from io import BytesIO
from pathlib import PurePosixPath
from time import monotonic, sleep

from ..compiler import VARIANTS, verify_elf
from ..environment import BuildEnvironment, EnvironmentError, run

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


class MissingSdp(EnvironmentError):
    pass


def _probe_os(instance: str | None) -> tuple[str, str]:
    deadline = monotonic() + 60
    while True:
        result = run(instance, ["uname", "-sm"], capture=True)
        if not result.returncode:
            break
        # Lima may report Running before SSH is ready, including after a canceled start.
        if instance is None or monotonic() >= deadline:
            location = f"Lima instance {instance}" if instance else "the native build environment"
            raise EnvironmentError(f"Cannot reach {location}. Retry ark up.")
        sleep(1)
    system, _, architecture = result.stdout.strip().partition(" ")
    if system != "Linux" or architecture not in {"x86_64", "aarch64"}:
        raise EnvironmentError(f"Expected an x86-64 or AArch64 Linux build environment, got {system} {architecture}.")
    return system, architecture


def lima_status(instance: str) -> str | None:
    result = run(None, ["limactl", "list", "--json"], capture=True)
    if result.returncode:
        raise EnvironmentError("Could not list Lima instances. Check limactl list.")
    try:
        entries = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
        return next((entry["status"] for entry in entries if entry["name"] == instance), None)
    except (ValueError, KeyError, TypeError):
        raise EnvironmentError("Lima returned an unreadable instance inventory.") from None


def create_lima(instance: str) -> None:
    if platform.machine() != "arm64":
        raise EnvironmentError("The managed Lima template requires Apple Silicon. Use an existing x86-64 Linux VM.")
    with as_file(files("ark").joinpath("templates", "lima.yaml")) as path:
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


def probe_compiler(environment: BuildEnvironment, architecture: str) -> str:
    variant = VARIANTS.get(architecture)
    if variant is None:
        raise EnvironmentError(f"Unsupported toolchain architecture {architecture!r}. Choose x86_64 or aarch64le.")
    result = environment.run_qnx(["qcc", "-V"], capture=True)
    variants = f"{result.stdout}\n{result.stderr}"
    if result.returncode or not re.search(rf",{re.escape(variant)}(?:\s|$)", variants):
        raise EnvironmentError(
            f"The SDP at {environment.root} cannot run the {architecture} compiler. "
            "Check the SDK, Linux compiler runtime and license, or use ark up --sdp-root with another SDK."
        )
    macros = environment.run_qnx(
        ["qcc", "-V", variant, "-E", "-dM", "-x", "c", "/dev/null"], capture=True
    )
    if macros.returncode or not re.search(r"(?m)^#define __QNX__ 800$", macros.stdout):
        raise EnvironmentError("The compiler did not identify itself as SDP 8.0. Check ark up --sdp-root.")
    version = re.search(rf"(?m)^\s*([\d.]+),{re.escape(variant)}(?:\s|$)", variants)
    return version.group(1) if version else "available"


def smoke_build(environment: BuildEnvironment, architecture: str) -> None:
    source = files("ark").joinpath("templates", "hello-world", "main.c").read_text(encoding="utf-8")
    result = environment.run_qnx(
        ["bash", "-c", _SMOKE_BUILD, "qnx-smoke", source, VARIANTS[architecture]], capture=True
    )
    if result.returncode:
        raise EnvironmentError(f"QNX compiler smoke test failed (exit {result.returncode}). Check the SDK and license.")
    try:
        output = base64.b64decode("".join(result.stdout.splitlines()), validate=True)
    except ValueError:
        raise EnvironmentError("The compiler smoke test returned an unreadable artifact.") from None
    verify_elf(BytesIO(output), architecture)


def start_environment(instance: str | None) -> str:
    if instance is not None:
        status = lima_status(instance)
        if status is None:
            create_lima(instance)
        elif status != "Running":
            started = run(None, ["limactl", "start", "--tty=false", instance], capture=True)
            if started.returncode:
                details = "\n".join(started.stderr.strip().splitlines()[-8:])
                raise EnvironmentError(f"Could not start the build environment {instance}.\n{details}")
    _, architecture = _probe_os(instance)
    if instance is None and architecture != "x86_64":
        raise EnvironmentError("Native builds require x86-64 Linux. Use an existing x86-capable Lima instance.")

    return architecture


def locate_environment(
    instance: str | None, architecture: str, sdp_root: str | None, *, saved_root: str | None = None,
) -> BuildEnvironment:
    candidates = (sdp_root,)
    if sdp_root is None and saved_root is not None:
        candidates = (saved_root, None)
    for candidate in candidates:
        try:
            root = _canonical_root(instance, candidate)
        except FileNotFoundError:
            continue
        break
    else:
        if sdp_root is not None:
            raise EnvironmentError(f"No QNX SDK found at {sdp_root}. Choose an installed SDK with --sdp-root.")
        raise MissingSdp("No QNX SDP installation was found.")
    return BuildEnvironment(
        backend="lima" if instance else "native",
        instance=instance,
        root=root,
        script=str(PurePosixPath(root, "qnxsdp-env.sh")),
        guest_architecture=architecture,
    )
