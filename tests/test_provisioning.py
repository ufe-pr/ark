import base64
import os
import subprocess
from pathlib import Path

import pytest
from ruamel.yaml import YAML

from qnx_cli.environment import BuildEnvironment, EnvironmentError, read_environment
from qnx_cli.provisioning import setup


@pytest.fixture
def fake_sdp(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "settings"))
    monkeypatch.setattr(setup.platform, "system", lambda: "Linux")
    monkeypatch.setattr(setup, "_probe_os", lambda _instance: ("Linux", "x86_64"))
    monkeypatch.setattr(setup, "_canonical_root", lambda _instance, _root: "/opt/qnx800")
    monkeypatch.setattr(setup, "probe_compiler", lambda _environment: "12.2.0")


def test_up_saves_only_after_smoke_test_and_retries(monkeypatch, tmp_path, fake_sdp):
    attempts = []
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(BuildEnvironment, "verify_mount", lambda *_: pytest.fail("up inspected the project mount"))

    def smoke(environment):
        attempts.append(environment)
        if len(attempts) == 1:
            raise EnvironmentError("qcc failed")

    monkeypatch.setattr(setup, "smoke_build", smoke)
    with pytest.raises(EnvironmentError, match="qcc failed"):
        setup.ensure_environment()
    assert read_environment() is None
    environment, _ = setup.ensure_environment()
    assert read_environment() == environment
    assert setup.ensure_environment()[0] == environment
    assert len(attempts) == 3
    assert list(tmp_path.iterdir()) == [tmp_path / "settings"]


def test_failed_recheck_keeps_last_verified_record(monkeypatch, tmp_path, fake_sdp):
    monkeypatch.setattr(setup, "smoke_build", lambda *_args: None)
    environment, _ = setup.ensure_environment()

    def fail(*_args):
        raise EnvironmentError("qcc failed")

    monkeypatch.setattr(setup, "smoke_build", fail)
    with pytest.raises(EnvironmentError, match="qcc failed"):
        setup.ensure_environment()
    assert read_environment() == environment


def test_smoke_build_uses_scratch_in_execution_environment(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    environment = BuildEnvironment(
        backend="lima", instance="qnx-dev", root="/home/build/qnx800",
        script="/home/build/qnx800/qnxsdp-env.sh", guest_architecture="aarch64",
    )
    binary = b"fake ELF data"

    def smoke(self, command, *, capture):
        assert capture
        assert "mktemp -d /tmp/qnx-smoke." in command[2]
        assert 'cd "$scratch"' in command[2]
        assert 'puts("Hello from QNX!")' in command[4]
        return subprocess.CompletedProcess(command, 0, base64.b64encode(binary).decode(), "")

    def verify(artifact, architecture):
        assert artifact.read() == binary
        assert architecture == "aarch64le"

    monkeypatch.setattr(BuildEnvironment, "run_qnx", smoke)
    monkeypatch.setattr(setup, "verify_elf", verify)
    setup.smoke_build(environment)
    assert not list(tmp_path.iterdir())


def test_managed_guest_uses_debian_without_mounts_or_containerd(monkeypatch):
    monkeypatch.setattr(setup.platform, "machine", lambda: "arm64")

    def start(instance, command, *, capture):
        assert instance is None
        assert capture
        config = YAML(typ="safe").load(Path(command[-1]).read_text())
        assert config["base"] == ["template:_images/debian-12"]
        assert config["mounts"] == []
        assert config["containerd"] == {"system": False, "user": False}
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(setup, "run", start)
    setup.create_lima("qnx-dev")


def test_probe_does_not_include_unsanitized_compiler_output(monkeypatch):
    environment = BuildEnvironment(
        backend="native",
        root="/opt/qnx800",
        script="/opt/qnx800/qnxsdp-env.sh",
        guest_architecture="x86_64",
    )
    monkeypatch.setattr(
        BuildEnvironment, "run_qnx",
        lambda *args, **kwargs: subprocess.CompletedProcess(["qcc"], 1, "", "private output"),
    )
    with pytest.raises(EnvironmentError, match="compiler probe failed") as error:
        setup.probe_compiler(environment)
    assert "private output" not in str(error.value)


@pytest.mark.integration
def test_live_cli_compiles_a_qnx_executable(monkeypatch, tmp_path_factory):
    workspace = os.environ.get("QNX_TEST_WORKSPACE")
    if not workspace:
        pytest.skip("Set QNX_TEST_WORKSPACE to a writable path in the verified build environment.")
    import tempfile

    from typer.testing import CliRunner

    from qnx_cli.cli import app
    from qnx_cli.compiler import verify_executable

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("qnx-integration-settings")))
    runner = CliRunner()
    up_arguments = ["up"]
    if instance := os.environ.get("QNX_TEST_INSTANCE"):
        up_arguments.extend(["--instance", instance])
    if root := os.environ.get("QNX_TEST_SDP_ROOT"):
        up_arguments.extend(["--sdp-root", root])

    original = Path.cwd()
    with tempfile.TemporaryDirectory(prefix=".qnx-integration-", dir=workspace) as live:
        try:
            monkeypatch.chdir(live)
            up = runner.invoke(app, up_arguments)
            assert up.exit_code == 0, up.output
            init = runner.invoke(app, ["init", "hello project"])
            assert init.exit_code == 0, init.output
            monkeypatch.chdir(Path(live, "hello project"))
            build = runner.invoke(app, ["build", "--arg", 'output="build/a name; hello"'])
            assert build.exit_code == 0, build.output
            verify_executable(Path("build/a name; hello"), "aarch64le")
            Path(".qnx/config").mkdir(parents=True)
            Path(".qnx/config/local.yaml").write_text("toolchain:\n  architecture: x86_64\n")
            x86_build = runner.invoke(app, ["build", "--arg", "output=build/hello-x86"])
            assert x86_build.exit_code == 0, x86_build.output
            verify_executable(Path("build/hello-x86"), "x86_64")
            Path("main.c").write_text("#error Intentional compiler failure\n")
            failed = runner.invoke(app, ["build"])
            assert failed.exit_code == 1
            assert not Path("build/hello").exists()
        finally:
            monkeypatch.chdir(original)
