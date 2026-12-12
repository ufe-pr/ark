"""Dispatch declared v2 actions."""

from pathlib import Path

import typer

from ..action_plan import Planner
from ..config import find_project_root, load_project_config
from ..contracts import StrategyError
from ..execution import execute_plan
from ..selection import resolve_scope, stale_selection
from ..strategy import parse_cli_args
from .common import TrustOption, report_errors
from .inspection import ArgOption, ScopeOption, TargetOption, _warn_replacements


def do(
    ctx: typer.Context, action: str, arg: ArgOption = None, target: TargetOption = None,
    scope: ScopeOption = None, trust_project: TrustOption = False,
) -> None:
    """Run an exact action declared in the current v2 project."""
    with report_errors():
        invoke_v2(find_project_root(), action, arg, target, scope, trust_project, ctx.meta.get("forwarded"))


def shortcut(action: str):
    def invoke(
        ctx: typer.Context, arg: ArgOption = None, target: TargetOption = None,
        scope: ScopeOption = None, trust_project: TrustOption = False,
    ) -> None:
        do(ctx, action, arg, target, scope, trust_project)

    return invoke


def invoke_v2(
    project: Path, name: str, args: list[str] | None, target: str | None,
    scope: str | None, trust_project: bool, forwarded: list[str] | None,
) -> None:
    snapshot = load_project_config(project)
    warning = stale_selection(snapshot)
    if warning:
        typer.echo(f"Warning: {warning}", err=True)
    selected = resolve_scope(snapshot, target, scope)
    plan = Planner(snapshot, selected).plan(name, parse_cli_args(args or []), forwarded)
    if selected is None:
        typer.echo(f"Running '{name}' in project scope.", err=True)
    else:
        typer.echo(f"Running '{name}' on target '{selected}'.", err=True)
    _warn_replacements(snapshot, {tuple(item["definition"]) for item in plan["replacements"]})
    try:
        execute_plan(snapshot, plan, trust_project=trust_project, report=typer.echo)
    except StrategyError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(exc.exit_code) from None
