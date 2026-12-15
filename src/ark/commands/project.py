"""Scaffold a QNX project."""

from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated

import typer
from ruamel.yaml import YAML

from ..config import PROJECT_FILE, ConfigError
from .common import report_errors


def init(directory: Annotated[Path, typer.Argument(help="Directory for the new project.")]) -> None:
    """Create a hello-world QNX project."""
    with report_errors():
        destination = directory.absolute()
        if destination.exists() or destination.is_symlink():
            raise ConfigError(f"{directory} already exists. Choose a new project directory.")
        template = files("ark").joinpath("templates", "hello-world")
        yaml = YAML(typ="safe")
        config = yaml.load(template.joinpath(PROJECT_FILE).read_text(encoding="utf-8"))
        config["project"]["name"] = destination.name
        yaml.default_flow_style = False
        with TemporaryDirectory(prefix=".ark-init-", dir=destination.parent) as temporary:
            stage = Path(temporary) / "project"
            stage.mkdir()
            with (stage / PROJECT_FILE).open("x", encoding="utf-8") as stream:
                yaml.dump(config, stream)
            for template_name, output_name in (
                ("main.c", "main.c"), ("gitignore", ".gitignore"),
                ("qemu-image.py", ".qnx/strategies/qemu-image.py"),
            ):
                output = stage / output_name
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_bytes(template.joinpath(template_name).read_bytes())
            if destination.exists() or destination.is_symlink():
                raise ConfigError(f"{directory} already exists. Choose a new project directory.")
            stage.rename(destination)
        typer.echo(f"Created {directory}.")
