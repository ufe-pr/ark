"""Register the ark command-line interface."""

import signal

import typer

from .commands import actions, environment, inspection, project, strategies, up
from .commands.common import ForwardingCommand


app = typer.Typer(help="Build and run QNX projects.", no_args_is_help=True, pretty_exceptions_enable=False)
app.command()(up.up)
app.command()(project.init)
app.command(cls=ForwardingCommand)(actions.do)
for name in ("build", "deploy", "run", "dev"):
    app.command(name, cls=ForwardingCommand, help=f"Run the declared {name} action.")(actions.shortcut(name))
app.command()(environment.doctor)
app.command()(environment.down)
app.add_typer(environment.app, name="env")
app.add_typer(strategies.app, name="strategy")
app.add_typer(inspection.target_app, name="target")
app.add_typer(inspection.action_app, name="action")
app.add_typer(inspection.config_app, name="config")


def _interrupt(_signal: int, _frame) -> None:
    raise KeyboardInterrupt


def main() -> None:
    signal.signal(signal.SIGTERM, _interrupt)
    app()
