"""Exercise project-defined workflows through the public CLI and strategy contract."""

import pytest


@pytest.fixture
def services(checkout):
    folder = checkout.root / ".qnx/strategies"
    folder.mkdir(parents=True)
    (folder / "stage.py").write_text(
        'from uuid import uuid4\n'
        'from qnx_cli import StrategyContext, StrategyResult\n'
        'def run(context: StrategyContext) -> StrategyResult:\n'
        '    release = uuid4().hex\n'
        '    with (context.project_root / "releases").open("a") as record:\n'
        '        record.write(release + "\\n")\n'
        '    return StrategyResult(True, data={"release": release})\n'
    )
    (folder / "activate.py").write_text(
        'from qnx_cli import StrategyContext, StrategyResult\n'
        'def run(context: StrategyContext, *, release: str) -> StrategyResult:\n'
        '    assert release in (context.project_root / "releases").read_text().splitlines()\n'
        '    (context.project_root / "ready").write_text(release)\n'
        '    return StrategyResult(True)\n'
    )
    (folder / "launch.py").write_text(
        'from qnx_cli import StrategyContext, StrategyResult\n'
        'def run(context: StrategyContext) -> StrategyResult:\n'
        '    release = (context.project_root / "ready").read_text()\n'
        '    (context.project_root / "serving").write_text(release)\n'
        '    return StrategyResult(True)\n'
    )
    actions = {
        "stage": {"strategy": "project:stage", "outputs": {"release": {"result": "release", "type": "string"}}},
        "activate": {"strategy": "project:activate", "requires_args": ["release"]},
        "launch": {"strategy": "project:launch"},
        "dev": {"steps": [
            {"action": "stage", "id": "previous"},
            {"action": "stage", "id": "current"},
            {"action": "activate", "args": {"release": {"from": "current.release"}}},
            "launch",
        ]},
    }
    checkout.configure(actions=actions)
    return checkout, actions


def test_workflow_uses_its_staged_release_and_launches_after_readiness(services):
    checkout, _ = services
    result = checkout.run("dev", "--scope", "project")
    assert result.returncode == 0, result.stderr
    previous, current = (checkout.root / "releases").read_text().splitlines()
    assert previous != current
    assert (checkout.root / "ready").read_text() == current
    assert (checkout.root / "serving").read_text() == current


def test_unavailable_stage_output_stops_activation_and_launch(services):
    checkout, actions = services
    actions["stage"]["outputs"]["release"]["result"] = "missing"
    checkout.configure(actions=actions)
    result = checkout.run("dev", "--scope", "project")
    assert result.returncode != 0
    assert "missing" in result.stderr.lower()
    assert (checkout.root / "releases").is_file()
    assert not (checkout.root / "ready").exists()
    assert not (checkout.root / "serving").exists()
