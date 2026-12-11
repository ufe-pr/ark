"""Register the QNX command-line interface."""

import typer

from .commands import environment, project, strategies, up


app = typer.Typer(no_args_is_help=True, pretty_exceptions_enable=False)
app.command()(up.up)
app.command()(project.init)
app.command()(project.build)
app.command()(project.deploy)
app.command("run")(project.run_target)
app.command()(environment.doctor)
app.add_typer(environment.app, name="env")
app.add_typer(strategies.app, name="strategy")


def main() -> None:
    app()
