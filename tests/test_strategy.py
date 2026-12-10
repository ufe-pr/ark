from pathlib import Path
import sys

import pytest

from qnx_cli import StrategyContext, StrategyError, StrategyResult
from qnx_cli.strategy import list_strategies, load_strategy, parse_cli_args, resolve_strategy


def project_strategy(root, source, name="fixture", action="build"):
    path = root / ".qnx" / "strategies" / action / f"{name}.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("from qnx_cli import StrategyContext, StrategyResult\n" + source)
    return path


def context(root, action="build", strategy="fixture"):
    return StrategyContext(root, None, None, action, strategy)


def test_builtin_fixture(tmp_path):
    strategy = load_strategy(resolve_strategy(tmp_path, "build", "fixture"))
    assert strategy.description
    assert [(param.name, param.required) for param in strategy.parameters] == [
        ("output", False), ("text", False)
    ]
    result = strategy.invoke(context(tmp_path), {})
    assert result.success
    assert result.artifacts == [tmp_path / "build" / "fixture.txt"]
    assert result.artifacts[0].read_text() == "QNX CLI fixture\n"


def test_fixture_rejects_output_outside_project(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    strategy = load_strategy(resolve_strategy(project, "build", "fixture"))
    with pytest.raises(StrategyError, match="must stay inside the project"):
        strategy.invoke(context(project), {"output": "../elsewhere.txt"})
    assert not (tmp_path / "elsewhere.txt").exists()


def test_project_override_is_listed_without_import_and_requires_trust(tmp_path):
    sentinel = tmp_path / "imported"
    path = project_strategy(
        tmp_path,
        f"""
from pathlib import Path
Path({str(sentinel)!r}).touch()

def run(context: StrategyContext, *, repeat: int = 2) -> StrategyResult:
    artifact = context.project_root / 'override'
    artifact.write_text('project' * repeat)
    return StrategyResult(True, artifacts=[artifact])
""",
    )
    ref = resolve_strategy(tmp_path, "build", "fixture")
    refs = list_strategies(tmp_path)
    assert ref in refs
    assert len([candidate for candidate in refs if candidate.label == "build/fixture"]) == 1
    assert ref.path == path and ref.is_project
    with pytest.raises(StrategyError, match="user permissions"):
        load_strategy(ref)
    assert not sentinel.exists()
    before = sys.path.copy()
    strategy = load_strategy(ref, trust_project=True)
    assert sentinel.exists()
    assert sys.path == before
    assert [p.name for p in strategy.parameters] == ["repeat"]
    result = strategy.invoke(context(tmp_path), {})
    assert result.artifacts[0].read_text() == "projectproject"


@pytest.mark.parametrize("action,name", [("../build", "fixture"), ("build", "../fixture"), ("build", "fixture.py")])
def test_rejects_invalid_strategy_names(tmp_path, action, name):
    with pytest.raises(StrategyError, match="Invalid"):
        resolve_strategy(tmp_path, action, name)


@pytest.mark.parametrize("link_type", ["file", "action", "strategies_parent"])
def test_rejects_symlinks_escaping_strategy_root(tmp_path, link_type):
    project = tmp_path / "project"
    project.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    source = outside / "fixture.py"
    source.touch()
    parent = project / ".qnx" / "strategies"
    if link_type == "file":
        (parent / "build").mkdir(parents=True)
        (parent / "build" / "fixture.py").symlink_to(source)
    elif link_type == "action":
        parent.mkdir(parents=True)
        (parent / "build").symlink_to(outside, target_is_directory=True)
    else:
        (project / ".qnx").symlink_to(outside, target_is_directory=True)
    with pytest.raises(StrategyError, match="escapes its trusted root"):
        resolve_strategy(project, "build", "fixture")
    with pytest.raises(StrategyError, match="escapes its trusted root"):
        list_strategies(project)


@pytest.mark.parametrize(
    "definition",
    [
        "async def run(context: StrategyContext) -> StrategyResult: pass",
        "def run(context: StrategyContext, /, second: int) -> StrategyResult: pass",
        "def run(context: StrategyContext, *values: str) -> StrategyResult: pass",
        "def run(context: StrategyContext, **values: str) -> StrategyResult: pass",
        "def run(context: StrategyContext, *, value) -> StrategyResult: pass",
        "def run(context: StrategyContext) -> bool: pass",
        "def run(context: StrategyContext = None) -> StrategyResult: pass",
        "def run(context: StrategyContext) -> StrategyResult: yield StrategyResult(True)",
    ],
)
def test_rejects_invalid_signatures(tmp_path, definition):
    project_strategy(tmp_path, definition)
    with pytest.raises(StrategyError, match="build/fixture"):
        load_strategy(resolve_strategy(tmp_path, "build", "fixture"), trust_project=True)


def test_validates_arguments_before_calling_and_copies_defaults(tmp_path):
    project_strategy(
        tmp_path,
        """
from pathlib import Path
from typing import Annotated, Literal
from pydantic import Field

def run(
    context: StrategyContext,
    *,
    nullable: int | None,
    choice: Literal['debug', 'release'] = 'debug',
    count: Annotated[int, Field(gt=0)] = '2',
    output: Path = 'out.txt',
    items: list[int] = [],
) -> StrategyResult:
    items.append(count)
    (context.project_root / output).touch()
    return StrategyResult(
        True,
        artifacts=[output],
        data=dict(nullable=nullable, choice=choice, items=items),
    )
""",
    )
    strategy = load_strategy(resolve_strategy(tmp_path, "build", "fixture"), trust_project=True)
    current_context = context(tmp_path)
    with pytest.raises(StrategyError, match="requires argument 'nullable'"):
        strategy.invoke(current_context, {})
    with pytest.raises(StrategyError, match="no argument named 'extra'"):
        strategy.invoke(current_context, {"extra": True})
    with pytest.raises(StrategyError, match="invalid value for argument 'count'") as failure:
        strategy.invoke(current_context, {"nullable": None, "count": "SECRET_INPUT"})
    assert "SECRET_INPUT" not in str(failure.value)
    assert not (tmp_path / "out.txt").exists()

    for _ in range(2):
        result = strategy.invoke(current_context, {"nullable": None, "choice": "release"})
        assert result.data == {"nullable": None, "choice": "release", "items": [2]}
        assert result.artifacts == [Path("out.txt")]


@pytest.mark.parametrize(
    "body, diagnostic",
    [
        ("return True", "invalid StrategyResult"),
        ("return StrategyResult('yes')", "invalid StrategyResult"),
        ("return StrategyResult(True)", "without a build artifact"),
        ("return StrategyResult(True, artifacts=[Path('absent')])", "missing build artifact"),
        ("raise ValueError('SECRET_INPUT')", "raised an error"),
        ("context.require_environment()", "Run qnx up"),
    ],
)
def test_execution_failures_are_validated_and_redacted(tmp_path, body, diagnostic):
    project_strategy(tmp_path, f"""
from pathlib import Path

def run(context: StrategyContext) -> StrategyResult:
    {body}
""")
    strategy = load_strategy(resolve_strategy(tmp_path, "build", "fixture"), trust_project=True)
    with pytest.raises(StrategyError, match=diagnostic) as failure:
        strategy.invoke(context(tmp_path), {})
    assert "SECRET_INPUT" not in str(failure.value)


def test_cli_argument_yaml_and_first_equals():
    assert parse_cli_args(["flag=true", "empty=null", "values=[1, 2]", "x=a=b", "text='false'"]) == {
        "flag": True, "empty": None, "values": [1, 2], "x": "a=b", "text": "false"
    }
    with pytest.raises(StrategyError, match="Duplicate --arg for 'flag'"):
        parse_cli_args(["flag=true", "flag=false"])
    with pytest.raises(StrategyError, match="Invalid YAML for --arg 'key'") as failure:
        parse_cli_args(["key=[SECRET_INPUT"])
    assert "SECRET_INPUT" not in str(failure.value)
