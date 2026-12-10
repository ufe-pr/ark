# QNX CLI

Build a QNX SDP 8.0 C project from macOS through an existing Linux Lima VM or directly on x86-64 Linux. The verified setup uses the existing `qnx-builder` VM on Apple Silicon. See [STATUS.md](STATUS.md) for the exact host, guest, and compiler evidence.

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

The output is an AArch64 QNX executable for a compatible QNX OS 8.0 target. This checkout also contains the [verified hello-world project](hello-world/qnx.yaml). After `qnx up`, use `cd hello-world && qnx build` to rebuild it.

On the verified Mac, run the commands from this directory or a subdirectory of its writable VM mount. With multiple Lima instances or SDP roots, select them explicitly:

```sh
qnx up --instance qnx-builder --sdp-root /mnt/lima-build-sdk/qnx800
qnx doctor
```

`qnx up` verifies the shared mount, compiler version and a real smoke build each time. It stores the verified environment at `~/.config/qnx/environment.yaml` or under `$XDG_CONFIG_HOME`. `--sdp-root` is a path inside the build environment. On native x86-64 Linux, omit `--instance`. On Lima, the build user must be able to read and execute the guest SDK and use the license from its guest home directory. On a stopped instance, `up` asks Lima to start it. Guest process cancellation still needs testing.

## Prepare another build environment

Use an existing licensed SDP if available. With Lima, mount a directory that contains your projects at the same absolute path in both systems, with write access. For a new experimental Apple Silicon setup, copy [the Ubuntu 22.04 Lima template](src/qnx_cli/templates/lima.yaml), change the mount to your project parent, then validate it before creating a dedicated instance.

```sh
limactl validate lima.yaml
limactl start --name=qnx-dev lima.yaml
limactl shell qnx-dev
```

The guest needs a compatible x86-64 Linux userspace for the vendor installer and tools. This template passed Lima validation. The live build used the existing Debian 12 guest with Rosetta and the amd64 runtime installed. QNX's vendor-supported development hosts are listed in the [SDP 8.0 release notes](https://qnx.com/developers/docs/relnotes8.0/com.qnx.doc.release_notes/topic/sdp8_rn.html).

For a fresh install, the account owner signs in, accepts the applicable terms, and deploys the SDP 8 entitlement to the build user's account. Obtain the official Linux QSC installer and check it against the published checksum. In this checkout, `python3 fetch_qsc_linux.py --list` discovers the release and checksum. The existing installer file matched the published 2.0.4 checksum and size. Install QSC interactively as the future build user, and keep QSC, SDP and license state in guest storage. [Official download and checksums](https://www.qnx.com/download/feature.html?programid=79441), [entitlement setup](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.qnxsdp.quickstart/topic/install_host.html).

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
