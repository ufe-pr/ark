"""Extension behavior through commands and authored project strategies."""

import json

import pytest


def strategy(checkout, source, name="probe"):
    file = checkout.root / ".qnx/strategies" / f"{name}.py"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("from qnx_cli import StrategyContext, StrategyResult\n" + source)
    checkout.configure(actions={"probe": {"strategy": f"project:{name}"}})
    return file


def test_discovery_does_not_import_project_code(checkout):
    strategy(checkout,
        'from pathlib import Path\nPath("imported").touch()\n'
        'def run(context: StrategyContext) -> StrategyResult:\n'
        '    (context.project_root / "executed").touch()\n    return StrategyResult(True)\n')
    for arguments in (("strategy", "list"), ("action", "list", "--scope", "project")):
        result = checkout.run(*arguments)
        assert result.returncode == 0, result.stderr
        assert not (checkout.root / "imported").exists()
    inspected = checkout.run("strategy", "inspect", "project:probe")
    assert inspected.returncode == 0, inspected.stderr
    assert (checkout.root / "imported").exists()
    assert not (checkout.root / "executed").exists()
    result = checkout.run("do", "probe", "--scope", "project")
    assert result.returncode == 0, result.stderr
    assert (checkout.root / "executed").exists()


@pytest.mark.parametrize("local", [False, True])
def test_project_trust_opt_out_can_be_overridden_for_one_invocation(checkout, local):
    strategy(checkout,
        'from pathlib import Path\nPath("imported").touch()\n'
        'def run(context: StrategyContext) -> StrategyResult:\n'
        '    (context.project_root / "executed").touch()\n    return StrategyResult(True)\n')
    checkout.configure(trust_project=local)
    if local:
        overlay = checkout.root / ".qnx/config/local.yaml"
        overlay.parent.mkdir()
        overlay.write_text("trust_project: false\n")

    for arguments in (
        ("do", "probe", "--scope", "project"),
        ("strategy", "inspect", "project:probe"),
    ):
        result = checkout.run(*arguments)
        assert result.returncode != 0
        assert "trust_project: false" in result.stderr
        assert not (checkout.root / "imported").exists()
        assert not (checkout.root / "executed").exists()
    inspected = checkout.run("strategy", "inspect", "make")
    assert inspected.returncode == 0, inspected.stderr
    inspected = checkout.run("strategy", "inspect", "project:probe", "--trust-project")
    assert inspected.returncode == 0, inspected.stderr
    assert (checkout.root / "imported").exists()
    assert not (checkout.root / "executed").exists()
    allowed = checkout.run("do", "probe", "--scope", "project", "--trust-project")
    assert allowed.returncode == 0, allowed.stderr
    assert (checkout.root / "executed").exists()
    denied = checkout.run("do", "probe", "--scope", "project")
    assert denied.returncode != 0 and "trust_project: false" in denied.stderr


@pytest.mark.parametrize(("name", "filename"), [("make", "Makefile"), ("cmake", "CMakeLists.txt")])
def test_disabling_project_trust_blocks_build_scripts(checkout, name, filename):
    (checkout.root / filename).write_text("# project build script\n")
    checkout.configure(trust_project=False, actions={"build": {"strategy": name}})
    result = checkout.run("build", "--scope", "project")
    assert result.returncode != 0
    assert "trust_project: false" in result.stderr
    assert not (checkout.root / "build").exists()
    allowed = checkout.run("build", "--scope", "project", "--trust-project")
    assert allowed.returncode != 0 and "qnx up" in allowed.stderr


@pytest.mark.parametrize("link", ["file", "directory"])
def test_project_code_cannot_escape_its_declared_directory(checkout, tmp_path, link):
    source = tmp_path / "outside.py"
    source.write_text('from pathlib import Path\nPath("escaped").touch()\n')
    folder = checkout.root / ".qnx/strategies"
    folder.parent.mkdir()
    if link == "directory":
        folder.symlink_to(tmp_path, target_is_directory=True)
        name = "outside"
    else:
        folder.mkdir()
        (folder / "probe.py").symlink_to(source)
        name = "probe"
    checkout.configure(actions={"probe": {"strategy": f"project:{name}"}})
    configured = checkout.run("config", "show", "--json")
    assert configured.returncode == 0, configured.stderr
    result = checkout.run("do", "probe", "--scope", "project")
    assert result.returncode != 0
    assert not (checkout.root / "escaped").exists()


def test_argument_types_forwarding_and_literal_values(checkout):
    strategy(checkout,
        'import json\n'
        'def run(context: StrategyContext, *, flag: bool, count: int, text: str, argv: list[str]) -> StrategyResult:\n'
        '    (context.project_root / "received.json").write_text(json.dumps([flag, count, text, argv]))\n'
        '    return StrategyResult(True)\n')
    checkout.configure(actions={"probe": {"strategy": "project:probe", "forward_args": "argv"}})
    result = checkout.run("do", "probe", "--scope", "project",
                          "--arg", "flag=true", "--arg", "count=2", "--arg", "text='false'",
                          "--", "--verbose", "literal ; $name", "a=b")
    assert result.returncode == 0, result.stderr
    assert json.loads((checkout.root / "received.json").read_text()) == [
        True, 2, "false", ["--verbose", "literal ; $name", "a=b"],
    ]


@pytest.mark.parametrize(("tail", "diagnostic"), [
    (("--arg", "argv=[]", "--", "extra"), "argv"),
    (("--arg", "flag=true", "--arg", "flag=false"), "duplicate"),
    (("--arg", "flag=[broken"), "yaml"),
])
def test_ambiguous_or_invalid_arguments_fail_before_execution(checkout, tail, diagnostic):
    strategy(checkout,
        'def run(context: StrategyContext, *, argv: list[str] = [], flag: bool = False) -> StrategyResult:\n'
        '    (context.project_root / "executed").touch()\n    return StrategyResult(True)\n')
    checkout.configure(actions={"probe": {"strategy": "project:probe", "forward_args": "argv"}})
    result = checkout.run("do", "probe", "--scope", "project", *tail)
    assert result.returncode != 0
    assert diagnostic in result.stderr.lower()
    assert not (checkout.root / "executed").exists()


def test_all_statically_known_arguments_are_checked_before_workflow_effects(checkout):
    strategy(checkout,
        'def run(context: StrategyContext) -> StrategyResult:\n'
        '    (context.project_root / "changed").touch()\n    return StrategyResult(True)\n')
    file = checkout.root / ".qnx/strategies/second.py"
    file.write_text(
        'from qnx_cli import StrategyContext, StrategyResult\n'
        'def run(context: StrategyContext, *, release: str) -> StrategyResult:\n'
        '    return StrategyResult(True)\n')
    checkout.configure(actions={
        "first": {"strategy": "project:probe"},
        "second": {"strategy": "project:second"},
        "dev": {"steps": ["first", "second"]},
    })
    result = checkout.run("dev", "--scope", "project")
    assert result.returncode != 0
    assert "release" in result.stderr
    assert not (checkout.root / "changed").exists()


def test_unhandled_strategy_errors_do_not_expose_private_values(checkout):
    strategy(checkout,
        'def run(context: StrategyContext) -> StrategyResult:\n'
        '    raise ValueError("private-value-acceptance-secret")\n')
    result = checkout.run("do", "probe", "--scope", "project")
    assert result.returncode != 0
    assert "probe" in result.stderr
    assert "private-value-acceptance-secret" not in result.stdout + result.stderr
