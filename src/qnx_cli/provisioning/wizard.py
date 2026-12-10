"""Terminal progress and choices for qnx up."""

import logging
import os
import shlex
import shutil
import sys
from colorsys import hsv_to_rgb
from contextlib import contextmanager
from time import monotonic

import questionary
import typer
from rich.color import Color
from rich.console import Console, Group
from rich.live import Live
from rich.spinner import Spinner
from rich.style import Style
from rich.text import Text

from ..config import ConfigError

_QNX_FACTS = (
    "Many QNX device drivers run in user space, like regular applications.",
    "In QNX, opening a file sends a message to the process that serves it.",
    "A QNX thread that calls MsgSend() waits for the receiving thread to reply.",
)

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
        self.log = logging.Logger("qnx.up", level)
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

    @contextmanager
    def installing_sdp(self):
        message = "Installing QNX SDP 8.0. This may take a while."
        if not self.interactive or self.log.level != logging.INFO:
            with self.progress(message, done="QNX SDP 8.0 installed"):
                yield
            return

        program = os.path.abspath(sys.argv[0])
        command = "qnx"
        if os.path.basename(program) == "qnx" and shutil.which("qnx") != program:
            command = shlex.quote(program)
        hint = Text(f"In another terminal, start a project with {command} init hello-qnx", style="dim")
        console = Console(stderr=True)
        start = monotonic()
        spinner = Spinner("dots", text=message, style="cyan")

        def render():
            seconds = monotonic() - start
            index = int(seconds // 15) % len(_QNX_FACTS)
            trivia = Text()
            for position, letter in enumerate("Did you know?"):
                hue = (0.48 + position * 0.025 + seconds / 8) % 1
                red, green, blue = hsv_to_rgb(hue, 0.47, 1)
                color = Color.from_rgb(round(red * 255), round(green * 255), round(blue * 255))
                trivia.append(letter, Style(color=color, bold=True))
            trivia.append(f" {_QNX_FACTS[index]}")
            return Group(spinner, hint, trivia)

        # The dots spinner advances every 80 ms, so refresh faster than its frame interval.
        with Live(console=console, get_renderable=render, refresh_per_second=25, transient=True):
            yield
        self.complete("QNX SDP 8.0 installed")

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
