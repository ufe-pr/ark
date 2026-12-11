import io
import json
import logging
import stat
from pathlib import Path, PurePosixPath
from subprocess import CompletedProcess, run

import pytest
import typer

from qnx_cli.commands import up as setup_command
from qnx_cli.environment import BuildEnvironment
from qnx_cli.provisioning import myqnx, qsc_runner, software_center
from qnx_cli.provisioning.setup import LimaSelection, MissingSdp
from qnx_cli.provisioning.wizard import Wizard


class Terminal(io.StringIO):
    def isatty(self):
        return True


def test_first_wizard_run_creates_managed_guest_without_prompt(monkeypatch):
    monkeypatch.setattr(setup_command.sys, "stdin", Terminal())
    calls = []

    def ensure(*, instance, sdp_root):
        calls.append(instance)
        if instance is None:
            raise LimaSelection([])
        raise MissingSdp(instance, "aarch64", sdp_root)

    monkeypatch.setattr(setup_command, "ensure_environment", ensure)
    monkeypatch.setattr(setup_command, "create_lima", lambda name: calls.append(f"created {name}"))
    monkeypatch.setattr(setup_command.typer, "confirm", lambda *_a, **_kw: pytest.fail("VM creation asked for confirmation"))
    with pytest.raises(MissingSdp):
        setup_command._start_environment(None, None, Wizard(logging.INFO))
    assert calls == [None, "created qnx-dev", "qnx-dev"]


@pytest.mark.parametrize(("mode", "resume"), [("default", False), ("verbose", False), ("quiet", False), ("default", True)])
def test_up_from_missing_sdk_runs_install_then_smoke_test(monkeypatch, tmp_path, capsys, mode, resume):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(setup_command.sys, "stdin", Terminal())
    missing = MissingSdp("qnx-dev", "aarch64", None)
    environment = BuildEnvironment(
        backend="lima", instance="qnx-dev", root="/home/build/qnx800",
        script="/home/build/qnx800/qnxsdp-env.sh", guest_architecture="aarch64",
    )
    record = []
    qsc_path = "/home/build/qnx/qnxsoftwarecenter/qnxsoftwarecenter_clt"
    license_results = ["active", ""] if resume else ["absent", "", "", "absent", "", "active"]
    stages = iter([*license_results, "com.qnx.qnx800", "", ""])

    def ensure_environment(*, instance, sdp_root):
        if sdp_root is None:
            raise missing
        assert (instance, sdp_root) == ("qnx-dev", "/home/build/qnx800")
        record.append("smoke")
        return environment, "12.2.0"

    installer = tmp_path / "qsc.run"

    def prepare_installer(path, credentials):
        assert path == installer
        assert credentials() == ("user", "password")
        record.append("acquire")
        return installer

    def qsc(instance, path, stage, arguments, **kwargs):
        assert instance == "qnx-dev"
        assert path == qsc_path
        assert kwargs["license_key"] == "synthetic-key"
        record.append(stage)
        return next(stages)

    monkeypatch.setattr(setup_command, "ensure_environment", ensure_environment)
    monkeypatch.setattr(BuildEnvironment, "verify_mount", lambda *_: pytest.fail("up inspected the project mount"))
    monkeypatch.setattr(Wizard, "choose", lambda *_: 0)
    monkeypatch.setattr(setup_command.typer, "confirm", lambda *_a, **_kw: pytest.fail("setup asked for routine confirmation"))
    monkeypatch.setattr(myqnx, "saved_credentials", lambda: ("user", "password"))
    product = "QNX Software Development Platform 8.0 Non-Commercial"
    monkeypatch.setattr(myqnx, "deployed_entitlements", lambda _: [myqnx.LicenseEntry("synthetic-key", product)])
    monkeypatch.setattr(setup_command.typer, "prompt", lambda *_a, **_kw: pytest.fail("a single entitlement asked for selection"))
    monkeypatch.setattr(myqnx, "prepare_installer", prepare_installer)
    monkeypatch.setattr(software_center, "build_home", lambda _: PurePosixPath("/home/build"))
    monkeypatch.setattr(software_center, "check_destination", lambda *_: None)
    monkeypatch.setattr(software_center, "ensure_runtime", lambda *_: record.append("runtime"))
    monkeypatch.setattr(software_center, "find_qsc", lambda _: qsc_path if resume else None)
    monkeypatch.setattr(
        software_center, "install_qsc",
        lambda *_: record.append("QSC installer") or qsc_path,
    )
    monkeypatch.setattr(software_center, "qsc_command", qsc)
    setup_command.up(installer=installer, verbose=mode == "verbose", quiet=mode == "quiet")
    installer_stages = [] if resume else ["acquire", "QSC installer"]
    activation_stages = [] if resume else [
        "license synchronization", "license check after synchronization",
        "activation", "activation verification",
    ]
    assert record == [
        "runtime", *installer_stages, "license check", "metadata mirror", *activation_stages,
        "accessible catalog", "baseline install", "installation verification", "smoke",
    ]
    output = capsys.readouterr()
    assert f"Selected SDP entitlement: {product}" in output.out
    assert output.out.count(product) == 1
    assert ("Installing QNX SDP 8.0." in output.err) == (mode != "quiet")
    assert "✓ Verified QNX SDP 8.0" in output.out
    for milestone in ("Compiler runtime ready", "QNX license active", "QNX SDP 8.0 installed"):
        assert output.err.count(f"✓ {milestone}") == (mode != "quiet")
    for milestone in ("QNX Software Center installer verified", "QNX Software Center installed"):
        assert output.err.count(f"✓ {milestone}") == (mode != "quiet" and not resume)
    assert ("Review the QNX Software Center license agreement" in output.out) == (not resume)
    assert ("DEBUG QSC metadata mirror" in output.err) == (mode == "verbose")
    assert "synthetic-key" not in output.out + output.err
    assert "password" not in output.out + output.err


@pytest.mark.parametrize("path", ["/opt/custom-sdk", "/opt/custom-sdk/qnxsdp-env.sh", "~/sdk/qnxsdp-env.sh"])
def test_up_can_point_to_an_existing_sdk(monkeypatch, capsys, path):
    monkeypatch.setattr(setup_command.sys, "stdin", Terminal())
    monkeypatch.setattr(Wizard, "choose", lambda *_: 1)
    monkeypatch.setattr(setup_command.typer, "prompt", lambda *_: path)
    monkeypatch.setattr(software_center, "build_home", lambda _: PurePosixPath("/home/build"))
    monkeypatch.setattr(myqnx, "saved_credentials", lambda: pytest.fail("existing SDK attempted to sign in"))
    root = "/home/build/sdk" if path.startswith("~/") else "/opt/custom-sdk"

    def ensure(*, instance, sdp_root):
        if sdp_root is None:
            raise MissingSdp("qnx-dev", "aarch64", None)
        assert (instance, sdp_root) == ("qnx-dev", root)
        return BuildEnvironment(
            backend="lima", instance=instance, root=root, script=f"{root}/qnxsdp-env.sh", guest_architecture="aarch64"
        ), "12.2.0"

    monkeypatch.setattr(setup_command, "ensure_environment", ensure)
    setup_command.up()
    assert "✓ Verified QNX SDP 8.0" in capsys.readouterr().out


def test_up_can_retry_after_canceling_the_sdk_path_prompt(monkeypatch, capsys):
    monkeypatch.setattr(setup_command.sys, "stdin", Terminal())
    monkeypatch.setattr(Wizard, "choose", lambda *_: 1)
    monkeypatch.setattr(myqnx, "saved_credentials", lambda: pytest.fail("retry attempted to provision"))

    root = "/opt/custom-sdk"
    detected = []

    def ensure(*, instance, sdp_root):
        detected.append(sdp_root)
        if sdp_root is None:
            raise MissingSdp("qnx-dev", "aarch64", None)
        assert (instance, sdp_root) == ("qnx-dev", root)
        return BuildEnvironment(
            backend="lima", instance=instance, root=root, script=f"{root}/qnxsdp-env.sh", guest_architecture="aarch64"
        ), "12.2.0"

    def cancel(*_):
        raise typer.Abort()

    monkeypatch.setattr(setup_command, "ensure_environment", ensure)
    monkeypatch.setattr(setup_command.typer, "prompt", cancel)
    with pytest.raises(typer.Exit) as captured:
        setup_command.up()
    assert captured.value.exit_code == 130
    assert capsys.readouterr().err.endswith("Canceled.\n")
    assert detected == [None]

    monkeypatch.setattr(setup_command.typer, "prompt", lambda *_: root)
    setup_command.up()
    assert detected == [None, None, root]
    assert "✓ Verified QNX SDP 8.0" in capsys.readouterr().out


def test_vendor_installer_path_messages_are_hidden(tmp_path):
    wrapper = tmp_path / "installer.run"
    wrapper.write_text(
        """bash -c '
echo "Installing QNX Software Center into /tmp/mock-qnx"
echo "User configuration is stored in /tmp/mock-config"
echo -n "Review the license agreement: "
echo "Error: Test failure" >&2
exit 3
'
"""
    )
    result = run(
        ["bash", "-c", software_center._RUN_INSTALLER, "qnx-installer", str(wrapper)],
        capture_output=True, text=True,
    )
    assert result.stdout == "Review the license agreement: "
    assert result.stderr == "Error: Test failure\n"
    assert result.returncode == 3


def test_failed_progress_has_no_completion_mark(capsys):
    with pytest.raises(RuntimeError, match="Install failed"):
        with Wizard(logging.INFO).progress("Installing QNX SDP", done="QNX SDP installed"):
            raise RuntimeError("Install failed")
    assert "✓" not in capsys.readouterr().err


def test_choose_between_differently_named_entitlements(monkeypatch, capsys):
    first = myqnx.LicenseEntry("secret-first", "QNX SDP 8.0 Commercial")
    second = myqnx.LicenseEntry("secret-second", "QNX SDP 8.0 Non-Commercial")
    monkeypatch.setattr(setup_command.typer, "prompt", lambda *_a, **_kw: 2)
    assert setup_command._select_entitlement([first, second], Wizard(logging.INFO)) == second
    output = capsys.readouterr().out
    assert "1. QNX SDP 8.0 Commercial" in output
    assert "2. QNX SDP 8.0 Non-Commercial" in output
    assert "secret-" not in output


def test_entitlement_with_duplicate_name_uses_hidden_key_prompt(monkeypatch, capsys):
    product = "QNX SDP 8.0 Non-Commercial"
    first = myqnx.LicenseEntry("secret-first", product)
    second = myqnx.LicenseEntry("secret-second", product)

    def enter_key(*_args, hide_input):
        assert hide_input
        return second.license_key

    monkeypatch.setattr(setup_command.typer, "prompt", enter_key)
    assert setup_command._select_entitlement([first, second], Wizard(logging.INFO)) == second
    assert "secret-" not in capsys.readouterr().out


def test_qsc_runner_redacts_expanded_options_and_output(monkeypatch, tmp_path, capsys):
    root = tmp_path / ".qnx" / "swupdate"
    root.mkdir(parents=True)
    log = root / "qnxsoftwarecenter-0.log"
    password, key = "test-password", "synthetic-key"
    request = {
        "arguments": [f"-myqnx.password={password}", "-listLicenseKeys"],
        "secrets": [password, key],
        "probe": "license",
        "key": key,
    }
    seen = []

    def fake_qsc(command, **kwargs):
        options = Path(command[1].removeprefix("@"))
        seen.append(options)
        assert stat.S_IMODE(options.stat().st_mode) == 0o600
        log.write_text(options.read_text() + f"{key} Activated\n")
        return CompletedProcess(command, 0, f"{key} Activated\n".encode(), password.encode())

    monkeypatch.setattr(qsc_runner.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(qsc_runner.sys, "stdin", io.StringIO(json.dumps(request)))
    monkeypatch.setattr(qsc_runner.sys, "argv", ["qsc-runner", "/fake/qsc"])
    monkeypatch.setattr(qsc_runner.subprocess, "run", fake_qsc)
    previous_umask = qsc_runner.os.umask(0o022)
    try:
        assert qsc_runner.main() == 0
    finally:
        qsc_runner.os.umask(previous_umask)
    assert capsys.readouterr().out == "active\n"
    assert password not in log.read_text()
    assert key not in log.read_text()
    assert stat.S_IMODE(log.stat().st_mode) == 0o600
    assert len(seen) == 1 and not seen[0].exists()
