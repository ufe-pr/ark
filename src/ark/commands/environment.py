"""Inspect and enter the saved QNX build environment."""

import typer

from ..config import ConfigError, find_project_root, load_project_config
from ..environment import (
    EnvironmentError, environment_path, host_description, lock_environment, read_environment, run, selected_instance,
)
from ..provisioning.setup import lima_status, probe_compiler
from ..provisioning.software_center import missing_packages
from .common import report_errors
from .inspection import JsonOption, _emit


app = typer.Typer(no_args_is_help=True, help="Work with the QNX build environment.")


def _project_instance() -> str | None:
    try:
        root = find_project_root()
    except ConfigError:
        return selected_instance()
    return selected_instance(load_project_config(root).config.build_environment.lima_instance)


@app.command()
def show(as_json: JsonOption = False) -> None:
    """Display the saved build environment without starting it."""
    with report_errors():
        instance = _project_instance()
        environment = read_environment(instance)
        _emit({
            "host": host_description(), "record": str(environment_path(instance)),
            "environment": environment.model_dump() if environment else None,
        }, as_json)


def down() -> None:
    """Stop the saved Lima build environment and preserve its data."""
    with report_errors():
        instance = _project_instance()
        if instance is None:
            typer.echo("No managed Lima build environment to stop.")
            return
        with lock_environment(instance):
            status = lima_status(instance)
            if status is None:
                typer.echo("No managed Lima build environment to stop.")
                return
            if status != "Stopped":
                result = run(None, ["limactl", "stop", "--tty=false", instance])
                if result.returncode:
                    raise typer.Exit(result.returncode if result.returncode > 0 else 128 - result.returncode)
        typer.echo(f"Stopped {instance}. Its environment record and disk are preserved.")


@app.command()
def shell() -> None:
    """Open a Bash shell with the saved QNX SDK loaded."""
    with report_errors():
        environment = read_environment(_project_instance())
        if environment is None:
            raise EnvironmentError("No verified build environment. Run ark up.")
        code = environment.open_shell().returncode
        if code:
            raise typer.Exit(code if code > 0 else 128 - code)


def doctor() -> None:
    """Check the project's build environment and required packages without changing them."""
    typer.echo(f"Host {host_description()}")
    with report_errors():
        config = load_project_config(find_project_root()).config
        requirements = config.build_environment
        instance = selected_instance(requirements.lima_instance)
        environment = read_environment(instance)
        if environment is None:
            detail = f" for Lima instance {instance}" if instance else ""
            raise EnvironmentError(f"No verified build environment{detail}. Run ark up.")
        typer.echo(f"Backend {environment.backend}" + (f" ({environment.instance})" if environment.instance else ""))
        typer.echo(f"SDP {environment.sdp} at {environment.root}")
        if instance is not None and (status := lima_status(instance)) != "Running":
            raise EnvironmentError(f"Build VM {instance} is {status or 'absent'}. Run ark up.")
        _, _, missing = missing_packages(environment, requirements.packages)
        if missing:
            raise EnvironmentError("Required QNX packages are missing: " + ", ".join(missing) + ". Run ark up.")
        compiler = probe_compiler(environment, config.toolchain.architecture)
        typer.echo(f"Verified qcc GCC {compiler}")
        if requirements.packages:
            typer.echo(f"Verified {len(requirements.packages)} required QNX package(s).")
