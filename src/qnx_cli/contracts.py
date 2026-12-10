from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .config import ProjectConfig, TargetConfig
    from .environment import BuildEnvironment


class StrategyError(Exception):
    """A strategy failure with a diagnostic safe to display in the CLI."""


@dataclass
class StrategyContext:
    project_root: Path
    config: ProjectConfig
    environment: BuildEnvironment | None
    action: str
    strategy: str
    target: TargetConfig | None = None

    def require_environment(self) -> BuildEnvironment:
        if self.environment is None:
            raise StrategyError(
                f"{self.action}/{self.strategy} requires a QNX build environment. Run qnx up."
            )
        return self.environment


@dataclass
class StrategyResult:
    success: bool
    message: str = ""
    artifacts: list[Path] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)
