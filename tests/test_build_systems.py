from pathlib import Path
from subprocess import CompletedProcess

import pytest
from typer.testing import CliRunner

from qnx_cli.cli import app
from qnx_cli.environment import BuildEnvironment, save_environment

runner = CliRunner()


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "settings"))
    assert runner.invoke(app, ["init", "sample"]).exit_code == 0
    monkeypatch.chdir(tmp_path / "sample")
    Path("CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.18)\n")
    Path("Makefile").write_text("all:\n\tfalse\n")
    save_environment(BuildEnvironment(
        backend="native",
        root="/opt/qnx800",
        script="/opt/qnx800/qnxsdp-env.sh",
        guest_architecture="x86_64",
    ))
    return tmp_path / "sample"


@pytest.mark.parametrize("name", ["cmake", "make"])
def test_project_build_scripts_require_approval_before_invocation(project, monkeypatch, name):
    def unexpected(*args, **kwargs):
        pytest.fail("The project tried to run a build script before approval")

    monkeypatch.setattr(BuildEnvironment, "run_qnx", unexpected)
    result = runner.invoke(app, ["build", "--strategy", name])
    assert result.exit_code == 1
    assert "--trust-project" in result.output
    assert not (project / "build").exists()


def test_cmake_failure_stops_before_build(project, monkeypatch):
    invocations = []

    def configure(self, argv, *, cwd, **kwargs):
        invocations.append(argv)
        assert cwd == project
        assert "-S" in argv
        assert "QNX_CMAKE_VARIANT=gcc_ntoaarch64le" in argv
        return CompletedProcess(argv, 2)

    monkeypatch.setattr(BuildEnvironment, "run_qnx", configure)
    result = runner.invoke(app, ["build", "--strategy", "cmake", "--trust-project"])
    assert result.exit_code == 1
    assert "CMake configure failed with exit status 2" in result.output
    assert len(invocations) == 1


def test_make_requires_the_expected_artifact_even_on_success(project, monkeypatch):
    def make(self, argv, *, cwd, **kwargs):
        assert cwd == project
        assert argv == [
            "make", "-f", str(project / "Makefile"), "CC=qcc", "CXX=q++",
            "TARGET_ARCH=-Vgcc_ntoaarch64le", "PLATFORM=aarch64le", "QNX_OUTPUT=build/make/aarch64le/hello",
        ]
        return CompletedProcess(argv, 0)

    monkeypatch.setattr(BuildEnvironment, "run_qnx", make)
    result = runner.invoke(app, ["build", "--strategy", "make", "--trust-project"])
    assert result.exit_code == 1
    assert "did not produce the configured executable" in result.output
