"""List and inspect QNX strategy implementations."""

import typer

from ..action_plan import BUILTINS
from ..config import ConfigError, find_project_root, load_project_config
from ..strategy import list_project_strategies, load_strategy, resolve_builtin_strategy, resolve_project_strategy
from .common import TrustOption, report_errors


app = typer.Typer(no_args_is_help=True)


@app.command("list")
def show_strategies() -> None:
    """List strategies without importing their Python modules."""
    with report_errors():
        try:
            project = find_project_root()
        except ConfigError:
            project = None
        for strategy, builtin in BUILTINS.items():
            typer.echo(f"{strategy}  {builtin.effect}")
        if project is not None:
            for ref in list_project_strategies(project):
                typer.echo(f"{ref.label}  {ref.path}")


@app.command("inspect")
def inspect_strategy(strategy_id: str, trust_project: TrustOption = False) -> None:
    """Show a strategy's description and typed arguments."""
    with report_errors():
        builtin = BUILTINS.get(strategy_id)
        if builtin is not None:
            ref = resolve_builtin_strategy(builtin.family, builtin.name)
        elif strategy_id.startswith("project:"):
            project = find_project_root()
            config = load_project_config(project).config
            trust_project = trust_project or config.trust_project
            ref = resolve_project_strategy(project, strategy_id.split(":", 1)[1])
        else:
            raise ConfigError(f"Unknown strategy '{strategy_id}'. Use qnx strategy list.")
        strategy = load_strategy(ref, trust_project=trust_project)
        typer.echo(strategy_id)
        if strategy.description:
            typer.echo(strategy.description)
        for parameter in strategy.parameters:
            requirement = "required" if parameter.required else f"default {parameter.default!r}"
            annotation = getattr(parameter.annotation, "__name__", str(parameter.annotation))
            typer.echo(f"  {parameter.name}  {annotation}  {requirement}")
