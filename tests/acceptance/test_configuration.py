"""Configuration contracts exercised through inspection commands."""

import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from ruamel.yaml import YAML


def write(checkout, name, text):
    path = checkout.root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def test_nearest_project_and_nested_invocations(checkout):
    nested = checkout.root / "component/src"
    nested.mkdir(parents=True)
    root = checkout.run("config", "show", "--json")
    child = checkout.run("config", "show", "--json", cwd=nested)
    assert root.returncode == child.returncode == 0, root.stderr + child.stderr
    assert json.loads(root.stdout) == json.loads(child.stdout)

    (nested.parent / "arkcfg.yaml").write_text((checkout.root / "arkcfg.yaml").read_text().replace(
        "name: acceptance", "name: nested",
    ))
    nearest = checkout.run("config", "show", "--json", cwd=nested)
    assert nearest.returncode == 0, nearest.stderr
    assert json.loads(nearest.stdout)["project"]["name"] == "nested"


def test_fragment_order_whole_record_replacement_and_origin(checkout):
    write(checkout, "common.yaml", "actions:\n  launch: {strategy: ssh.exec, args: {connection: old, executable: /old}}\n")
    write(checkout, "fragments/first.yaml", "extends: [../common.yaml]\n")
    write(checkout, "fragments/last.yaml", "extends: [../common.yaml]\nactions:\n  launch: {strategy: qcc, args: {output: build/new}}\n")
    checkout.configure(extends=["fragments/first.yaml", "fragments/last.yaml", "common.yaml"])
    write(checkout, ".qnx/config/local.yaml", "actions:\n  launch: {strategy: qcc, args: {output: build/local}}\n")
    result = checkout.run("config", "show", "--origin", "--json")
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert data["config"]["actions"]["launch"] == {"strategy": "qcc", "args": {"output": "build/local"}}
    definition = next(item for item in data["origins"] if item["path"] == ["actions", "launch"])
    assert definition["source"].endswith("local.yaml:2")
    assert [source.rsplit("/", 1)[1] for source in definition["superseded"]] == ["common.yaml:2", "last.yaml:3"]
    assert "replaced" in result.stderr.lower()


@pytest.mark.parametrize(("fragment", "diagnostic"), [
    ("targets: {}\ntargets: {}\n", "duplicate"),
    ("extends: [arkcfg.yaml]\n", "cycle"),
    ("extends: [missing.yaml]\n", "missing.yaml"),
    ("targets:\n  board: {unexpected: true}\n", "unexpected"),
    ("actions:\n  bad: {strategy: qcc, steps: [build]}\n", "bad"),
])
def test_invalid_config_reports_the_responsible_source(checkout, fragment, diagnostic):
    checkout.configure(extends=["fragment.yaml"])
    write(checkout, "fragment.yaml", fragment)
    result = checkout.run("config", "show", "--json")
    assert result.returncode != 0
    assert "fragment.yaml" in result.stderr
    assert diagnostic in result.stderr.lower()
    assert result.stdout == ""


def test_completed_configuration_is_validated_after_overlay(checkout):
    checkout.configure(build_environment={"sdp": 8.0, "packages": {}})
    write(checkout, ".qnx/config/local.yaml", 'build_environment: {sdp: "8.0"}\n')
    result = checkout.run("config", "show", "--json")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["build_environment"]["sdp"] == "8.0"


def test_single_target_is_inferred_and_stale_selection_is_actionable(checkout):
    implicit = checkout.run("action", "list", "--json")
    assert implicit.returncode == 0, implicit.stderr
    assert json.loads(implicit.stdout)["target"] == "board"
    assert not (checkout.root / ".qnx/config/local.yaml").exists()
    config = YAML().load((checkout.root / "arkcfg.yaml").read_text())
    config["targets"]["second"] = {"arch": "x86_64"}
    checkout.configure(targets=config["targets"])
    missing = checkout.run("action", "list")
    assert missing.returncode != 0
    assert "board" in missing.stderr and "target" in missing.stderr.lower()
    local = write(checkout, ".qnx/config/local.yaml", "selected_target: removed\n")
    stale = checkout.run("action", "list")
    assert stale.returncode != 0
    assert "removed" in stale.stderr
    before = local.read_bytes()
    explicit = checkout.run("action", "list", "--target", "board", "--json")
    assert explicit.returncode == 0, explicit.stderr
    assert json.loads(explicit.stdout)["target"] == "board"
    assert local.read_bytes() == before
    conflict = checkout.run("action", "list", "--target", "board", "--scope", "project")
    assert conflict.returncode != 0


def test_concurrent_selection_preserves_other_local_configuration(checkout):
    checkout.configure(targets={f"lab{i}": {"arch": "x86_64"} for i in range(6)})
    local = write(checkout, ".qnx/config/local.yaml", "# operator settings\nresources:\n  disk: {mount: /Volumes/LAB}\n")
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda i: checkout.run("target", "select", f"lab{i}"), range(6)))
    assert all(result.returncode == 0 for result in results), [result.stderr for result in results]
    text = local.read_text()
    config = YAML().load(text)
    assert config["selected_target"] in {f"lab{i}" for i in range(6)}
    assert config["resources"] == {"disk": {"mount": "/Volumes/LAB"}}
    assert "# operator settings" in text
