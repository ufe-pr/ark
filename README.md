# QNX CLI

Build a QNX SDP 8.0 C project from macOS through an existing Linux Lima VM or directly on x86-64 Linux. The verified setup uses Debian 12 and Ubuntu 22.04 guests on Apple Silicon. See [STATUS.md](STATUS.md) for the exact host, guest, and compiler evidence.

## Build the demo

From this checkout, with Python 3.11+ and pipx:

```sh
pipx install .
qnx up
qnx init hello-demo
cd hello-demo
qnx build
file build/hello
```

The output is an AArch64 QNX executable for a compatible QNX OS 8.0 target. `qnx init` scaffolds the project from the [packaged hello-world template](src/qnx_cli/templates/hello-world).

Setup can run from any directory. On a Lima-backed setup, give the build guest access to the projects you want to build using the mount instructions below. You can select an existing build environment explicitly:

```sh
qnx up --instance qnx-dev
qnx doctor
```

`qnx up` checks the compiler version and runs a real smoke build in temporary storage inside the build environment. It stores the verified environment at `~/.config/qnx/environment.yaml` or under `$XDG_CONFIG_HOME`. `--sdp-root` is a path inside the build environment. On native x86-64 Linux, omit `--instance`. On Lima, the build user must be able to read and execute the guest SDK and use the license from its guest home directory. On a stopped instance, `up` asks Lima to start it. Guest process cancellation still needs testing.

## Prepare another build environment

Run `qnx up` in a terminal. With a working SDP it proceeds directly to the compiler smoke test. When an SDP is missing, the wizard sets up the selected build environment, signs in to myQNX, installs QSC if needed, and installs and verifies the baseline. It displays the product name of the SDP 8 entitlement before activating it. A single deployed entitlement is selected automatically. If several match, the wizard asks you which to use. It also prompts for missing credentials or vendor terms. A successful smoke build saves the environment record.

If automatic detection misses an existing SDK, choose **Use an existing QNX SDP installation** and give the SDK directory or the path to `qnxsdp-env.sh` inside the build environment. The wizard verifies the compiler without contacting myQNX. You can also pass the SDK directory with `--sdp-root`.

The terminal wizard shows progress spinners, leaves a check mark when each main step succeeds, and uses arrow keys and Enter for choices. Downloading and verifying the installer is shown as a single step. With redirected output or `TERM=dumb`, it uses plain progress lines and numbered choices when terminal input is available. Use `qnx up --verbose` for diagnostic steps or `qnx up --quiet` to hide routine progress. Required prompts, warnings and the final result stay visible. The QNX Software Center installer displays its own license prompt and output.

While the SDK installs, the default terminal display rotates through short QNX facts under an animated “Did you know?” gradient. You can run `qnx init hello-qnx` in a second terminal to scaffold a project while you wait.

On Apple Silicon, have Lima installed first. The wizard creates a Debian 12 VZ guest when it needs a new build environment. The template disables containerd and has an empty mounts list. For manual VM creation, copy and validate [the Debian 12 Lima template](src/qnx_cli/templates/lima.yaml).

```sh
limactl validate lima.yaml
limactl start --name=qnx-dev lima.yaml
limactl shell qnx-dev
```

Automatic compiler runtime setup covers Debian 12 and Ubuntu 22.04 guests with Rosetta. Debian 12 with Rosetta previously compiled QNX code in this workspace. QNX's vendor-supported development hosts are listed in the [SDP 8.0 release notes](https://qnx.com/developers/docs/relnotes8.0/com.qnx.doc.release_notes/topic/sdp8_rn.html).

For Lima builds, add a writable mount for the project parent to the instance configuration and restart the guest. Use the same absolute path on the Mac and in Linux. `qnx build` checks that access before invoking the compiler.

Run `qnx env shell` after `qnx up` to open Bash with the saved SDP environment loaded. With Lima, it starts the saved guest if needed and opens in your guest home directory. On native Linux, it starts in your current directory. Type `exit` to return to your previous shell.

For a fresh install, accept and deploy the SDP 8 entitlement in myQNX. Run `qnx up` and review the installer agreement when prompted. When QSC is missing, the wizard downloads the official Linux installer to `~/Downloads` or reuses the matching verified copy there. Supply an existing installer with `--installer` if it is stored elsewhere:

```sh
qnx up --check-entitlement
qnx up --installer ~/Downloads/qnx-setup-2.0.4-202501021438-linux.run
```

The wizard reuses credentials from `~/.qnx/myqnx_credentials.json` or prompts for them in the terminal. Newly entered credentials are saved after the entitlement check. The store is a plaintext JSON file with mode `0600`. Use `--sign-in` to enter replacement credentials and `--sign-in --no-save-credentials` for a one-time sign-in. `QNX_CREDS_FILE` can select another private file. [Official download and checksums](https://www.qnx.com/download/feature.html?programid=79441), [entitlement setup](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.qnxsdp.quickstart/topic/install_host.html).

Use the QSC GUI or the documented CLI to mirror metadata, synchronize keys and verify that the intended license is available. If synchronization omits it, retrieve the chosen key from the authenticated myQNX License Manager and activate that key with QSC's `-addLicenseKey`. For CLI credentials and keys, use a guest-local `@options_file` with mode 0600 and one argument per line. Delete the file immediately after use. Inspect any key output in your own terminal and keep it out of shared logs. Choose an SDP 8 baseline from the accessible catalog, install it into a new destination, run QSC verification and then point `qnx up --sdp-root` at that installation. The reused guest's installed baseline was `com.qnx.qnx800/8.0.0.00141T202311271501L`. [QSC CLI reference](https://www.qnx.com/developers/docs/qsc/com.qnx.doc.qsc.user_guide/topic/commandline_qsc.html), [QSC installation and activation](https://www.qnx.com/developers/docs/qsc/com.qnx.doc.qsc.inst_larg_org/topic/create_headless_installation_linux_macos.html).

The fresh Ubuntu experiment used `qnx-onboarding`, isolated from `qnx-builder`. For the tested non-commercial entitlement under QSC 2.0.4, synchronization exited 0 and omitted the expected key. Explicit activation made that key appear as active. The fresh install then passed QSC verification and built the demo. QSC 2.0.4 wrote the password to guest diagnostic logs even with a private options file, so treat those logs as sensitive. See [STATUS.md](STATUS.md) for the live checks.

## Build configuration and strategies

Project commands locate the nearest ancestor containing `qnx.yaml`. The included qcc strategy reads the target from `toolchain.architecture` (`aarch64le` or `x86_64`). Source and output paths resolve within the project. The compiler writes a temporary artifact and publishes it only after validation.

```sh
qnx build --arg 'output="build/my program"'
qnx build --strategy fixture --arg 'text=hello'
qnx strategy list
qnx strategy inspect build qcc
```

Strategy defaults are overridden by `qnx.yaml`, then `.qnx/config/local.yaml`, then repeatable `--arg name=value` flags. Merge happens by argument name. A different strategy selection discards arguments from the previous strategy. The value is parsed as YAML, so unquoted `null`, `true`, and `false` produce typed values. Use YAML quotes inside shell quotes to pass them as strings. Typed arguments use Pydantic validation and coercion.

A project can define or override a strategy in `.qnx/strategies/build/NAME.py`. Its `run(context: StrategyContext, *, ...)` function declares typed keyword-only arguments and returns `StrategyResult`. Project code executes with your user permissions. The CLI asks before importing it in an interactive terminal. Use `--trust-project` to approve the selected code for one invocation in automation. Both public types are exported from `qnx_cli`.

### Make and CMake projects

The Make and CMake strategies execute project build scripts with the build user's permissions. Use `--trust-project` to approve them for one invocation. Both strategies use the configured target architecture and check the resulting QNX executable.

For Make, place a `Makefile` in the project and invoke:

```sh
qnx build --strategy make --trust-project
```

Make receives the QNX compiler settings `CC`, `CXX`, `TARGET_ARCH` and `PLATFORM`. A Makefile can read `QNX_OUTPUT` for the expected executable path, which defaults to `build/make/<architecture>/hello`. If your Makefile already writes to another path, pass it with `--arg output=PATH` and optionally select a target with `--arg target=NAME`. [QNX Make guide](https://www.qnx.com/developers/docs/qnxeverywhere/com.qnx.doc.qpg/topic/port_Make.html).

For CMake, install CMake in the build environment and place a `CMakeLists.txt` at the project root. The strategy configures Unix Makefiles with the packaged QNX toolchain and uses `build/cmake/<architecture>` by default:

```sh
qnx build --strategy cmake --trust-project --arg artifact=hello
```

Set `artifact` to the executable path relative to the CMake build directory. Use `--arg build_type=Release` for a Release build or `--arg build_dir=PATH` to select a different base directory. [CMake cross-compiling guide](https://cmake.org/cmake/help/latest/manual/cmake-toolchains.7.html#cross-compiling-for-qnx).

## Deploy and run on a target

Add a target and its strategies to `qnx.yaml`. Set the target address, user and architecture to match your device. The remote directory must exist and the user must have permission to write and execute there.

```yaml
targets:
  board:
    host: qnx-board.example
    user: developer
    architecture: aarch64le
    port: 22
deploy:
  strategy: scp
  args:
    source: build/hello
    destination: /tmp/hello
run:
  strategy: ssh
  args:
    executable: /tmp/hello
```

```sh
qnx build
qnx deploy --target board
qnx run --target board
```

With one configured target, `--target` is optional. The commands use host OpenSSH and its normal authentication and host-key checks. Deploy uses SCP over SFTP, checks that the artifact matches the target architecture, and preserves file permissions. Run relays program output and the SSH exit status. Enable SSH and the SFTP subsystem on the QNX target before using these commands. [QNX target SSH setup](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.utilities/topic/s/sshd.html).

### QEMU and QNX Hypervisor targets

The installed SDP can generate a headless x86-64 QNX image for QEMU. Run `mkqnximage --type=qemu --arch=x86_64 --graphics=no --ssh-ident=none` from an empty directory in the Linux build environment to generate the image. For deployment, pass the path to a lab SSH **public** key with `--ssh-ident` and configure the project for the guest architecture. The vendor launcher uses `mkqnximage --run=-h` for headless execution and records the guest serial console in `output/qemu.out`. We verified a QNX 8.0.0 boot in QEMU and used `qnx deploy` and `qnx run` to run the demo over SSH. [Live verification](STATUS.md#live-qnx-target-verification-11-december-2026) · [QNX image generator reference](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.utilities/topic/m/mkqnximage.html).

For a QEMU VM that itself hosts a QNX Hypervisor guest, generate the inner image with `mkqnximage --type=qvm`. In a separate directory, build the same-architecture outer host with `--type=qemu --qvm=yes --guest=/absolute/path/to/guest-image-directory`. That host needs the matching Hypervisor packages and virtual CPU support. Check `qvm-check` and `virtualization:enabled` in `/proc/config` before starting the inner guest with `/data/hypervisor/start_guest`. The application CLI can use either environment once SSH is reachable at a configured target endpoint. [QNX Hypervisor build workflow](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.hypervisor.user/topic/build/build_methods.html).

## Tests

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e . pytest
.venv/bin/python -m pytest -q
```

Run the live integration test from a writable VM mount using an existing licensed SDP:

```sh
QNX_TEST_WORKSPACE="$PWD" QNX_TEST_INSTANCE=qnx-builder \
  QNX_TEST_SDP_ROOT=/mnt/lima-build-sdk/qnx800 .venv/bin/python -m pytest -q -m integration
```
