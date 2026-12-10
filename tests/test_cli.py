import subprocess
from pathlib import Path

from typer.testing import CliRunner

from qnx_cli.cli import app
from qnx_cli.environment import BuildEnvironment, save_environment

runner = CliRunner()


def test_init_no_overwrite_and_fixture_needs_no_sdp(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "settings"))
    assert runner.invoke(app, ["init", "hello-world"]).exit_code == 0
    source = Path("hello-world/main.c")
    source.write_text("keep me")
    again = runner.invoke(app, ["init", "hello-world"])
    assert again.exit_code == 1
    assert source.read_text() == "keep me"
    monkeypatch.chdir(source.parent)
    build = runner.invoke(app, ["build", "--strategy", "fixture", "--arg", "text=hello"])
    assert build.exit_code == 0, build.output
    assert Path("build/fixture.txt").read_text() == "hello"


def test_compiler_failure_is_nonzero_and_preserves_previous_output(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "settings"))
    assert runner.invoke(app, ["init", "hello-world"]).exit_code == 0
    monkeypatch.chdir("hello-world")
    save_environment(BuildEnvironment(
        backend="native",
        root="/opt/qnx800",
        script="/opt/qnx800/qnxsdp-env.sh",
        guest_architecture="x86_64",
    ))
    monkeypatch.setattr(
        BuildEnvironment, "run_qnx",
        lambda *args, **kwargs: subprocess.CompletedProcess(["qcc"], 1),
    )
    Path("build").mkdir()
    previous = Path("build/hello")
    previous.write_text("previous build")
    build = runner.invoke(app, ["build"])
    assert build.exit_code == 1
    assert "qcc failed for aarch64le" in build.output
    assert previous.read_text() == "previous build"


def test_doctor_reports_missing_setup(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 1
    assert "Run qnx up" in result.output


def test_project_override_is_imported_only_after_cli_approval(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "settings"))
    assert runner.invoke(app, ["init", "hello-world"]).exit_code == 0
    monkeypatch.chdir("hello-world")
    strategy = Path(".qnx/strategies/build/qcc.py")
    strategy.parent.mkdir(parents=True)
    strategy.write_text(
        "from pathlib import Path\n"
        "from qnx_cli import StrategyContext, StrategyResult\n"
        "Path('imported').touch()\n"
        "def run(context: StrategyContext, *, source: Path, output: Path) -> StrategyResult:\n"
        "    artifact = context.project_root / 'custom-output'\n"
        "    artifact.write_text(str(source))\n"
        "    return StrategyResult(True, artifacts=[artifact])\n"
    )
    assert runner.invoke(app, ["strategy", "list"]).exit_code == 0
    assert runner.invoke(app, ["strategy", "inspect", "build", "qcc"]).exit_code == 1
    assert runner.invoke(app, ["build"]).exit_code == 1
    assert not Path("imported").exists()
    assert runner.invoke(app, ["build", "--trust-project"]).exit_code == 0
    assert Path("custom-output").read_text() == "main.c"
