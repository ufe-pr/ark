"""Inspect v2 targets, actions and effective project configuration."""

import json
import sys
from typing import Annotated, Any

import typer

from ..action_plan import describe_actions, resource_status
from ..config import ConfigError, ProjectSnapshot, find_project_root, load_project_config
from ..inspection_data import redact, yaml_text
from ..selection import known_target, resolve_scope, save_selection, stale_selection
from .common import report_errors


target_app = typer.Typer(no_args_is_help=True, help="Inspect and select configured targets.")
action_app = typer.Typer(no_args_is_help=True, help="List declared actions.")
config_app = typer.Typer(no_args_is_help=True, help="Inspect effective project configuration.")

JsonOption = Annotated[bool, typer.Option("--json", help="Print structured JSON.")]
TargetOption = Annotated[str | None, typer.Option("--target", help="Select a configured target.")]
ScopeOption = Annotated[str | None, typer.Option("--scope", help="Use 'project' for project actions.")]
ArgOption = Annotated[list[str] | None, typer.Option("--arg", help="Supply a leaf argument as name=YAML.")]


def _snapshot() -> ProjectSnapshot:
    snapshot = load_project_config(find_project_root())
    warning = stale_selection(snapshot)
    if warning:
        typer.echo(f"Warning: {warning}", err=True)
    return snapshot


def _emit(data: dict[str, Any], as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps(redact(data), indent=2, ensure_ascii=False, allow_nan=False))
    else:
        typer.echo(yaml_text(data), nl=False)


def _warn_replacements(snapshot: ProjectSnapshot, definitions: set[tuple] | None = None) -> None:
    for replacement in snapshot.replacements:
        if definitions is None or replacement.key in definitions:
            typer.echo(replacement.describe(), err=True)


@target_app.command("list")
def list_targets(as_json: JsonOption = False) -> None:
    """List target facts and the saved selection."""
    with report_errors():
        snapshot = _snapshot()
        saved = snapshot.config.selected_target
        targets = [
            {"name": name, "selected": name == saved, **target.model_dump(
                include={"arch", "board", "platform", "bsp"}, exclude_none=True,
            )}
            for name, target in snapshot.config.targets.items()
        ]
        _emit({"selected_target": saved, "targets": targets}, as_json)


@target_app.command("show")
def show_target(name: str, as_json: JsonOption = False) -> None:
    """Show a target's declared actions, connections and local resources."""
    with report_errors():
        snapshot = _snapshot()
        known_target(snapshot, name)
        target = snapshot.config.targets[name]
        actions = describe_actions(snapshot, name)
        resources = [*target.resources, *(resource for action in actions for resource in action["resources"])]
        resources.extend(connection.resource for connection in target.connections.values() if connection.resource)
        connections = {}
        for label, connection in target.connections.items():
            config = connection.model_dump(exclude_none=True)
            if connection.kind == "ssh" and connection.session is None:
                config.setdefault("port", 22)
                config["unresolved"] = [key for key in ("host", "user") if key not in config]
            connections[label] = config
        _emit({
            "name": name, "selected": name == snapshot.config.selected_target,
            **target.model_dump(include={"arch", "board", "platform", "bsp"}, exclude_none=True),
            "connections": connections, "actions": actions, "resources": resource_status(snapshot, resources),
        }, as_json)


@target_app.command("select")
def choose_target(name: Annotated[str | None, typer.Argument()] = None) -> None:
    """Save the selected target in the local configuration."""
    with report_errors():
        snapshot = _snapshot()
        if name is None:
            choices = list(snapshot.config.targets)
            if not choices:
                raise ConfigError("No targets are configured.")
            if not sys.stdin.isatty():
                raise ConfigError(f"Use qnx target select NAME. Configured targets: {', '.join(choices)}.")
            import questionary

            name = questionary.select(
                "Select a QNX target", choices=choices,
                default=snapshot.config.selected_target if snapshot.config.selected_target in choices else None,
            ).unsafe_ask()
            if name is None:
                raise typer.Abort()
        known_target(snapshot, name)
        save_selection(snapshot.root, name)
        typer.echo(f"Selected target {name}.")


@action_app.command("list")
def list_actions(target: TargetOption = None, scope: ScopeOption = None, as_json: JsonOption = False) -> None:
    """List the exact action names and their configured effects."""
    with report_errors():
        snapshot = _snapshot()
        selected = resolve_scope(snapshot, target, scope)
        _emit({"target": selected, "actions": describe_actions(snapshot, selected)}, as_json)


@config_app.command("show")
def show_config(origin: Annotated[bool, typer.Option("--origin")] = False, as_json: JsonOption = False) -> None:
    """Show effective v2 configuration and optional source locations."""
    with report_errors():
        snapshot = _snapshot()
        _warn_replacements(snapshot)
        data: dict[str, Any] = {"config": snapshot.effective} if origin else snapshot.effective
        if origin:
            keys = dict.fromkeys([*snapshot.origins, *snapshot.history])
            data["origins"] = [
                {
                    "path": list(key),
                    "source": str(snapshot.origins[key]) if key in snapshot.origins else None,
                    "superseded": [str(location) for location in snapshot.history.get(key, [])],
                }
                for key in keys if key
            ]
        _emit(data, as_json)
