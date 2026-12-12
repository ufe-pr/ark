# CLI product contracts

The suite exercises the installed `qnx` executable. Assertions concern configuration, command results, artifacts, processes, and independently observed environment or target state. Tests contain no mocks of CLI modules, private helper calls, or expected subprocess argument arrays.

Projects declare their SDK and Software Center package requirements in `qnx.yaml`.

```yaml
version: 2
project: {name: hello}
build_environment:
  sdp: "8.0"
  packages:
    com.qnx.qnx800.target.qemuvirt: 0.2.1.00087T202507241124L
toolchain:
  architecture: x86_64
actions:
  build: {strategy: qcc, args: {source: main.c, output: build/hello}}
```

Software Center package IDs map to required versions. Projects share the build VM by default. Only a project that sets `build_environment.backend.lima.instance` requests a named custom instance. The live lifecycle test uses this explicit override to provision its disposable VM.

```yaml
build_environment:
  sdp: "8.0"
  packages: {}
  backend:
    lima:
      instance: my-custom-builder
```

The project architecture remains under `toolchain`. SDK selection has one source of truth. The shared-default live test uses two projects without `backend.lima.instance` and verifies that both reuse the same VM and disk. Both live tests isolate Lima's inventory through a temporary `LIMA_HOME`, so their shared default is contained in the test workspace.

The connection fields `identity_file` and `known_hosts_file` are optional. When omitted, the connection uses normal host OpenSSH configuration, agent, identities, and known-hosts behavior. An explicit field overrides only that setting. The live test supplies both fields to isolate its temporary identity and pinned loopback host key. Project strategies consume the same optional connection data through the public strategy contract.

Project strategies and Make and CMake builds are trusted by default. Set `trust_project: false` at the top level of the effective project configuration to block strategy imports and build script execution. The `--trust-project` flag can override that setting for one invocation.

## Run

Install a wheel into a virtual environment and point the suite at its executable.

```sh
QNX_ACCEPTANCE_CLI=/absolute/path/to/venv/bin/qnx .venv/bin/python -m pytest -q
```

The default is the `qnx` executable beside the test interpreter. Local tests isolate configuration and credentials. Guarded external executables fail and record attempts to access Lima, SSH, SCP, or QEMU during commands that must operate locally.

A failing test establishes the first observed gap. Its later steps are verified only when the test reaches them.

Enable the live tests explicitly.

```sh
QNX_ACCEPTANCE_CLI=/absolute/path/to/venv/bin/qnx \
  .venv/bin/python -m pytest -s tests/acceptance/test_live_lifecycle.py --run-live-acceptance
```

The live journey requires macOS, Lima, host QEMU, saved usable myQNX credentials, and enough disk space for its build VMs. The test invokes `qnx up` through a controllable terminal and automatically responds to the known QNX license acceptance prompt, using the operator's standing acceptance for this test. It also handles the vendor pager and the install-selection prompt. No interactive operator is needed. The tests leave VM creation and mount management to the CLI. Set `QNX_ACCEPTANCE_SSH_PORT` if the default test port 32289 is occupied.

Lima observations establish which VMs exist, whether each is running or stopped, whether the same disk is reused, whether guest build processes have exited, and whether the guest can still access a checkout after a command. QSC's `-listInstalled` reports the actual SDK package IDs and versions. Comparing this inventory before and after `doctor` checks that diagnostics installed nothing. Checking it after `up` verifies that the requested package was installed, including after a requirement changes. It uses SSH and SCP independently to confirm target process retirement, permissions, and byte equality. An authored project action invokes the SDK image builder through the public strategy interface.

The custom VM is named `qnx-acceptance-<unique suffix>`. The shared-default test reports the name chosen by the CLI. The tests print the temporary Lima inventory paths, VM names, and lifecycle checkout path. Successful runs stop the target and build VM while preserving the disk and license for inspection. Failure before those steps can leave resources running. Remove test VMs through a license-aware cleanup after reviewing results.

## Goal coverage

| Product goal | Contract and evidence |
| --- | --- |
| A checkout declares its SDK and package requirements | Config inspection, scaffold output, live QSC inventory |
| Doctor inspects without changing anything | Absent and stopped VM observations, unchanged files, unchanged package inventory |
| Up creates and reconciles the declared environment | Fresh creation, repeated healthy up, adding a package, rejecting an unavailable version, and retrying the corrected specification |
| Projects share the build VM by default | Two projects omit `backend.lima.instance` and reuse one observed VM and disk while reconciling their packages |
| An explicit instance override selects a custom build VM | The disposable lifecycle test requests `backend.lima.instance`, and a second explicit override is reported unavailable until provisioned |
| The build VM is used for SDK work | Build and image generation use it, target operations work while it is stopped |
| Checkout access is temporary | Access disappears after successful, failed, and interrupted builds |
| Concurrent builds do not revoke each other's access | Both builds produce artifacts and checkout access is released afterward |
| Failed builds preserve valid outputs | Intentional compiler failure leaves the previous ELF unchanged |
| Cancellation ends work | Build exit 130, guest process termination, released checkout access, interrupted initial setup followed by retry |
| QEMU runs on the host | Host process observed while the Linux build VM is stopped |
| Deploy and run preserve ordinary program behavior | Executable mode, exact bytes, path containing spaces, forwarded arguments, exit 23 |
| Multiservice workflows hand off their own release | Two distinct staged IDs, readiness event before health, gateway reports the selected ID |
| Real services communicate | Live gateway socket returns increasing telemetry samples after the build VM stops |
| An update actually replaces running code | Gateway reports revision v2, old telemetry and gateway processes have exited |
| Failed activation can be recovered | Failed readiness preserves the active healthy release, corrected project retries successfully |
| Component actions resolve their own files | Executing a component recipe from the root and a nested directory uses the component source and artifact paths |
| Configuration composition remains inspectable | Source-relative fragments, include order, whole-record replacement, provenance, cycle and source diagnostics |
| Scope and action names are explicit | Target selection, stale selection, project scope, exact qualified action names |
| Project trust defaults to on and can be disabled | Default execution succeeds, config opt-out blocks project code before imports, and the CLI flag overrides the opt-out for one invocation. Discovery skips imports and rejects escaping symlinks |
| Known workflow inputs are validated before effects | Missing typed argument rejects a workflow before its first action changes a file |
| Secrets are protected at the CLI boundary | Configuration redaction, private exception messages, rejection of unusable credentials and unverified installers |
| Clean removes declared outputs | Unrelated files survive and repeated clean succeeds |
| Shutdown preserves development state | Target stop and build down leave the build VM stopped and its disk available |

Action preview is deferred and is outside the required acceptance contract for this iteration. Graph validation, argument validation, and replacement warnings are checked when executing actions. Configuration and action listing remain read-only.

The local workflow tests use authored strategies and files to verify orchestration contracts. The live journey separately uses the checked-in [rover fixture](projects/rover/qnx.yaml), two compiled QNX services, and actual transfers and processes.

## Verification boundaries

See the [recorded acceptance results](RESULTS.md) for the latest run.

Physical-media boot, board netboot, hardware-in-the-loop, native x86-64 Linux, and Hypervisor guest execution require their own live environments. The suite makes no claim of verification for them. License activation failure recovery, package downgrade policy, and a live CMake component build still need additional acceptance cases. These remain explicit gaps rather than being inferred from helper-level tests.
