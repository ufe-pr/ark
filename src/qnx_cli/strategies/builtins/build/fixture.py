from pathlib import Path

from qnx_cli import StrategyContext, StrategyError, StrategyResult


def run(
    context: StrategyContext,
    *,
    output: Path = Path("build/fixture.txt"),
    text: str = "QNX CLI fixture\n",
) -> StrategyResult:
    """Write a text fixture without loading a QNX build environment."""
    root = context.project_root.resolve()
    artifact = (root / output).resolve()
    if not artifact.is_relative_to(root):
        raise StrategyError(f"{context.action}/{context.strategy} argument 'output' must stay inside the project.")
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_text(text, encoding="utf-8")
    return StrategyResult(True, "Wrote the text fixture.", [artifact])
