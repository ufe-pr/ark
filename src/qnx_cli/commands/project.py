"""Scaffold, build, deploy, and run QNX projects."""

from importlib.resources import files
from pathlib import Path
from typing import Annotated

import typer
from ruamel.yaml import YAML

from ..config import ConfigError, find_project_root, load_project_config, resolve_action
from ..contracts import StrategyContext, StrategyError
from ..environment import read_environment
from ..strategy import load_strategy, parse_cli_args, resolve_strategy
from ..targets import select_target
from .common import TrustOption, confirm_project_trust, report_errors


ArgOption = Annotated[list[str] | None, typer.Option("--arg", help="Set a strategy argument as name=YAML.")]
StrategyOption = Annotated[str | None, typer.Option(help="Override the configured strategy.")]
TargetOption = Annotated[str | None, typer.Option(help="Select a target from qnx.yaml.")]


def init(directory: Annotated[Path, typer.Argument(help="Directory for the new project.")]) -> None:
    """Create a hello-world QNX project."""
    with report_errors():
        destination = directory.absolute()
        if destination.exists() or destination.is_symlink():
            raise ConfigError(f"{directory} already exists. Choose a new project directory.")
        template = files("qnx_cli").joinpath("templates", "hello-world")
        yaml = YAML(typ="safe")
        config = yaml.load(template.joinpath("qnx.yaml").read_text(encoding="utf-8"))
        config["project"]["name"] = destination.name
        yaml.default_flow_style = False
        destination.mkdir()
        with (destination / "qnx.yaml").open("x", encoding="utf-8") as stream:
            yaml.dump(config, stream)
        for template_name, output_name in (("main.c", "main.c"), ("gitignore", ".gitignore")):
            with (destination / output_name).open("xb") as output:
                output.write(template.joinpath(template_name).read_bytes())
        typer.echo(f"Created {directory}.")


def build(
    arg: ArgOption = None,
    strategy: StrategyOption = None,
    trust_project: TrustOption = False,
) -> None:
    """Run one build strategy for the current QNX project."""
    _invoke_action("build", arg, strategy, trust_project)


def deploy(
    arg: ArgOption = None,
    strategy: StrategyOption = None,
    target: TargetOption = None,
    trust_project: TrustOption = False,
) -> None:
    """Deploy an existing artifact to a QNX target."""
    _invoke_action("deploy", arg, strategy, trust_project, target)


def run_target(
    arg: ArgOption = None,
    strategy: StrategyOption = None,
    target: TargetOption = None,
    trust_project: TrustOption = False,
) -> None:
    """Run a previously deployed executable on a QNX target."""
    _invoke_action("run", arg, strategy, trust_project, target)


def _invoke_action(
    name: str,
    args: list[str] | None,
    strategy: str | None,
    trust_project: bool,
    target_name: str | None = None,
) -> None:
    with report_errors():
        project = find_project_root()
        config = load_project_config(project)
        action = resolve_action(config, name, strategy=strategy, overrides=parse_cli_args(args or []))
        target = select_target(config, target_name) if name in ("deploy", "run") else None
        ref = resolve_strategy(project, name, action.strategy)
        runs_build_scripts = name == "build" and ref.name in ("cmake", "make") and not ref.is_project
        approved = confirm_project_trust(ref, trust_project, runs_build_scripts=runs_build_scripts)
        if runs_build_scripts and not approved:
            raise StrategyError(f"{ref.label} runs project build scripts. Approve this invocation with --trust-project.")
        selected = load_strategy(ref, trust_project=approved)
        environment = read_environment() if name == "build" else None
        context = StrategyContext(project, config, environment, name, action.strategy, target)
        result = selected.invoke(context, action.args)
        if not result.success:
            typer.echo(f"Error: {result.message or f'{ref.label} failed.'}", err=True)
            code = result.data.get("exit_code")
            raise typer.Exit(code if type(code) is int and 1 <= code <= 255 else 1)
        if result.message:
            typer.echo(result.message)
        for artifact in result.artifacts:
            typer.echo(str(project / artifact))
