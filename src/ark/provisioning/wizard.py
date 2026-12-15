"""Terminal progress and choices for ark up."""

import logging
import os
import sys
from contextlib import contextmanager

import questionary
import typer
from rich.console import Console

from ..config import ConfigError

_MENU_STYLE = questionary.Style([
    ("qmark", "ansicyan bold"),
    ("question", "bold"),
    ("pointer", "ansicyan bold"),
    ("highlighted", "ansicyan bold"),
    ("answer", "ansigreen bold"),
    ("instruction", "dim"),
])


class Wizard:
    def __init__(self, level: int) -> None:
        self.log = logging.Logger("ark.up", level)
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
        self.log.addHandler(handler)
        self.interactive = (
            sys.stdin.isatty() and sys.stdout.isatty() and sys.stderr.isatty()
            and os.environ.get("TERM") not in {None, "", "dumb"}
        )

    @contextmanager
    def progress(self, message: str, *, done: str | None = None):
        if self.interactive and self.log.level == logging.INFO:
            with Console(stderr=True).status(message):
                yield
        else:
            self.log.info(message)
            yield
        if done is not None:
            self.complete(done)

    def complete(self, message: str) -> None:
        if self.log.isEnabledFor(logging.INFO):
            typer.secho(f"✓ {message}", fg=typer.colors.GREEN, err=True, color=self.interactive)

    def choose(self, prompt: str, options: list[str]) -> int:
        if self.interactive:
            choices = [questionary.Choice(name, value=index) for index, name in enumerate(options)]
            return questionary.select(
                prompt,
                choices=choices,
                style=_MENU_STYLE,
                qmark="◆",
                pointer="❯",
                instruction="  ↑↓ Move · Enter Select",
            ).unsafe_ask()

        typer.echo(prompt)
        for number, name in enumerate(options, 1):
            typer.echo(f"  {number}. {name}")
        selection = typer.prompt("Enter a number", type=int)
        if 1 <= selection <= len(options):
            return selection - 1
        raise ConfigError("Choose a number from the list.")
