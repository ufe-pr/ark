from pathlib import Path

import pytest

from qnx_cli.config import ConfigError, find_project_root, load_project_config, resolve_action


SHARED = """\
version: 1
project:
  name: example
toolchain:
  sdp: "8.0"
  architecture: aarch64le
build:
  strategy: qcc
  args:
    source: main.c
    options:
      speed: true
      debug: false
"""


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    (root / "qnx.yaml").write_text(SHARED, encoding="utf-8")
    return root


def write_local(root: Path, content: str) -> None:
    path = root / ".qnx/config/local.yaml"
    path.parent.mkdir(parents=True)
    path.write_text(content, encoding="utf-8")


def test_finds_nearest_project(project: Path) -> None:
    nested = project / "nested"
    leaf = nested / "src"
    leaf.mkdir(parents=True)
    (nested / "qnx.yaml").write_text(SHARED, encoding="utf-8")
    assert find_project_root(leaf) == nested


def test_missing_project(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"No qnx\.yaml found"):
        find_project_root(tmp_path)


def test_argument_precedence_replaces_nested_values(project: Path) -> None:
    write_local(project, "build:\n  args:\n    options: {debug: true}\n    output: build/local\n")
    config = load_project_config(project)

    action = resolve_action(config, "build", overrides={"output": "build/cli"})

    assert action.strategy == "qcc"
    assert action.args == {
        "source": "main.c",
        "options": {"debug": True},
        "output": "build/cli",
    }
    assert config.build.args["output"] == "build/local"


def test_strategy_switch_discards_each_previous_layers_arguments(project: Path) -> None:
    write_local(project, "build:\n  strategy: fixture\n  args:\n    output: fixture.txt\n")
    config = load_project_config(project)

    assert resolve_action(config, "build").args == {"output": "fixture.txt"}
    switched = resolve_action(config, "build", strategy="qcc", overrides={"output": "other"})
    assert switched.strategy == "qcc"
    assert switched.args == {"output": "other"}


@pytest.mark.parametrize(
    ("content", "match"),
    [
        ("version: 1\nversion: 1\n", "Invalid YAML"),
        ("build: [invalid\n", "Invalid YAML"),
        ("unexpected: true\n", "unexpected"),
        ("build: {arg: x}\n", "build.arg"),
        ("build: {args: [bad]}\n", "build.args"),
    ],
)
def test_rejects_invalid_local_overrides(project: Path, content: str, match: str) -> None:
    write_local(project, content)
    with pytest.raises(ConfigError, match=match):
        load_project_config(project)


def test_checks_shared_config_before_local_overrides(project: Path) -> None:
    (project / "qnx.yaml").write_text(SHARED.replace('"8.0"', '8.0'), encoding="utf-8")
    write_local(project, 'toolchain: {sdp: "8.0"}\n')

    with pytest.raises(ConfigError, match=r"qnx\.yaml.*toolchain\.sdp"):
        load_project_config(project)


def test_missing_action_can_be_selected_explicitly(project: Path) -> None:
    config = load_project_config(project)
    with pytest.raises(ConfigError, match="No strategy configured for clean"):
        resolve_action(config, "clean")

    action = resolve_action(config, "clean", strategy="fixture")
    assert action.strategy == "fixture"
    assert action.args == {}
