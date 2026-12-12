from pathlib import Path

from qnx_cli import StrategyContext, StrategyResult
from qnx_cli.contracts import StrategyError
from qnx_cli.project_build import project_output


def run(context: StrategyContext, *, paths: list[Path]) -> StrategyResult:
    """Remove explicitly selected, planned build outputs inside the project."""
    removable = []
    for path in paths:
        if path != project_output(context.project_root, path):
            raise StrategyError(f"Clean output must be an ordinary project path: {path}.")
        if path.exists() and not path.is_file():
            raise StrategyError(f"Clean output must be a regular file: {path}.")
        removable.append(path)
    for path in dict.fromkeys(removable):
        path.unlink(missing_ok=True)
    return StrategyResult(True, f"Cleaned {len(set(removable))} configured build output path(s).")
