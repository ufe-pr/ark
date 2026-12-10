import shlex
import subprocess

import pytest
from typer.testing import CliRunner

from qnx_cli import cli, compiler, environment

runner = CliRunner()


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "settings"))
    assert runner.invoke(cli.app, ["init", "project"]).exit_code == 0
    root = tmp_path / "project"
    monkeypatch.chdir(root)
    config = root / "qnx.yaml"
    with config.open("a", encoding="utf-8") as stream:
        stream.write(
            "\n"
            "targets:\n"
            "  board:\n"
            '    host: "::1"\n'
            "    user: developer\n"
            "    architecture: aarch64le\n"
            "    port: 2222\n"
            "deploy:\n"
            "  strategy: scp\n"
            "  args:\n"
            "    destination: /tmp/demo app\n"
            "run:\n"
            "  strategy: ssh\n"
            "  args:\n"
            "    executable: /tmp/demo app\n"
        )
    return root


def test_deploy_checks_artifact_and_preserves_executable_mode_arguments(project, monkeypatch):
    artifact = project / "build" / "hello"
    artifact.parent.mkdir()
    artifact.touch(mode=0o755)
    verified = []

    def verify(path, architecture):
        verified.append((path, architecture))

    def scp(instance, command, *, cwd):
        assert verified == [(artifact, "aarch64le")]
        assert instance is None and cwd == project
        assert command == [
            "scp", "-s", "-p", "-P", "2222", "--", str(artifact), "developer@[::1]:/tmp/demo app",
        ]
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(compiler, "verify_executable", verify)
    monkeypatch.setattr(environment, "run", scp)
    result = runner.invoke(cli.app, ["deploy"])
    assert result.exit_code == 0, result.output


def test_deploy_rejects_non_qnx_artifact_without_contacting_target(project, monkeypatch):
    artifact = project / "build" / "hello"
    artifact.parent.mkdir()
    artifact.write_text("ordinary text")
    artifact.chmod(0o755)
    monkeypatch.setattr(environment, "run", lambda *args, **kwargs: pytest.fail("Unexpected network call"))
    result = runner.invoke(cli.app, ["deploy"])
    assert result.exit_code == 1
    assert "ELF64" in result.output


def test_run_quotes_remote_path_and_propagates_remote_exit_status(project, monkeypatch):
    remote = "/tmp/demo 'app'; echo unexpected"

    def ssh(instance, command, *, cwd):
        assert instance is None and cwd == project
        assert command[:-1] == ["ssh", "-T", "-p", "2222", "--", "developer@::1"]
        assert shlex.split(command[-1]) == ["exec", remote]
        return subprocess.CompletedProcess(command, 27)

    monkeypatch.setattr(environment, "run", ssh)
    result = runner.invoke(cli.app, ["run", "--arg", f'executable="{remote}"'])
    assert result.exit_code == 27
    assert "status 27" in result.output


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ("architecture: x86_64", "does not match"),
        ('host: "-ProxyCommand"', "hostname or IP address"),
    ],
)
def test_target_configuration_fails_before_network(project, monkeypatch, change, message):
    config = project / "qnx.yaml"
    text = config.read_text()
    if change.startswith("architecture"):
        text = text.replace("    architecture: aarch64le", f"    {change}")
    else:
        text = text.replace('    host: "::1"', f"    {change}")
    config.write_text(text)
    monkeypatch.setattr(environment, "run", lambda *args, **kwargs: pytest.fail("Unexpected network call"))
    result = runner.invoke(cli.app, ["run"])
    assert result.exit_code == 1
    assert message in result.output


def test_run_requires_selection_with_multiple_targets(project, monkeypatch):
    config = project / "qnx.yaml"
    config.write_text(config.read_text().replace("deploy:", "  other: {host: other, user: dev, architecture: aarch64le}\ndeploy:"))
    monkeypatch.setattr(environment, "run", lambda *args, **kwargs: pytest.fail("Unexpected network call"))
    result = runner.invoke(cli.app, ["run"])
    assert result.exit_code == 1
    assert "Use --target NAME" in result.output
