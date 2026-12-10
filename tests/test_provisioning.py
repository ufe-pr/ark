import os
import subprocess
from pathlib import Path

import pytest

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

    def smoke(environment, cwd, source, output, architecture):
        attempts.append(environment)
        assert 'puts("Hello from QNX!")' in source.read_text()
        assert cwd == tmp_path
        assert architecture == "aarch64le"
        if len(attempts) == 1:
            raise EnvironmentError("qcc failed")

    monkeypatch.setattr(setup, "compile_source", smoke)
    with pytest.raises(EnvironmentError, match="qcc failed"):
        setup.ensure_environment(cwd=tmp_path)
    assert read_environment() is None
    environment, _ = setup.ensure_environment(cwd=tmp_path)
    assert read_environment() == environment
    assert setup.ensure_environment(cwd=tmp_path)[0] == environment
    assert len(attempts) == 3
    assert not list(tmp_path.glob(".qnx-smoke-*"))


def test_failed_recheck_keeps_last_verified_record(monkeypatch, tmp_path, fake_sdp):
    monkeypatch.setattr(setup, "compile_source", lambda *_args: None)
    environment, _ = setup.ensure_environment(cwd=tmp_path)

    def fail(*_args):
        raise EnvironmentError("qcc failed")

    monkeypatch.setattr(setup, "compile_source", fail)
    with pytest.raises(EnvironmentError, match="qcc failed"):
        setup.ensure_environment(cwd=tmp_path)
    assert read_environment() == environment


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
