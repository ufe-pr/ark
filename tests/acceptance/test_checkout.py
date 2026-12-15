"""Product contracts that require no SDK, VM, credentials, or target."""

import json
from pathlib import Path

import pytest
from ruamel.yaml import YAML


def assert_no_external_calls(checkout):
    assert not Path(checkout.env["ARK_ACCEPTANCE_EXTERNAL_CALLS"]).exists()


def test_project_declares_sdk_and_software_center_packages(checkout):
    requirements = {
        "sdp": "8.0",
        "packages": {"com.qnx.qnx800.target.qemuvirt": "0.2.1.00087T202507241124L"},
    }
    checkout.configure(build_environment=requirements)
    result = checkout.run("config", "show", "--json")
    assert result.returncode == 0, result.stderr
    config = json.loads(result.stdout)
    assert config["build_environment"] == requirements
    assert_no_external_calls(checkout)


@pytest.mark.parametrize("arguments", [
    ("target", "list", "--json"),
    ("target", "show", "board", "--json"),
    ("action", "list", "--scope", "project", "--json"),
    ("config", "show", "--origin", "--json"),
])
def test_inspection_works_before_setup_and_changes_no_files(checkout, arguments):
    before = checkout.files()
    result = checkout.run(*arguments)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)
    assert checkout.files() == before
    assert_no_external_calls(checkout)


def test_selection_preserves_local_settings_and_needs_no_environment(checkout):
    local = checkout.root / ".qnx/config/local.yaml"
    local.parent.mkdir(parents=True)
    local.write_text("# Lab settings\nresources:\n  console: {device: /dev/lab-console} # operator choice\n")
    result = checkout.run("target", "select", "board")
    assert result.returncode == 0, result.stderr
    text = local.read_text()
    assert "# Lab settings" in text and "# operator choice" in text
    data = YAML().load(text)
    assert data["selected_target"] == "board"
    assert data["resources"]["console"]["device"] == "/dev/lab-console"
    assert_no_external_calls(checkout)


@pytest.mark.parametrize("command", ["doctor", "up"])
def test_environment_commands_validate_the_project_before_inspecting_machines(checkout, command):
    (checkout.root / "arkcfg.yaml").write_text("version: 2\nbuild_environment: [invalid\n")
    result = checkout.run(command)
    assert result.returncode != 0
    assert "arkcfg.yaml" in result.stderr
    assert_no_external_calls(checkout)


def test_doctor_without_setup_reports_unavailable_and_leaves_no_state(checkout):
    before = checkout.files()
    result = checkout.run("doctor")
    assert result.returncode != 0
    assert "ark up" in result.stderr.lower()
    assert checkout.files() == before
    assert not Path(checkout.env["XDG_CONFIG_HOME"]).exists()
    assert_no_external_calls(checkout)


def test_init_produces_a_project_with_inspectable_build_requirements(checkout, tmp_path):
    destination = tmp_path / "new app"
    result = checkout.run("init", str(destination))
    assert result.returncode == 0, result.stderr
    config = YAML().load((destination / "arkcfg.yaml").read_text())
    assert "build_environment" in config, "The scaffold must declare its build environment requirements."
    assert config["build_environment"]["sdp"]
    assert "packages" in config["build_environment"]
    actions = checkout.run("action", "list", "--json", cwd=destination)
    assert actions.returncode == 0, actions.stderr
    inspection = json.loads(actions.stdout)
    assert inspection["target"] == "qemu"
    declarations = {action["action"]: action for action in inspection["actions"]}
    assert {"image", "boot", "logs", "stop", "deploy", "run"} <= declarations.keys()
    assert declarations["deploy"]["args"]["connection"] == "runtime"
    assert declarations["build"]["args"]["output"] == declarations["deploy"]["args"]["source"]
    assert (destination / ".qnx/strategies/qemu-image.py").is_file()
    assert not (destination / "build").exists()
    assert_no_external_calls(checkout)


@pytest.mark.parametrize("overrides", [
    {},
    {"identity_file": "/keys/lab-key"},
    {"known_hosts_file": "/keys/lab-hosts"},
    {"identity_file": "/keys/lab-key", "known_hosts_file": "/keys/lab-hosts"},
])
def test_ssh_file_overrides_are_independently_optional(checkout, overrides):
    connection = {"kind": "ssh", "host": "example.invalid", "user": "qnx", **overrides}
    checkout.configure(targets={"board": {"arch": "x86_64", "connections": {"runtime": connection}}})
    result = checkout.run("config", "show", "--json")
    assert result.returncode == 0, result.stderr
    effective = json.loads(result.stdout)["targets"]["board"]["connections"]["runtime"]
    assert effective == connection
    assert_no_external_calls(checkout)
