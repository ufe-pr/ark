"""Run the installed CLI as a user would, with isolated settings."""

import os
import errno
import pty
import select
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import pytest
from ruamel.yaml import YAML


@dataclass
class Checkout:
    root: Path
    executable: Path
    env: dict[str, str]

    def run(self, *arguments: str, cwd: Path | None = None, timeout: int = 20):
        return subprocess.run(
            [str(self.executable), *arguments],
            cwd=cwd or self.root,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

    def up(self, *arguments: str, timeout: int = 3600, interrupt_when=None):
        """Drive setup through a terminal using the test operator's standing acceptance."""
        master, slave = pty.openpty()
        command = [str(self.executable), "up", *arguments]
        output = bytearray()
        pending = b""
        # Respond to the known vendor prompts, so the opt-in test needs no operator.
        responses = (
            (b"Press RETURN to continue", b"\n"),
            (b"[press q to scroll to the bottom of this agreement]", b"q"),
            (b"Please type y to accept, n otherwise:", b"y\n"),
            (b"Enter a number:", b"1\n"),
        )
        deadline = time.monotonic() + timeout
        next_observation = 0.0
        interrupted = False
        try:
            with subprocess.Popen(
                command, cwd=self.root, env=self.env, stdin=slave, stdout=slave, stderr=slave,
                start_new_session=True,
            ) as child:
                os.close(slave)
                slave = None
                try:
                    while True:
                        if time.monotonic() > deadline:
                            raise subprocess.TimeoutExpired(command, timeout)
                        if interrupt_when is not None and not interrupted and time.monotonic() >= next_observation:
                            next_observation = time.monotonic() + 1
                            if interrupt_when():
                                os.killpg(child.pid, signal.SIGINT)
                                interrupted = True
                        if select.select([master], [], [], 0.1)[0]:
                            try:
                                chunk = os.read(master, 65536)
                            except OSError as error:
                                if error.errno != errno.EIO:
                                    raise
                                break
                            if not chunk:
                                break
                            output.extend(chunk)
                            sys.stdout.write(chunk.decode(errors="replace"))
                            sys.stdout.flush()
                            pending += chunk
                            while True:
                                matches = [(pending.find(prompt), prompt, reply) for prompt, reply in responses
                                           if prompt in pending]
                                if not matches:
                                    pending = pending[-4096:]
                                    break
                                offset, prompt, reply = min(matches, key=lambda match: match[0])
                                os.write(master, reply)
                                pending = pending[offset + len(prompt):]
                        elif child.poll() is not None:
                            break
                    code = child.wait(timeout=10)
                finally:
                    if child.poll() is None:
                        os.killpg(child.pid, signal.SIGKILL)
                        child.wait(timeout=10)
        finally:
            os.close(master)
            if slave is not None:
                os.close(slave)
        return subprocess.CompletedProcess(command, code, output.decode(errors="replace"), "")

    def configure(self, **changes):
        yaml = YAML()
        path = self.root / "arkcfg.yaml"
        data = yaml.load(path.read_text())
        data.update(changes)
        with path.open("w") as stream:
            yaml.dump(data, stream)

    def files(self):
        return {
            str(path.relative_to(self.root)): (path.read_bytes(), path.stat().st_mode, path.stat().st_mtime_ns)
            for path in self.root.rglob("*")
            if path.is_file()
        }


@pytest.fixture
def checkout(tmp_path):
    root = tmp_path / "project with spaces"
    root.mkdir()
    settings = tmp_path / "settings"
    env = {
        **os.environ,
        "XDG_CONFIG_HOME": str(settings),
        "QNX_CREDS_FILE": str(tmp_path / "absent-credentials.json"),
        "TERM": "dumb",
        "NO_COLOR": "1",
    }
    # Fail at an external boundary if a supposedly local command tries to provision.
    blocked_tools = tmp_path / "external-tools"
    blocked_tools.mkdir()
    for name in ("limactl", "ssh", "scp", "qemu-img", "qemu-system-x86_64"):
        command = blocked_tools / name
        command.write_text(
            "#!/bin/sh\nprintf '%s\\n' \"$0\" >> \"$ARK_ACCEPTANCE_EXTERNAL_CALLS\"\nexit 97\n"
        )
        command.chmod(0o700)
    env["ARK_ACCEPTANCE_EXTERNAL_CALLS"] = str(tmp_path / "external-calls")
    env["PATH"] = f"{blocked_tools}{os.pathsep}{env['PATH']}"
    executable = Path(os.environ.get("ARK_ACCEPTANCE_CLI", Path(sys.executable).parent / "ark")).resolve()
    assert executable.is_file(), "Install the CLI wheel and set ARK_ACCEPTANCE_CLI to its ark executable."
    project = Checkout(root, executable, env)
    (root / "arkcfg.yaml").write_text(
        'version: 2\nproject: {name: acceptance}\n'
        'build_environment:\n  sdp: "8.0"\n  packages: {}\n'
        'toolchain: {architecture: x86_64}\n'
        'actions:\n  build: {strategy: qcc, args: {source: main.c, output: build/hello}}\n'
        'targets:\n  board:\n    arch: x86_64\n'
        '    connections:\n      runtime: {kind: ssh, host: example.invalid, user: qnx}\n'
        '    actions:\n'
        '      run: {strategy: ssh.exec, args: {connection: runtime, executable: /tmp/hello}, forward_args: argv}\n'
    )
    (root / "main.c").write_text('#include <stdio.h>\nint main(void) { puts("Hello from QNX!"); return 0; }\n')
    return project


def pytest_addoption(parser):
    parser.addoption(
        "--run-live-acceptance", action="store_true",
        help="Provision a disposable VM and run the CLI acceptance flow against QNX.",
    )


def pytest_collection_modifyitems(config, items):
    if config.getoption("--run-live-acceptance"):
        return
    for item in items:
        if "live_acceptance" in item.keywords:
            item.add_marker(pytest.mark.skip(reason="Run with --run-live-acceptance -s to use real QNX systems."))
