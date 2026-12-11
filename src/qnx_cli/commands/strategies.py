"""List and inspect QNX strategies."""

from pathlib import Path

import typer

from ..config import ConfigError, find_project_root
from ..strategy import list_strategies, load_strategy, resolve_strategy
from .common import TrustOption, confirm_project_trust, report_errors


app = typer.Typer(no_args_is_help=True)


def _optional_project() -> Path | None:
    try:
        return find_project_root()
    except ConfigError:
        return None


@app.command("list")
def show_strategies() -> None:
    """List strategies without importing their Python modules."""
    with report_errors():
        for item in list_strategies(_optional_project()):
            typer.echo(f"{item.label} ({'project' if item.is_project else 'built-in'})  {item.path}")


@app.command("inspect")
def inspect_strategy(action: str, name: str, trust_project: TrustOption = False) -> None:
    """Show a strategy's description and typed arguments."""
    with report_errors():
        ref = resolve_strategy(_optional_project(), action, name)
        strategy = load_strategy(ref, trust_project=confirm_project_trust(ref, trust_project))
        typer.echo(ref.label)
        if strategy.description:
            typer.echo(strategy.description)
        for parameter in strategy.parameters:
            requirement = "required" if parameter.required else f"default {parameter.default!r}"
            annotation = getattr(parameter.annotation, "__name__", str(parameter.annotation))
            typer.echo(f"  {parameter.name}  {annotation}  {requirement}")
