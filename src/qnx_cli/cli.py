"""Command-line interface for building QNX projects."""

import sys
from contextlib import contextmanager
from importlib.resources import files
from pathlib import Path
from typing import Annotated

import typer
from ruamel.yaml import YAML

from .config import ConfigError, find_project_root, load_project_config, resolve_action
from .contracts import StrategyContext, StrategyError
from .environment import EnvironmentError, host_description, read_environment, run
from .provisioning.setup import ensure_environment, probe_compiler
from .strategy import StrategyRef, list_strategies, load_strategy, parse_cli_args, resolve_strategy

app = typer.Typer(no_args_is_help=True, pretty_exceptions_enable=False)
strategies = typer.Typer(no_args_is_help=True)
app.add_typer(strategies, name="strategy")

TrustOption = Annotated[
    bool, typer.Option("--trust-project", help="Allow the selected project code to run with your user permissions.")
]


@contextmanager
def report_errors():
    try:
        yield
    except KeyboardInterrupt:
        raise typer.Exit(130) from None
    except (ConfigError, EnvironmentError, StrategyError, OSError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from None


@app.command()
def up(
    instance: Annotated[str | None, typer.Option(help="Name of the existing Lima Linux instance.")] = None,
    sdp_root: Annotated[str | None, typer.Option(help="Absolute SDP root in the build environment.")] = None,
) -> None:
    """Discover an existing SDP 8.0 installation and verify it with a real build."""
    with report_errors():
        environment, compiler = ensure_environment(
            cwd=Path.cwd().resolve(), instance=instance, sdp_root=sdp_root
        )
        backend = environment.instance or environment.backend
        typer.echo(f"Verified SDP {environment.sdp} at {environment.root} ({backend}, qcc GCC {compiler}).")


@app.command()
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


@app.command()
def build(
    arg: Annotated[list[str] | None, typer.Option("--arg", help="Set a strategy argument as name=YAML.")] = None,
    strategy: Annotated[str | None, typer.Option(help="Override the configured build strategy.")] = None,
    trust_project: TrustOption = False,
) -> None:
    """Run one build strategy for the current QNX project."""
    with report_errors():
        project = find_project_root()
        config = load_project_config(project)
        action = resolve_action(config, "build", strategy=strategy, overrides=parse_cli_args(arg or []))
        ref = resolve_strategy(project, "build", action.strategy)
        selected = load_strategy(ref, trust_project=_trust(ref, trust_project))
        # A fixture or project strategy can run with no environment record.
        context = StrategyContext(project, config, read_environment(), "build", action.strategy)
        result = selected.invoke(context, action.args)
        if not result.success:
            raise StrategyError(result.message or f"{ref.label} failed.")
        if result.message:
            typer.echo(result.message)
        for artifact in result.artifacts:
            typer.echo(str(project / artifact))


@app.command()
def doctor() -> None:
    """Report the host, build environment, mount and compiler status."""
    typer.echo(f"Host {host_description()}")
    with report_errors():
        environment = read_environment()
        if environment is None:
            raise EnvironmentError("No verified build environment. Run qnx up.")
        typer.echo(f"Backend {environment.backend}" + (f" ({environment.instance})" if environment.instance else ""))
        typer.echo(f"SDP {environment.sdp} at {environment.root}")
        result = run(environment.instance, ["uname", "-sm"], capture=True)
        if result.returncode or not result.stdout.strip():
            raise EnvironmentError("Build environment is unreachable. Run qnx up.")
        typer.echo(f"Build host {result.stdout.strip()}")
        cwd = Path.cwd().resolve()
        environment.verify_mount(cwd)
        if environment.instance:
            typer.echo(f"Read/write mount verified at {cwd}")
        compiler = probe_compiler(environment)
        typer.echo(f"Verified qcc GCC {compiler}")


def _optional_project() -> Path | None:
    try:
        return find_project_root()
    except ConfigError:
        return None


def _trust(ref: StrategyRef, explicit: bool) -> bool:
    if ref.is_project and not explicit and sys.stdin.isatty():
        return typer.confirm(f"Run {ref.path} with your user permissions?", default=False)
    return explicit


@strategies.command("list")
def show_strategies() -> None:
    """List strategies without importing their Python modules."""
    with report_errors():
        for item in list_strategies(_optional_project()):
            typer.echo(f"{item.label} ({'project' if item.is_project else 'built-in'})  {item.path}")


@strategies.command("inspect")
def inspect_strategy(action: str, name: str, trust_project: TrustOption = False) -> None:
    """Show a strategy's description and typed arguments."""
    with report_errors():
        ref = resolve_strategy(_optional_project(), action, name)
        strategy = load_strategy(ref, trust_project=_trust(ref, trust_project))
        typer.echo(ref.label)
        if strategy.description:
            typer.echo(strategy.description)
        for parameter in strategy.parameters:
            requirement = "required" if parameter.required else f"default {parameter.default!r}"
            annotation = getattr(parameter.annotation, "__name__", str(parameter.annotation))
            typer.echo(f"  {parameter.name}  {annotation}  {requirement}")


def main() -> None:
    app()
