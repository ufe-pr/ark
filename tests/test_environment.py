import subprocess

import pytest

from qnx_cli.environment import BuildEnvironment, read_environment, save_environment


@pytest.fixture
def lima():
    return BuildEnvironment(
        backend="lima",
        instance="qnx-builder",
        root="/mnt/sdk root",
        script="/mnt/sdk root/qnxsdp-env.sh",
        guest_architecture="aarch64",
    )


def test_native_argument_array_and_working_directory(monkeypatch, tmp_path):
    environment = BuildEnvironment(
        backend="native",
        root="/opt/qnx800",
        script="/opt/qnx800/qnxsdp-env.sh",
        guest_architecture="x86_64",
    )

    def native(command, **kwargs):
        assert command == ["echo", "$(literal)"]
        assert kwargs["cwd"] == tmp_path
        assert not kwargs["capture_output"]
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", native)
    assert environment.run(["echo", "$(literal)"], cwd=tmp_path).returncode == 0


def test_lima_preserves_qnx_argument_boundaries(monkeypatch, tmp_path, lima):
    project = tmp_path / "project with spaces"

    def remote(command, **kwargs):
        assert command[:7] == ["limactl", "shell", "--workdir", str(project), "qnx-builder", "--", "bash"]
        assert 'source "$script"' in command[8]
        assert command[9:] == [
            "qnx-wrapper", lima.script, lima.root, "qcc", "source with spaces.c", "-o", "literal;$name",
        ]
        assert kwargs["cwd"] is None
        assert kwargs["capture_output"]
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", remote)
    assert lima.run_qnx(["qcc", "source with spaces.c", "-o", "literal;$name"], cwd=project, capture=True).returncode == 0


def test_record_round_trip(monkeypatch, tmp_path, lima):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert read_environment() is None
    save_environment(lima)
    assert read_environment() == lima
    assert (tmp_path / "qnx" / "environment.yaml").stat().st_mode & 0o777 == 0o600
