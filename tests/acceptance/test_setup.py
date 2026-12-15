"""Exercise installed CLI recovery against a controlled build guest."""

import json
import os
import shlex
import sys
from pathlib import Path

import pytest
from ruamel.yaml import YAML


@pytest.fixture
def sdk_guest(checkout, tmp_path):
    sdk = tmp_path / "qnx800"
    sdk.mkdir()
    (sdk / "qnxsdp-env.sh").touch()
    checkout.env["TEST_SDK_ROOT"] = str(sdk.resolve())
    checkout.env["LIMA_HOME"] = str(tmp_path / "lima")
    checkout.configure(build_environment={
        "backend": {"lima": {"instance": "test-sdk"}}, "sdp": "8.0", "packages": {},
    })
    lima = Path(checkout.env["PATH"].split(os.pathsep)[0]) / "limactl"
    lima.write_text(f"#!{sys.executable}\n" + '''
import base64
import os
import struct
import sys
from pathlib import Path

if sys.argv[1] == "list":
    print('{"name":"test-sdk","status":"Running"}')
    sys.exit(0)

command = sys.argv[sys.argv.index("--") + 1:]
sdk = os.environ["TEST_SDK_ROOT"]
if command[0] == "uname":
    print("Linux aarch64")
elif command[0] == "which":
    print("/usr/bin/" + command[1])
elif "qnx-sdp" in command:
    if command[-1] != sdk:
        sys.exit(3)
    print(sdk)
elif "qnx-wrapper" in command:
    if "-dM" in command:
        if "gcc_ntox86_64" not in command:
            sys.exit(1)
        print("#define __QNX__ 800")
    elif "qnx-smoke" in command:
        if command[-1] != "gcc_ntox86_64":
            sys.exit(1)
        loader = b"/usr/lib/ldqnx-64.so.2\\0"
        elf = bytearray(120)
        elf[:7] = b"\\x7fELF\\x02\\x01\\x01"
        struct.pack_into("<HH", elf, 16, 2, 62)
        struct.pack_into("<Q", elf, 32, 64)
        struct.pack_into("<HH", elf, 54, 56, 1)
        struct.pack_into("<I", elf, 64, 3)
        struct.pack_into("<Q", elf, 72, 120)
        struct.pack_into("<Q", elf, 96, len(loader))
        print(base64.b64encode(elf + loader).decode())
    else:
        print("12.2.0,gcc_ntox86_64")
elif "qnxsoftwarecenter_clt" in command[2]:
    sys.exit(0)
elif "qnxsdp-env.sh" in command[2]:
    print(sdk)
elif command[2] == 'printf "%s" "$HOME"':
    print(Path(sdk).parent)
else:
    sys.exit(99)
''')
    lima.chmod(0o700)
    return sdk.resolve()


def test_up_recovers_a_bad_record_and_uses_an_installed_sdk(checkout, sdk_guest):
    report = checkout.run("env", "show", "--json")
    assert report.returncode == 0, report.stderr
    record = Path(json.loads(report.stdout)["record"])
    record.parent.mkdir(parents=True)
    record.write_text("broken: [")

    invalid = sdk_guest / "missing"
    failed = checkout.run("up", "--sdp-root", str(invalid))
    assert failed.returncode != 0
    assert str(invalid) in failed.stderr and "installed SDK" in failed.stderr
    assert record.read_text() == "broken: ["

    unused_installer = checkout.root / "nonexistent.run"
    result = checkout.run("up", "--sdp-root", str(sdk_guest), "--installer", str(unused_installer))
    assert result.returncode == 0, result.stdout + result.stderr
    selected = YAML(typ="safe").load(record.read_text())
    assert selected["root"] == str(sdk_guest)

    selected.update(root=str(invalid), script=str(invalid / "qnxsdp-env.sh"))
    with record.open("w") as stream:
        YAML(typ="safe").dump(selected, stream)
    rediscovered = checkout.run("up")
    assert rediscovered.returncode == 0, rediscovered.stdout + rediscovered.stderr
    assert YAML(typ="safe").load(record.read_text())["root"] == str(sdk_guest)


def test_existing_sdk_with_pins_routes_supplied_installer_through_verification(checkout, sdk_guest):
    checkout.configure(build_environment={
        "backend": {"lima": {"instance": "test-sdk"}}, "sdp": "8.0", "packages": {"test.package": "1.0"},
    })
    installer = checkout.root / "unverified.run"
    marker = checkout.root / "UNVERIFIED_INSTALLER_EXECUTED"
    installer.write_text("#!/bin/sh\ntouch " + shlex.quote(str(marker)) + "\n")
    installer.chmod(0o700)
    checkout.env.update(https_proxy="http://127.0.0.1:1", no_proxy="")
    result = checkout.up("--sdp-root", str(sdk_guest), "--installer", str(installer), timeout=20)
    assert result.returncode != 0
    assert str(installer) in result.stdout and "checksum" in result.stdout
    assert not marker.exists()


def test_build_checks_package_pins_before_running_sdk_tools(checkout, sdk_guest):
    setup = checkout.run("up", "--sdp-root", str(sdk_guest))
    assert setup.returncode == 0, setup.stdout + setup.stderr
    checkout.configure(build_environment={
        "backend": {"lima": {"instance": "test-sdk"}}, "sdp": "8.0", "packages": {"test.package": "1.0"},
    })
    result = checkout.run("build", "--scope", "project")
    assert result.returncode != 0
    assert "test.package/1.0" in result.stderr and "Run ark up" in result.stderr
    assert not (checkout.root / "build").exists()
