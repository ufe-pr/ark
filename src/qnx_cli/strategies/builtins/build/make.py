from pathlib import Path
from tempfile import TemporaryDirectory

from qnx_cli import StrategyContext, StrategyResult
from qnx_cli.compiler import VARIANTS
from qnx_cli.project_build import project_output, project_toolchain, run_build_tool, verify_build_output


def run(
    context: StrategyContext,
    *,
    makefile: Path = Path("Makefile"),
    output: Path | None = None,
    make_rule: str | None = None,
) -> StrategyResult:
    """Build an existing Makefile project with the QNX SDK's GNU Make."""
    root = context.project_root.resolve()
    makefile = (root / makefile).resolve()
    if not makefile.is_relative_to(root) or not makefile.is_file():
        return StrategyResult(False, "Choose an existing Makefile inside the project.")
    if make_rule is not None and (not make_rule or make_rule.startswith("-") or "=" in make_rule):
        return StrategyResult(False, "Choose a Make target name.")
    architecture = context.architecture
    artifact = project_output(root, output if output is not None else Path("build", "make", architecture, "hello"))
    if artifact == makefile:
        return StrategyResult(False, "Choose an output separate from the Makefile.")
    environment = project_toolchain(context)
    artifact.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".qnx-make-", dir=artifact.parent) as temporary:
        candidate = Path(temporary, artifact.name)
        command = [
            "make", "-f", str(makefile), "CC=qcc", "CXX=q++", f"TARGET_ARCH=-V{VARIANTS[architecture]}",
            f"PLATFORM={architecture}", f"QNX_OUTPUT={candidate.relative_to(root)}",
        ]
        if make_rule is not None:
            command.append(make_rule)
        run_build_tool(environment, root, command, "Make build")
        verify_build_output(root, candidate, architecture)
        candidate.replace(artifact)
    return StrategyResult(True, "Built QNX executable", [artifact])
