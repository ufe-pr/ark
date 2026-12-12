"""Scaffold a QNX project."""

from importlib.resources import files
from pathlib import Path
from typing import Annotated

import typer
from ruamel.yaml import YAML

from ..config import ConfigError
from .common import report_errors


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
