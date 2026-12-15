from pathlib import Path

from ark import StrategyContext, StrategyError, StrategyResult
from ark.compiler import VARIANTS, compile_source
from ark.config import PROJECT_FILE
from ark.environment import EnvironmentError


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
    protected = [root / PROJECT_FILE, root / ".qnx", root / ".git"]
    if source == output or any(output.is_relative_to(path) for path in protected):
        return StrategyResult(False, "Choose a distinct build output outside the project configuration.")
    if environment.sdp != context.config.build_environment.sdp:
        return StrategyResult(False, f"This project requires SDP {context.config.build_environment.sdp}. Run ark up.")
    architecture = context.architecture
    if architecture not in VARIANTS:
        return StrategyResult(False, "Use target architecture aarch64le or x86_64.")
    try:
        compile_source(environment, root, source, output, architecture)
    except EnvironmentError as exc:
        raise StrategyError(str(exc), exit_code=exc.exit_code) from None
    return StrategyResult(True, "Built QNX executable", [output])
