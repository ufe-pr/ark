from pathlib import Path

from qnx_cli import StrategyContext, StrategyResult
from qnx_cli.compiler import VARIANTS
from qnx_cli.project_build import project_output, project_toolchain, run_build_tool, verify_build_output


def run(
    context: StrategyContext,
    *,
    makefile: Path = Path("Makefile"),
    output: Path | None = None,
    target: str | None = None,
) -> StrategyResult:
    """Build an existing Makefile project with the QNX SDK's GNU Make."""
    root = context.project_root.resolve()
    makefile = (root / makefile).resolve()
    if not makefile.is_relative_to(root) or not makefile.is_file():
        return StrategyResult(False, "Choose an existing Makefile inside the project.")
    if target is not None and (not target or target.startswith("-") or "=" in target):
        return StrategyResult(False, "Choose a Make target name.")
    architecture = context.config.toolchain.architecture
    artifact = project_output(root, output if output is not None else Path("build", "make", architecture, "hello"))
    if artifact == makefile:
        return StrategyResult(False, "Choose an output separate from the Makefile.")
    environment = project_toolchain(context)
    artifact.parent.mkdir(parents=True, exist_ok=True)
    command = [
        "make", "-f", str(makefile), "CC=qcc", "CXX=q++", f"TARGET_ARCH=-V{VARIANTS[architecture]}",
        f"PLATFORM={architecture}", f"QNX_OUTPUT={artifact.relative_to(root)}",
    ]
    if target is not None:
        command.append(target)
    run_build_tool(environment, root, command, "Make build")
    return verify_build_output(root, artifact, architecture)
