from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .config import Connection, ProjectConfig, Target
    from .environment import BuildEnvironment


class StrategyError(Exception):
    """A strategy failure with a diagnostic safe to display in the CLI."""

    def __init__(self, message: str, *, exit_code: int = 1) -> None:
        super().__init__(message)
        self.exit_code = exit_code


@dataclass
class StrategyContext:
    project_root: Path
    config: ProjectConfig
    environment: BuildEnvironment | None
    action: str
    strategy: str
    target: Target | None = None
    target_name: str | None = None
    connection: Connection | None = None
    resolved_architecture: str | None = None

    @property
    def architecture(self) -> str:
        return self.resolved_architecture or self.config.toolchain.architecture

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
