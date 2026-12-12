"""Options and error reporting shared by CLI commands."""

from contextlib import contextmanager
from typing import Annotated

import typer
from typer.core import TyperCommand

from ..config import ConfigError
from ..contracts import StrategyError
from ..environment import EnvironmentError


TrustOption = Annotated[
    bool, typer.Option("--trust-project", help="Allow project code for this invocation even if disabled in configuration.")
]


class ForwardingCommand(TyperCommand):
    """Keep the literal tail after -- distinct from command options."""

    def parse_args(self, ctx, args):
        if "--" in args:
            separator = args.index("--")
            ctx.meta["forwarded"] = args[separator + 1:]
            args = args[:separator]
        return super().parse_args(ctx, args)


@contextmanager
def report_errors():
    try:
        yield
    except (KeyboardInterrupt, typer.Abort):
        typer.echo("Canceled.", err=True)
        raise typer.Exit(130) from None
    except (ConfigError, EnvironmentError, StrategyError, OSError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from None
