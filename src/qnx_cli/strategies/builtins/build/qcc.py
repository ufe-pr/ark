from pathlib import Path

from qnx_cli import StrategyContext, StrategyResult
from qnx_cli.compiler import VARIANTS, compile_source
from qnx_cli.contracts import StrategyError
from qnx_cli.environment import EnvironmentError


def run(
    context: StrategyContext, *, source: Path = Path("main.c"), output: Path = Path("build/hello")
) -> StrategyResult:
    """Compile a C file and verify the QNX ELF executable."""
    environment = context.require_environment()
    root = context.project_root.resolve()
    source = (root / source).resolve()
    output = (root / output).resolve()
    if not source.is_relative_to(root) or not output.is_relative_to(root) or not source.is_file():
        return StrategyResult(False, "Use an existing source file and an output inside the project.")
    protected = [root / "qnx.yaml", root / ".qnx", root / ".git"]
    if source == output or any(output.is_relative_to(path) for path in protected):
        return StrategyResult(False, "Choose a distinct build output outside the project configuration.")
    if environment.sdp != context.config.toolchain.sdp:
        return StrategyResult(False, f"This project requires SDP {context.config.toolchain.sdp}. Run qnx up.")
    architecture = context.config.toolchain.architecture
    if architecture not in VARIANTS:
        return StrategyResult(False, "Use target architecture aarch64le or x86_64.")
    try:
        environment.verify_mount(root)
        compile_source(environment, root, source, output, architecture)
    except EnvironmentError as exc:
        raise StrategyError(str(exc)) from None
    return StrategyResult(True, "Built QNX executable", [output])
