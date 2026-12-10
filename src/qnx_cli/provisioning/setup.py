"""Discover and verify a reusable QNX SDP installation."""

import platform
import re
import subprocess
import tempfile
from importlib.resources import files
from pathlib import Path, PurePosixPath

from ..compiler import VARIANTS, compile_source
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
    if result.returncode or len(names) != 1:
        raise EnvironmentError("Select an existing Linux VM with qnx up --instance NAME. See README for setup.")
    return names[0]


def _canonical_root(instance: str | None, root: str | None) -> str:
    if root is None:
        result = run(instance, ["bash", "-c", _FIND_SDP], capture=True)
        candidates = list(dict.fromkeys(result.stdout.splitlines()))
        if result.returncode or len(candidates) != 1:
            reason = "No SDP found" if not candidates else "Multiple SDP installations found"
            raise EnvironmentError(f"{reason}. Install SDP 8.0 via QSC or pass qnx up --sdp-root /absolute/path.")
        return candidates[0]

    if not PurePosixPath(root).is_absolute():
        raise EnvironmentError("Provide an absolute --sdp-root path in the build environment.")
    result = run(instance, ["realpath", "-e", "--", root], capture=True)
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


def ensure_environment(
    *, cwd: Path, instance: str | None = None, sdp_root: str | None = None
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
            started = subprocess.run(["limactl", "start", "--tty=false", instance], check=False)
            if started.returncode:
                raise EnvironmentError(f"Could not start Lima instance {instance}. Check limactl list and retry.")
    _, architecture = _probe_os(instance)
    if instance is None and architecture != "x86_64":
        raise EnvironmentError("Native builds require x86-64 Linux. Use an existing x86-capable Lima instance.")

    if sdp_root is None and existing is not None and existing.instance == instance:
        sdp_root = existing.root
    root = _canonical_root(instance, sdp_root)
    environment = BuildEnvironment(
        backend="lima" if instance else "native",
        instance=instance,
        root=root,
        script=str(PurePosixPath(root, "qnxsdp-env.sh")),
        guest_architecture=architecture,
    )
    environment.verify_mount(cwd)
    version = probe_compiler(environment)
    with tempfile.TemporaryDirectory(prefix=".qnx-smoke-", dir=cwd) as directory:
        source = Path(directory, "main.c")
        source.write_text(
            files("qnx_cli").joinpath("templates", "hello-world", "main.c").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        compile_source(environment, cwd, source, Path(directory, "hello"), "aarch64le")
    save_environment(environment)
    return environment, version
