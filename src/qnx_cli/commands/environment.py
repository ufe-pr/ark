"""Inspect and enter the saved QNX build environment."""

from pathlib import Path

import typer

from ..environment import EnvironmentError, host_description, read_environment, run
from ..provisioning.setup import probe_compiler
from .common import report_errors


app = typer.Typer(no_args_is_help=True, help="Work with the QNX build environment.")


@app.command()
def shell() -> None:
    """Open a Bash shell with the saved QNX SDK loaded."""
    with report_errors():
        environment = read_environment()
        if environment is None:
            raise EnvironmentError("No verified build environment. Run qnx up.")
        code = environment.open_shell().returncode
        if code:
            raise typer.Exit(code if code > 0 else 128 - code)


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
