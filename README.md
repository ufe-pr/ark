# QNX CLI

Build a QNX SDP 8.0 C project from macOS through a Linux Lima VM or directly on x86-64 Linux. See the [acceptance contracts](tests/acceptance/README.md) for the current project and CLI behavior.

## Build the demo

From this checkout, with Python 3.11+ and pipx:

```sh
pipx install .
qnx init hello-demo
cd hello-demo
qnx up
qnx doctor
qnx target select qemu
qnx build
file build/hello
```

The output is an x86-64 QNX executable for a compatible QNX OS 8.0 target. `qnx init` scaffolds the project from the [packaged hello-world template](src/qnx_cli/templates/hello-world).

The project declares its SDK and exact Software Center package versions in `qnx.yaml`. Set `packages: {}` when the SDP baseline supplies everything the project needs.

```yaml
build_environment:
  sdp: "8.0"
  packages:
    com.qnx.qnx800.target.qemuvirt: 0.2.1.00087T202507241124L
toolchain:
  architecture: x86_64
```

On macOS, projects share the `qnx-dev` build VM. Set `build_environment.backend.lima.instance` to choose another named instance. Run `qnx up` from the checkout to create or start the VM and reconcile the required packages. `qnx doctor` checks the selected environment and its installed package versions without starting a stopped VM or installing anything. Use `qnx env show` to see the verified SDK path and `qnx down` to stop the selected build VM while preserving its disk.

## Prepare another build environment

Run `qnx up` in a terminal. When an SDP is missing, the wizard sets up the selected build environment, signs in to myQNX, installs QSC if needed, and installs and verifies the baseline. It displays the product name of the SDP 8 entitlement before activating it. A single deployed entitlement is selected automatically. If several match, the wizard asks you which to use. It also prompts for missing credentials or vendor terms. Setup smoke-tests a new SDK and saves its environment record. Subsequent runs check the compiler and reconcile any missing required versions.

If automatic detection misses an existing SDK, use `qnx up --sdp-root` with the absolute SDK directory inside the build environment.

The terminal wizard shows progress spinners, leaves a check mark when each main step succeeds, and uses arrow keys and Enter for choices. Downloading and verifying the installer is shown as a single step. With redirected output or `TERM=dumb`, it uses plain progress lines and numbered choices when terminal input is available. Use `qnx up --verbose` for diagnostic steps or `qnx up --quiet` to hide routine progress. Required prompts, warnings and the final result stay visible. The QNX Software Center installer displays its own license prompt and output.

While the SDK installs, the default terminal display rotates through short QNX facts under an animated “Did you know?” gradient. You can run `qnx init hello-qnx` in a second terminal to scaffold a project while you wait.

On Apple Silicon, have Lima installed first. The wizard creates a Debian 12 VZ guest when it needs a new build environment. The template disables containerd and has an empty mounts list. For manual VM creation, copy and validate [the Debian 12 Lima template](src/qnx_cli/templates/lima.yaml).

```sh
limactl validate lima.yaml
limactl start --name=qnx-dev lima.yaml
limactl shell qnx-dev
```

Automatic compiler runtime setup covers Debian 12 and Ubuntu 22.04 guests with Rosetta. Debian 12 with Rosetta previously compiled QNX code in this workspace. QNX's vendor-supported development hosts are listed in the [SDP 8.0 release notes](https://qnx.com/developers/docs/relnotes8.0/com.qnx.doc.release_notes/topic/sdp8_rn.html).

SDK commands temporarily expose the checkout to Lima at its host path. Commands using the same guest and checkout queue for access. Successful, failed, and interrupted operations release access when they finish. Project strategies that run SDK tools should use `context.require_environment().run_qnx(...)`.

Run `qnx env shell` after `qnx up` to open Bash with the saved SDP environment loaded. With Lima, it starts the saved guest if needed and opens in your guest home directory. On native Linux, it starts in your current directory. Type `exit` to return to your previous shell.

For a fresh install, accept and deploy the SDP 8 entitlement in myQNX. Run `qnx up` and review the installer agreement when prompted. When QSC is missing, the wizard downloads the official Linux installer to `~/Downloads` or reuses the matching verified copy there. Supply an existing installer with `--installer` if it is stored elsewhere:

```sh
qnx up --check-entitlement
qnx up --installer ~/Downloads/qnx-setup-2.0.4-202501021438-linux.run
```

The wizard reuses credentials from `~/.qnx/myqnx_credentials.json` or prompts for them in the terminal. Newly entered credentials are saved after the entitlement check. The store is a plaintext JSON file with mode `0600`. Use `--sign-in` to enter replacement credentials and `--sign-in --no-save-credentials` for a one-time sign-in. `QNX_CREDS_FILE` can select another private file. [Official download and checksums](https://www.qnx.com/download/feature.html?programid=79441), [entitlement setup](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.qnxsdp.quickstart/topic/install_host.html).

Use the QSC GUI or the documented CLI to mirror metadata, synchronize keys and verify that the intended license is available. If synchronization omits it, retrieve the chosen key from the authenticated myQNX License Manager and activate that key with QSC's `-addLicenseKey`. For CLI credentials and keys, use a guest-local `@options_file` with mode 0600 and one argument per line. Delete the file immediately after use. Inspect any key output in your own terminal and keep it out of shared logs. Choose an SDP 8 baseline from the accessible catalog, install it into a new destination, run QSC verification and then point `qnx up --sdp-root` at that installation. The reused guest's installed baseline was `com.qnx.qnx800/8.0.0.00141T202311271501L`. [QSC CLI reference](https://www.qnx.com/developers/docs/qsc/com.qnx.doc.qsc.user_guide/topic/commandline_qsc.html), [QSC installation and activation](https://www.qnx.com/developers/docs/qsc/com.qnx.doc.qsc.inst_larg_org/topic/create_headless_installation_linux_macos.html).

The fresh Ubuntu experiment used `qnx-onboarding`, isolated from `qnx-builder`. For the tested non-commercial entitlement under QSC 2.0.4, synchronization exited 0 and omitted the expected key. Explicit activation made that key appear as active. The fresh install then passed QSC verification and built the demo. QSC 2.0.4 wrote the password to guest diagnostic logs even with a private options file, so treat those logs as sensitive. See the [verified baseline](PLAN.md#verified-baseline) for the live checks.

## Build configuration and strategies

Project commands locate the nearest ancestor containing `qnx.yaml`. The `qcc` strategy builds for `toolchain.architecture` (`aarch64le` or `x86_64`). Set the runtime target's `arch` to the architecture of the QNX system where you plan to deploy. The compiler publishes the executable after validation.

```sh
qnx build --arg 'output="build/my program"'
qnx strategy list
qnx strategy inspect qcc
```

A target or project action can select a built-in strategy, bind a recipe, or list workflow steps. Configuration fragments are applied through `extends`, with `.qnx/config/local.yaml` applied last. Each action replacement supplies its complete declaration. Recipe bindings and explicit `--arg name=value` flags override individual arguments. Values are parsed as YAML. Use YAML quotes inside shell quotes to pass strings that resemble numbers, booleans or null.

A project can define `project:NAME` in `.qnx/strategies/NAME.py`. Its `run(context: StrategyContext, *, ...)` function declares typed keyword-only arguments and returns `StrategyResult`. The CLI trusts project strategies, Makefiles, and CMake scripts by default. Project Python runs on the host with your user permissions.

Set the top-level field `trust_project: false` in `qnx.yaml` or `.qnx/config/local.yaml` to block project strategy imports and Make and CMake execution. Use `--trust-project` to override the setting for one invocation. Strategy and action listings remain available.

### Make and CMake projects

Declare `strategy: make` or `strategy: cmake` on the build action.

Make receives the QNX compiler settings `CC`, `CXX`, `TARGET_ARCH` and `PLATFORM`. Set `make_rule` to the rule name and `output` to the executable path. The Makefile can read the expected path in `QNX_OUTPUT`, which defaults to `build/make/<architecture>/hello`. Set `architecture` on the action when it needs a specific compiler variant. [QNX Make guide](https://www.qnx.com/developers/docs/qnxeverywhere/com.qnx.doc.qpg/topic/port_Make.html).

CMake uses Unix Makefiles with the packaged QNX toolchain. Install CMake in the build environment and place a `CMakeLists.txt` at the project root. The default build directory is `build/cmake/<architecture>`. Set `artifact` to the executable path relative to that directory. [CMake cross-compiling guide](https://cmake.org/cmake/help/latest/manual/cmake-toolchains.7.html#cross-compiling-for-qnx).

## Deploy and run on a target

Add a named connection and declare the actions that use it. The SSH user needs permission to write and execute in the chosen remote directory.

```yaml
targets:
  board:
    arch: aarch64le
    connections:
      runtime: {kind: ssh, host: qnx-board.example, user: developer}
    actions:
      deploy:
        strategy: scp.copy
        args: {connection: runtime, source: build/hello, destination: /tmp/hello}
      run:
        strategy: ssh.exec
        args: {connection: runtime, executable: /tmp/hello}
        forward_args: argv
```

```sh
qnx target select board
qnx action list
qnx deploy
qnx run -- --verbose
```

Use `--target NAME` when an invocation needs a different target, or `--scope project` for actions declared at the project root. `qnx do ACTION` accepts any exact declared action name, including qualified names such as `gateway:deploy`. The `build`, `deploy`, `run`, `dev`, and `clean` shortcuts invoke actions of those names. A `files.clean` action can name planned built-in build outputs in the current scope.

The deploy and run strategies use host OpenSSH with its normal authentication and host-key checks. Set `identity_file` or `known_hosts_file` on the connection to override either file independently. Deploy uses SCP over SFTP, checks the executable architecture against the selected target, and preserves file permissions. Run relays program output and the SSH exit status. [QNX target SSH setup](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.utilities/topic/s/sshd.html).

### QEMU and QNX Hypervisor targets

Generate a headless x86-64 image from an empty directory in the Linux build environment with `mkqnximage --type=qemu --arch=x86_64 --graphics=no --ssh-ident=/path/to/lab-key.pub`. Keep the disk and any companion extent files together. Use the matching SSH account and secure the OpenSSH host-key entry for the endpoint. [QNX image generator reference](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.utilities/topic/m/mkqnximage.html).

```yaml
targets:
  qemu:
    arch: x86_64
    platform: qemu
    connections:
      runtime: {kind: ssh, user: root, session: demo}
    actions:
      boot:
        strategy: qemu.boot
        args: {disk: output/disk-qemu.vmdk, format: vmdk, machine: pc, port: 2222, session: demo}
      logs: {strategy: qemu.logs, args: {session: demo}}
      stop: {strategy: qemu.stop, args: {session: demo}}
```

Declare deploy and run actions using the `runtime` connection. `qnx do boot --target qemu` starts host QEMU, waits for SSH, and records the session. QEMU uses a temporary disk snapshot and a loopback-only port forward. `qnx do logs` reads the serial log, and `qnx do stop` stops that session. You can run these target actions while the build VM is stopped. For debugging through a separately configured `qconn` connection, declare `gdb.qconn` and provide local `symbols` and the target process `pid`. [QEMU invocation reference](https://www.qemu.org/docs/master/system/invocation.html), [QNX debugger example](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.prog/topic/devel_Debug_session.html).

QNX Hypervisor guests need version-matched Hypervisor packages and a supported host. See the [live verification results](PLAN.md#live-verification) for the state of those checks. For IFS file staging, see the [prepared FAT media example](examples/prepared-media/README.md).

## Inspect a project

Inspect targets and the actions they declare without starting a VM, loading a project strategy, or connecting to a target.

```sh
qnx target list
qnx target show qemu
qnx target select qemu
qnx action list
qnx config show --origin
```

Use `--json` on inspection commands for structured output. Warnings are sent to stderr. Use `qnx action list --scope project` to inspect actions declared at the project root. Target selection writes `.qnx/config/local.yaml`.

## Tests

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e . pytest
.venv/bin/python -m pytest -q
```

The [CLI acceptance contracts](tests/acceptance/README.md) describe project-driven setup, diagnostics, temporary checkout access, and host QEMU.

Run the live lifecycle scenario from a terminal with Lima, host QEMU, and a usable myQNX account available:

```sh
.venv/bin/python -m pytest -s tests/acceptance/test_live_lifecycle.py --run-live-acceptance
```

The live tests use isolated Lima inventories and an automated terminal for the vendor agreement prompt. They preserve the VMs for diagnosis and license-aware cleanup.
