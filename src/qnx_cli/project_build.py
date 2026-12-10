"""Common checks for strategies that run external build tools."""

from collections.abc import Sequence
from pathlib import Path

from .compiler import VARIANTS, verify_executable
from .contracts import StrategyContext, StrategyError, StrategyResult
from .environment import BuildEnvironment, EnvironmentError


def project_toolchain(context: StrategyContext) -> BuildEnvironment:
    environment = context.require_environment()
    if environment.sdp != context.config.toolchain.sdp:
        raise StrategyError(f"This project needs SDP {context.config.toolchain.sdp}. Run qnx up.")
    if context.config.toolchain.architecture not in VARIANTS:
        raise StrategyError("Use target architecture aarch64le or x86_64.")
    try:
        environment.verify_mount(context.project_root)
    except (EnvironmentError, OSError) as exc:
        raise StrategyError(str(exc)) from None
    return environment


def project_output(root: Path, path: Path) -> Path:
    output = (root / path).resolve()
    protected = (root / ".git", root / ".qnx", root / "qnx.yaml")
    if output == root or not output.is_relative_to(root) or any(output.is_relative_to(path) for path in protected):
        raise StrategyError("Choose an output path inside the project and outside its configuration.")
    return output


def run_build_tool(
    environment: BuildEnvironment, root: Path, command: Sequence[str], stage: str
) -> None:
    try:
        result = environment.run_qnx(command, cwd=root)
    except EnvironmentError as exc:
        raise StrategyError(str(exc)) from None
    if result.returncode == 127:
        raise StrategyError(f"{stage} could not start. Check that the build tool is installed in the build environment.")
    if result.returncode:
        raise StrategyError(f"{stage} failed with exit status {result.returncode}.")


def verify_build_output(root: Path, output: Path, architecture: str) -> StrategyResult:
    if not output.resolve().is_relative_to(root) or not output.is_file():
        raise StrategyError("The build did not produce the configured executable inside the project.")
    try:
        verify_executable(output, architecture)
    except (EnvironmentError, OSError) as exc:
        raise StrategyError(str(exc)) from None
    return StrategyResult(True, "Built QNX executable", [output])
