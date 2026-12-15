"""A launched guest stays recoverable while process inspection is unavailable."""

import os
import subprocess
import sys
from pathlib import Path
from threading import Thread


def test_failed_pid_inspection_keeps_a_guest_stoppable(checkout, tmp_path):
    (checkout.root / "disk.img").touch()
    checkout.configure(targets={"qemu": {"arch": "x86_64", "actions": {
        "boot": {"strategy": "qemu.boot", "args": {
            "disk": "disk.img", "format": "raw", "machine": "pc", "port": 2222,
        }},
        "stop": {"strategy": "qemu.stop"},
    }}})
    tools = Path(checkout.env["PATH"].split(os.pathsep)[0])
    identity = tmp_path / "qemu-identity"
    fixture = f"#!{sys.executable}\n" + '''
import os
import sys
from pathlib import Path

program = Path(sys.argv[0]).name
identity = Path(os.environ["TEST_QEMU_IDENTITY"])
pid = int(os.environ["TEST_QEMU_PID"])
if program == "qemu-img":
    print('{"format":"raw","virtual-size":1048576}')
elif program == "qemu-system-x86_64":
    identity.write_text(sys.argv[sys.argv.index("-name") + 1])
    Path(sys.argv[sys.argv.index("-pidfile") + 1]).write_text(str(pid))
elif not identity.exists():
    print("ark")
elif os.environ.get("TEST_QEMU_PS_ERROR"):
    sys.exit(97)
else:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        sys.exit(1)
    command = "qemu-system-x86_64 -name " + identity.read_text()
    print(f"{pid} {command}" if "-A" in sys.argv else command)
'''
    for program in ("qemu-img", "qemu-system-x86_64", "ps"):
        executable = tools / program
        executable.write_text(fixture)
        executable.chmod(0o700)

    with subprocess.Popen(["sleep", "60"]) as guest:
        reaper = Thread(target=guest.wait, daemon=True)
        reaper.start()
        checkout.env.update(TEST_QEMU_IDENTITY=str(identity), TEST_QEMU_PID=str(guest.pid), TEST_QEMU_PS_ERROR="1")
        state = checkout.root / ".qnx/state/qemu/qemu/default"
        record = state / "session.json"
        try:
            failed = checkout.run("do", "boot")
            assert failed.returncode != 0 and "Could not inspect process" in failed.stderr
            assert record.is_file()
            failed_stop = checkout.run("do", "stop")
            assert failed_stop.returncode != 0 and record.is_file()
            assert guest.poll() is None

            (state / "qemu.pid").unlink()
            checkout.env.pop("TEST_QEMU_PS_ERROR")
            stopped = checkout.run("do", "stop")
            assert stopped.returncode == 0, stopped.stdout + stopped.stderr
            assert guest.wait(timeout=5) != 0
            assert not record.exists()
        finally:
            if guest.poll() is None:
                guest.terminate()
            reaper.join(timeout=5)
