"""Error reporting and project trust prompts shared by CLI commands."""

import sys
from contextlib import contextmanager
from typing import Annotated

import typer

from ..config import ConfigError
from ..contracts import StrategyError
from ..environment import EnvironmentError
from ..strategy import StrategyRef


TrustOption = Annotated[
    bool, typer.Option("--trust-project", help="Allow project strategies and build scripts to run with your user permissions.")
]


@contextmanager
def report_errors():
    try:
        yield
    except (KeyboardInterrupt, typer.Abort):
        typer.echo("Canceled.", err=True)
        raise typer.Exit(130) from None
    except (ConfigError, EnvironmentError, StrategyError, OSError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from None


def confirm_project_trust(ref: StrategyRef, explicit: bool, *, runs_build_scripts: bool = False) -> bool:
    if (ref.is_project or runs_build_scripts) and not explicit and sys.stdin.isatty():
        subject = f"the project's {ref.name} build scripts" if runs_build_scripts else str(ref.path)
        return typer.confirm(f"Run {subject} with your user permissions?", default=False)
    return explicit
