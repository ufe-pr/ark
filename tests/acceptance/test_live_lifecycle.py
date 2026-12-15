"""Exercise the complete user journey with a real SDK and host QEMU."""

import json
import os
import signal
import shutil
import shlex
import subprocess
import tempfile
import time
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest
from ruamel.yaml import YAML


pytestmark = pytest.mark.live_acceptance


def machine(checkout, instance, *arguments):
    """Observe the guest independently of the CLI's environment implementation."""
    return subprocess.run(
        ["limactl", "shell", instance, "--", *arguments],
        capture_output=True, text=True, timeout=30, check=False, env=checkout.env,
    )


def vm_inventory(checkout):
    result = subprocess.run(
        ["limactl", "list", "--json"], capture_output=True, text=True, timeout=20, check=True, env=checkout.env,
    )
    return {item["name"]: item for item in (json.loads(row) for row in result.stdout.splitlines() if row.strip())}


def prepare_live(checkout):
    checkout.env["PATH"] = os.environ["PATH"]
    checkout.env.pop("QNX_CREDS_FILE")
    if os.environ.get("QNX_CREDS_FILE"):
        checkout.env["QNX_CREDS_FILE"] = os.environ["QNX_CREDS_FILE"]
    # Isolate the test's VM inventory without changing how ark selects the shared default.
    # Lima's SSH sockets require a short path even when pytest's checkout path is long.
    checkout.env["LIMA_HOME"] = tempfile.mkdtemp(prefix="qnx-a-", dir="/tmp")
    print(f"Acceptance Lima inventory: {checkout.env['LIMA_HOME']}", flush=True)


def require_success(result):
    assert result.returncode == 0, result.stdout + result.stderr


def test_checkout_to_build_to_host_qemu_and_repeatable_setup(checkout):
    """Only ark commands create, start, mount, provision and stop resources."""
    prepare_live(checkout)
    instance = "qnx-acceptance-" + uuid4().hex[:10]
    assert instance not in vm_inventory(checkout)
    checkout.configure(build_environment={
        "backend": {"lima": {"instance": instance}}, "sdp": "8.0",
        "packages": {"com.qnx.qnx800.target.qemuvirt": "0.2.1.00087T202507241124L"},
    })
    guest_source = str(checkout.root / "main.c")
    print(f"Disposable acceptance VM: {instance}\nCheckout: {checkout.root}", flush=True)

    # Doctor inspects an absent machine without creating it.
    before = checkout.files()
    diagnostic = checkout.run("doctor")
    assert diagnostic.returncode != 0
    assert instance not in vm_inventory(checkout)
    assert checkout.files() == before

    interrupted = checkout.up(timeout=180, interrupt_when=lambda: instance in vm_inventory(checkout))
    assert instance in vm_inventory(checkout), "Up did not create the declared VM before cancellation."
    assert interrupted.returncode == 130
    incomplete = checkout.run("doctor")
    assert incomplete.returncode != 0, "Canceled setup must not be reported as a ready SDK."
    print("Interrupted initial setup. Retrying ark up in the same checkout.", flush=True)
    require_success(checkout.up())
    assert vm_inventory(checkout)[instance]["status"] == "Running"
    original_disk = vm_inventory(checkout)[instance]["dir"]

    exercise_custom_vm(checkout, instance, guest_source, original_disk)


def exercise_custom_vm(checkout, instance, guest_source, original_disk):
    # Verify the declared requirement using the vendor's inventory, independent of ark output.
    inventory_script = (
        'qsc="$HOME/qnx/qnxsoftwarecenter/qnxsoftwarecenter_clt"; '
        '"$qsc" -destination "$HOME/qnx800" -offline -listInstalled'
    )
    packages = machine(checkout, instance, "sh", "-c", inventory_script)
    require_success(packages)
    package = "com.qnx.qnx800.target.qemuvirt/0.2.1.00087T202507241124L"
    assert package in packages.stdout
    require_success(checkout.run("doctor"))
    package_stat = 'stat -c "%i:%Y:%Z" "$HOME/qnx800/target/qnx/aarch64le/boot/sys/startup-qemu-virt"'
    before_recheck = machine(checkout, instance, "sh", "-c", package_stat)
    require_success(before_recheck)
    second_up = checkout.up(timeout=180)
    require_success(second_up)
    after_recheck = machine(checkout, instance, "sh", "-c", package_stat)
    require_success(after_recheck)
    assert before_recheck.stdout == after_recheck.stdout
    assert vm_inventory(checkout)[instance]["dir"] == original_disk
    assert machine(checkout, instance, "test", "-e", guest_source).returncode != 0

    # A changed specification is diagnosed before up reconciles it.
    checkout.configure(build_environment={
        "backend": {"lima": {"instance": instance}}, "sdp": "8.0",
        "packages": {
            "com.qnx.qnx800.target.qemuvirt": "0.2.1.00087T202507241124L",
            "com.qnx.qnx800.target.hypervisor.core": "3.6.0.00802T202608071638L",
        },
    })
    required_core = "com.qnx.qnx800.target.hypervisor.core/3.6.0.00802T202608071638L"
    before_doctor = machine(checkout, instance, "sh", "-c", inventory_script)
    require_success(before_doctor)
    assert required_core not in before_doctor.stdout
    diagnostic = checkout.run("doctor")
    assert diagnostic.returncode != 0
    assert "com.qnx.qnx800.target.hypervisor.core" in diagnostic.stdout + diagnostic.stderr
    after_doctor = machine(checkout, instance, "sh", "-c", inventory_script)
    require_success(after_doctor)
    assert after_doctor.stdout == before_doctor.stdout
    require_success(checkout.up(timeout=600))
    reconciled = machine(checkout, instance, "sh", "-c", inventory_script)
    require_success(reconciled)
    assert required_core in reconciled.stdout
    require_success(checkout.run("doctor"))

    # A version that cannot be installed produces a recoverable setup failure.
    valid_build_spec = YAML().load((checkout.root / "arkcfg.yaml").read_text())["build_environment"]
    impossible_spec = dict(valid_build_spec)
    impossible_spec["packages"] = {"com.qnx.qnx800.target.qemuvirt": "999.0.0"}
    checkout.configure(build_environment=impossible_spec)
    mismatch = checkout.run("doctor")
    assert mismatch.returncode != 0
    assert "999.0.0" in mismatch.stdout + mismatch.stderr
    unavailable = checkout.up(timeout=180)
    assert unavailable.returncode != 0
    assert vm_inventory(checkout)[instance]["dir"] == original_disk
    inventory_after_failure = machine(checkout, instance, "sh", "-c", inventory_script)
    require_success(inventory_after_failure)
    assert package in inventory_after_failure.stdout and required_core in inventory_after_failure.stdout
    checkout.configure(build_environment=valid_build_spec)
    require_success(checkout.up(timeout=180))
    require_success(checkout.run("doctor"))

    # A second checkout has independent requirements and shares no implicit SDK selection.
    sibling_root = checkout.root.parent / "other checkout"
    sibling_root.mkdir()
    sibling = type(checkout)(sibling_root, checkout.executable, dict(checkout.env))
    sibling_instance = instance + "-other"
    sibling_yaml = (checkout.root / "arkcfg.yaml").read_text().replace(instance, sibling_instance)
    (sibling_root / "arkcfg.yaml").write_text(sibling_yaml)
    before_settings = {
        str(path): path.read_bytes() for path in Path(checkout.env["XDG_CONFIG_HOME"]).rglob("*") if path.is_file()
    }
    assert sibling.run("doctor").returncode != 0
    assert sibling_instance not in vm_inventory(checkout)
    assert before_settings == {
        str(path): path.read_bytes() for path in Path(checkout.env["XDG_CONFIG_HOME"]).rglob("*") if path.is_file()
    }
    require_success(checkout.run("doctor"))

    # Each build gets temporary access, including from nested directories.
    nested = checkout.root / "src"
    nested.mkdir()
    for _ in range(2):
        require_success(checkout.run("build", "--scope", "project", cwd=nested, timeout=120))
        assert (checkout.root / "build/hello").is_file()
        binary = (checkout.root / "build/hello").read_bytes()
        assert binary[:7] == b"\x7fELF\x02\x01\x01"
        assert int.from_bytes(binary[18:20], "little") == 62
        assert b"/usr/lib/ldqnx-64.so.2\0" in binary
        assert machine(checkout, instance, "test", "-e", guest_source).returncode != 0

    # Concurrent commands retain access until every active build finishes.
    (checkout.root / "parallel.c").write_text("int main(void) {return 0;}\n")
    arguments = [str(checkout.executable), "build", "--scope", "project", "--arg", "source=parallel.c"]
    children = [
        subprocess.Popen([*arguments, "--arg", f"output=build/parallel-{number}"],
                         cwd=checkout.root, env=checkout.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        for number in range(2)
    ]
    try:
        for number, child in enumerate(children):
            stdout, stderr = child.communicate(timeout=120)
            assert child.returncode == 0, stdout + stderr
            assert (checkout.root / f"build/parallel-{number}").is_file()
        assert machine(checkout, instance, "test", "-e", guest_source).returncode != 0
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
                child.communicate(timeout=10)

    # Failed builds preserve the last artifact and release checkout access.
    original = (checkout.root / "build/hello").read_bytes()
    (checkout.root / "main.c").write_text("#error deliberate acceptance failure\n")
    failed = checkout.run("build", "--scope", "project", timeout=120)
    assert failed.returncode != 0
    assert (checkout.root / "build/hello").read_bytes() == original
    assert machine(checkout, instance, "test", "-e", guest_source).returncode != 0

    # A long-running Make rule signals readiness for an actual SIGINT check.
    (checkout.root / "Makefile").write_text(
        'wait:\n\techo $$$$ > cancel.pid; exec sleep 120\n.PHONY: wait\n'
    )
    checkout.configure(actions={
        "build": {"strategy": "make", "args": {
            "makefile": "Makefile", "make_rule": "wait", "output": "build/wait",
        }},
    })
    with subprocess.Popen(
        [str(checkout.executable), "build", "--scope", "project"],
        cwd=checkout.root, env=checkout.env, start_new_session=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    ) as child:
        try:
            deadline = time.monotonic() + 30
            while not (checkout.root / "cancel.pid").exists() and child.poll() is None and time.monotonic() < deadline:
                time.sleep(0.1)
            assert (checkout.root / "cancel.pid").is_file(), "The guest build did not start."
            pid = (checkout.root / "cancel.pid").read_text().strip()
            os.killpg(child.pid, signal.SIGINT)
            stdout, stderr = child.communicate(timeout=15)
            assert child.returncode == 130, stdout + stderr
            running = machine(checkout, instance, "ps", "-p", pid, "-o", "stat=,args=")
            assert "sleep 120" not in running.stdout or running.stdout.strip().startswith("Z")
            assert machine(checkout, instance, "test", "-e", guest_source).returncode != 0
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGKILL)
                child.communicate(timeout=10)

    exercise_hello_world(checkout, instance)
    exercise_target(checkout, instance)


def exercise_hello_world(checkout, instance):
    """Run the packaged scaffold on the already provisioned disposable build VM."""
    demo = replace(checkout, root=checkout.root / "hello-demo")
    require_success(checkout.run("init", str(demo.root)))
    port = int(os.environ.get("ARK_ACCEPTANCE_SSH_PORT", "32289"))
    config = YAML().load((demo.root / "arkcfg.yaml").read_text())
    config["build_environment"]["backend"] = {"lima": {"instance": instance}}
    config["targets"]["qemu"]["actions"]["boot"]["args"]["port"] = port
    demo.configure(**config)
    require_success(demo.run("build", timeout=180))
    key = demo.root / "build/qemu-key"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True, timeout=20)
    require_success(demo.run("do", "image", timeout=360))
    require_success(demo.run("down", timeout=60))
    try:
        require_success(demo.run("do", "boot", timeout=120))
        scanned = subprocess.run(
            ["ssh-keyscan", "-T", "10", "-t", "ed25519", "-p", str(port), "127.0.0.1"],
            capture_output=True, text=True, check=True, timeout=20,
        )
        (demo.root / "build/qemu-known-hosts").write_text(scanned.stdout)
        require_success(demo.run("deploy", timeout=60))
        result = demo.run("run")
        require_success(result)
        assert "Hello from QNX!" in result.stdout
        assert vm_inventory(checkout)[instance]["status"] == "Stopped"
    finally:
        require_success(demo.run("do", "stop", timeout=30))
    require_success(checkout.up(timeout=180))


def exercise_target(checkout, instance):
    # The target boots on the host, with the build VM stopped.
    # Its image is produced by an explicitly declared SDK-side project action.
    strategies = checkout.root / ".qnx/strategies"
    strategies.mkdir(parents=True, exist_ok=True)
    (strategies / "image.py").write_text(
        'from ark import StrategyContext, StrategyResult\n'
        'def run(context: StrategyContext, *, public_key: str) -> StrategyResult:\n'
        '    folder = context.project_root / "image"\n'
        '    folder.mkdir(exist_ok=True)\n'
        '    result = context.require_environment().run_qnx(\n'
        '        ["mkqnximage", "--type=qemu", "--arch=x86_64", "--graphics=no",\n'
        '         "--ssh-ident=../" + public_key], cwd=folder)\n'
        '    return StrategyResult(result.returncode == 0)\n'
    )
    key = checkout.root / "demo-key"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
    checkout.configure(actions={
        "image": {"strategy": "project:image", "args": {"public_key": key.name + ".pub"}},
    })
    require_success(checkout.run("do", "image", "--scope", "project", timeout=180))
    require_success(checkout.run("down", timeout=60))
    assert vm_inventory(checkout)[instance]["status"] == "Stopped"

    # The chosen host port can be overridden for the live test machine.
    port = int(os.environ.get("ARK_ACCEPTANCE_SSH_PORT", "32289"))
    checkout.configure(targets={"qemu": {
        "arch": "x86_64",
        "connections": {"runtime": {"kind": "ssh", "session": "test", "user": "root"}},
        "actions": {
            "boot": {"strategy": "qemu.boot", "args": {
                "disk": "image/output/disk-qemu.vmdk", "format": "vmdk", "machine": "pc",
                "port": port, "session": "test",
            }},
            "logs": {"strategy": "qemu.logs", "args": {"session": "test"}},
            "stop": {"strategy": "qemu.stop", "args": {"session": "test"}},
        },
    }})
    try:
        require_success(checkout.run("do", "boot", "--target", "qemu", timeout=90))
        assert vm_inventory(checkout)[instance]["status"] == "Stopped"
        host_processes = subprocess.run(
            ["ps", "-axo", "command="], capture_output=True, text=True, check=True,
        ).stdout
        assert any("qemu-system-x86_64" in line and str(checkout.root) in line
                   for line in host_processes.splitlines())
        logs = checkout.run("do", "logs", "--target", "qemu")
        require_success(logs)
        assert "QNX" in logs.stdout

        # Use the published example with this test's QEMU lifecycle and SSH settings.
        specification = YAML().load((checkout.root / "arkcfg.yaml").read_text())
        build_spec = specification["build_environment"]
        test_target = specification["targets"]["qemu"]
        example = Path(__file__).resolve().parents[2] / "examples" / "rover"
        shutil.copyfile(example / "arkcfg.yaml", checkout.root / "arkcfg.yaml")
        for directory in (".qnx/strategies", "services"):
            shutil.copytree(
                example / directory, checkout.root / directory, dirs_exist_ok=True,
                ignore=shutil.ignore_patterns(".DS_Store", "__pycache__", "build"),
            )
        services = YAML().load((checkout.root / "arkcfg.yaml").read_text())
        services["build_environment"] = build_spec
        rover_target = services["targets"]["qemu"]
        actions = rover_target["actions"]
        actions.update(test_target["actions"])
        steps = actions["dev"]["steps"]
        # Stage an extra release to prove that activation follows the named output.
        stage = next(
            index for index, step in enumerate(steps)
            if isinstance(step, dict) and step.get("action") == "stage"
        )
        steps.insert(stage, {"action": "stage", "id": "previous"})
        known_hosts = checkout.root / "known_hosts"
        scanned = subprocess.run(
            ["ssh-keyscan", "-t", "ed25519", "-T", "10", "-p", str(port), "127.0.0.1"],
            capture_output=True, text=True, timeout=15, check=True,
        )
        assert scanned.stdout.strip()
        known_hosts.write_text(scanned.stdout)
        authentication = ["-i", str(key), "-o", f'UserKnownHostsFile="{known_hosts}"',
                          "-o", "StrictHostKeyChecking=yes", "-o", "BatchMode=yes"]
        host_ssh = ["ssh", *authentication, "-p", str(port), "root@127.0.0.1"]
        rover_target["connections"]["runtime"] = {
            **test_target["connections"]["runtime"],
            "identity_file": str(key), "known_hosts_file": str(known_hosts),
        }
        checkout.configure(**services)
        require_success(checkout.up(timeout=180))

        def events(result):
            require_success(result)
            return [json.loads(row) for row in result.stdout.splitlines() if row.startswith('{"event":')]

        def health():
            return events(checkout.run("do", "health", "--target", "qemu"))[0]

        initial = events(checkout.run("dev", "--target", "qemu", timeout=180))
        releases = [event["release"] for event in initial if event["event"] == "staged"]
        assert len(releases) == 2 and releases[0] != releases[1]
        ready = next(event for event in initial if event["event"] == "ready")
        serving = next(event for event in initial if event["event"] == "serving")
        assert initial.index(ready) < initial.index(serving)
        assert ready["release"] == serving["release"] == releases[1]
        assert serving["revision"] == "v1" and serving["sample"] > 0
        require_success(checkout.run("down", timeout=60))
        first = health()
        time.sleep(2)
        second = health()
        assert second["release"] == first["release"] and second["sample"] > first["sample"]
        assert vm_inventory(checkout)[instance]["status"] == "Stopped"

        # Built-in deploy and run work with an existing artifact while the SDK VM is off.
        require_success(checkout.run("do", "gateway:deploy", "--target", "qemu"))
        launched = checkout.run("do", "gateway:run", "--target", "qemu", "--", "--check",
                                f"/tmp/ark-rover/{releases[1]}")
        require_success(launched)
        assert f"v1 {releases[1]}" in launched.stdout
        assert checkout.run("do", "gateway:run", "--target", "qemu", "--", "--exit23").returncode == 23
        received = checkout.root / "received-gateway"
        copied_back = subprocess.run(
            ["scp", *authentication, "-P", str(port),
             "root@127.0.0.1:/tmp/gateway copy", str(received)],
            capture_output=True, text=True, timeout=30,
        )
        require_success(copied_back)
        assert received.read_bytes() == (checkout.root / "services/gateway/build/gateway").read_bytes()
        executable_mode = subprocess.run(
            [*host_ssh, 'test -x "/tmp/gateway copy" && ls -l "/tmp/gateway copy"'],
            capture_output=True, text=True, timeout=15,
        )
        require_success(executable_mode)
        assert vm_inventory(checkout)[instance]["status"] == "Stopped"

        # Build and deploy a changed gateway, then prove old processes have retired.
        source = checkout.root / "services/gateway/main.c"
        source.write_text(source.read_text().replace('#define REVISION "v1"', '#define REVISION "v2"'))
        require_success(checkout.up(timeout=180))
        updated = events(checkout.run("dev", "--target", "qemu", timeout=180))
        latest = next(event for event in updated if event["event"] == "serving")
        assert latest["revision"] == "v2" and latest["release"] != releases[1]
        retired = f"/tmp/ark-rover/{releases[1]}"
        for service in ("telemetry", "gateway"):
            retired_status = subprocess.run(
                [*host_ssh, f'kill -0 "$(cat {shlex.quote(retired + "/" + service + ".pid")})" 2>/dev/null || exit 0; exit 1'],
                capture_output=True, text=True, timeout=15,
            )
            assert retired_status.returncode == 0, f"The previous {service} process is still active."

        # A release that fails readiness leaves the previous healthy system serving.
        telemetry_source = checkout.root / "services/telemetry/main.c"
        healthy_source = telemetry_source.read_text()
        telemetry_source.write_text("int main(void) {return 42;}\n")
        failure = checkout.run("dev", "--target", "qemu", timeout=180)
        assert failure.returncode != 0
        healthy = health()
        assert healthy["release"] == latest["release"] and healthy["revision"] == "v2"
        telemetry_source.write_text(healthy_source)
        retry = events(checkout.run("dev", "--target", "qemu", timeout=180))
        assert next(event for event in retry if event["event"] == "serving")["revision"] == "v2"
        require_success(checkout.run("down", timeout=60))
        assert health()["revision"] == "v2"
        assert vm_inventory(checkout)[instance]["status"] == "Stopped"
    finally:
        stopped = checkout.run("do", "stop", "--target", "qemu", timeout=30)
        require_success(stopped)

    # Inspection reports a stopped environment without starting it.
    before = checkout.files()
    stopped_doctor = checkout.run("doctor")
    assert stopped_doctor.returncode != 0
    assert vm_inventory(checkout)[instance]["status"] == "Stopped"
    assert checkout.files() == before
    print(f"Preserved stopped acceptance VM for inspection: {instance}", flush=True)


def test_projects_share_the_default_build_vm_unless_they_request_an_instance(checkout):
    prepare_live(checkout)
    assert vm_inventory(checkout) == {}
    # Omission of backend.lima.instance requests the developer's shared default environment.
    checkout.configure(build_environment={"sdp": "8.0", "packages": {}})
    require_success(checkout.run("config", "show", "--json"))
    require_success(checkout.up())
    first_environment = checkout.run("env", "show", "--json")
    require_success(first_environment)
    shared = json.loads(first_environment.stdout)["environment"]["instance"]
    assert set(vm_inventory(checkout)) == {shared}
    original_disk = vm_inventory(checkout)[shared]["dir"]

    second_root = checkout.root.parent / "second default project"
    second_root.mkdir()
    (second_root / "arkcfg.yaml").write_bytes((checkout.root / "arkcfg.yaml").read_bytes())
    (second_root / "main.c").write_bytes((checkout.root / "main.c").read_bytes())
    second = type(checkout)(second_root, checkout.executable, dict(checkout.env))
    second.configure(build_environment={"sdp": "8.0", "packages": {
        "com.qnx.qnx800.target.qemuvirt": "0.2.1.00087T202507241124L",
    }})
    require_success(second.up(timeout=600))
    selected = second.run("env", "show", "--json")
    require_success(selected)
    assert json.loads(selected.stdout)["environment"]["instance"] == shared
    assert set(vm_inventory(checkout)) == {shared}
    assert vm_inventory(checkout)[shared]["dir"] == original_disk
    for project in (checkout, second):
        require_success(project.run("doctor"))
        require_success(project.run("build", "--scope", "project", timeout=120))
        assert (project.root / "build/hello").is_file()
        assert machine(project, shared, "test", "-e", str(project.root / "main.c")).returncode != 0
    require_success(second.run("down", timeout=60))
    assert vm_inventory(checkout)[shared]["status"] == "Stopped"
    assert checkout.run("doctor").returncode != 0
    print(f"Shared default VM preserved for inspection: {shared}", flush=True)
