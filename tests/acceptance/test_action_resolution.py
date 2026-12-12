"""Resolve declarations and reject invalid workflows before execution."""

import json

import pytest


def test_component_references_and_release_binding_work_from_any_directory(checkout):
    component = checkout.root / "services/gateway"
    component.mkdir(parents=True)
    (component / "fragment.yaml").write_text(
        'components:\n  gateway:\n    root: .\n'
        '    artifacts:\n      program: {path: "build/{target.arch}/gateway"}\n'
        '    recipes:\n      build:\n        strategy: "project:copy-source"\n'
        '        args: {source: "{component.root}/main.c", output: {artifact: gateway.program}}\n'
        '        outputs: {program: {artifact: gateway.program}}\n')
    source = component / "main.c"
    source.write_text("component input\n")
    strategies = checkout.root / ".qnx/strategies"
    strategies.mkdir(parents=True)
    (strategies / "copy-source.py").write_text(
        'from pathlib import Path\nfrom qnx_cli import StrategyContext, StrategyResult\n'
        'def run(context: StrategyContext, *, source: Path, output: Path) -> StrategyResult:\n'
        '    output.parent.mkdir(parents=True, exist_ok=True)\n'
        '    output.write_bytes(source.read_bytes())\n'
        '    return StrategyResult(True, artifacts=[output])\n')
    (strategies / "stage.py").write_text(
        'from pathlib import Path\nfrom qnx_cli import StrategyContext, StrategyResult\n'
        'def run(context: StrategyContext, *, source: Path) -> StrategyResult:\n'
        '    assert source.is_file()\n'
        '    return StrategyResult(True, data={"id": "component-release"})\n')
    (strategies / "activate.py").write_text(
        'from qnx_cli import StrategyContext, StrategyResult\n'
        'def run(context: StrategyContext, *, release: str) -> StrategyResult:\n'
        '    (context.project_root / "active").write_text(release)\n'
        '    return StrategyResult(True)\n')
    checkout.configure(extends=["services/gateway/fragment.yaml"], targets={"lab": {
        "arch": "x86_64",
        "actions": {
            "gateway:build": {"use": "gateway.build"},
            "stage": {"strategy": "project:stage", "args": {"source": {"artifact": "gateway.program"}},
                      "outputs": {"release": {"result": "id", "type": "string"}}},
            "activate": {"strategy": "project:activate", "requires_args": ["release"]},
            "dev": {"steps": ["gateway:build", {"action": "stage", "id": "staged"},
                             {"action": "activate", "args": {"release": {"from": "staged.release"}}}]},
        },
    }})
    for cwd in (checkout.root, component):
        result = checkout.run("dev", "--target", "lab", cwd=cwd)
        assert result.returncode == 0, result.stderr
        assert (component / "build/x86_64/gateway").read_bytes() == source.read_bytes()
        assert (checkout.root / "active").read_text() == "component-release"


@pytest.mark.parametrize(("actions", "recipes", "diagnostic"), [
    ({"a": {"steps": ["b"]}, "b": {"steps": ["a"]}}, {}, "cycle"),
    ({"a": {"use": "missing"}}, {}, "missing"),
    ({"a": {"use": "loop"}}, {"loop": {"use": "loop"}}, "cycle"),
    ({"a": {"steps": [{"action": "b", "id": "same"}, {"action": "b", "id": "same"}]},
      "b": {"strategy": "qcc"}}, {}, "same"),
    ({"a": {"strategy": "ssh.exec", "args": {"connection": "missing", "executable": "/tmp/hello"}}},
     {}, "missing"),
    ({"a": {"steps": [{"action": "b", "args": {"source": {"from": "later.file"}}},
                      {"action": "b", "id": "later"}]}, "b": {"strategy": "qcc"}}, {}, "later.file"),
])
def test_invalid_action_graphs_fail_before_execution(checkout, actions, recipes, diagnostic):
    checkout.configure(recipes=recipes, targets={"lab": {"actions": actions}})
    before = checkout.files()
    result = checkout.run("do", "a", "--target", "lab")
    assert result.returncode != 0
    assert diagnostic in result.stderr.lower()
    assert checkout.files() == before


def test_exact_action_names_define_the_callable_interface(checkout):
    checkout.configure(targets={"lab": {"actions": {"gateway:run": {"strategy": "ssh.exec", "args": {
        "connection": "runtime", "executable": "/tmp/gateway",
    }}}, "connections": {"runtime": {"kind": "ssh", "host": "example.invalid", "user": "qnx"}}}})
    listing = checkout.run("action", "list", "--target", "lab", "--json")
    assert listing.returncode == 0, listing.stderr
    assert [item["action"] for item in json.loads(listing.stdout)["actions"]] == ["gateway:run"]
    missing = checkout.run("run", "--target", "lab")
    assert missing.returncode != 0
    assert "action list" in missing.stderr


def test_override_warning_precedes_the_first_effect(checkout):
    strategies = checkout.root / ".qnx/strategies"
    strategies.mkdir(parents=True)
    (strategies / "effect.py").write_text(
        'from qnx_cli import StrategyContext, StrategyResult\n'
        'def run(context: StrategyContext) -> StrategyResult:\n'
        '    print("FIRST_EFFECT", flush=True)\n    return StrategyResult(True)\n')
    checkout.configure(actions={
        "a": {"strategy": "project:effect"}, "b": {"strategy": "project:effect"},
        "dev": {"steps": ["a", "b"]},
    })
    local = checkout.root / ".qnx/config/local.yaml"
    local.parent.mkdir(parents=True)
    local.write_text("actions:\n  dev: {steps: [b]}\n")
    # Merge the streams at the OS boundary to observe their real ordering.
    import subprocess
    executed = subprocess.run(
        [str(checkout.executable), "dev", "--scope", "project"],
        cwd=checkout.root, env=checkout.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, timeout=20,
    )
    assert executed.returncode == 0, executed.stdout
    assert executed.stdout.lower().index("replaced") < executed.stdout.index("FIRST_EFFECT")
