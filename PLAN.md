# QNX CLI product and implementation plan

12 December 2026

This plan supersedes the v0.4 implementation plan and the separate status log. The [README](README.md) describes the installed CLI. V2 is the project's only supported schema. The delivery gates and live verification below distinguish the implemented workflows from those awaiting packages or hardware.

## Product goals

Give developers a short path from a checkout to a working QNX build, and from a built artifact to the right operation on a board or VM. A developer should be able to discover the available actions and see what they will affect before running them. A small app should have a short configuration, while a multi-service or BSP project should be able to organize its workflow across several files.

- The build environment answers **where the SDK tools execute**. `qnx up`, `qnx doctor`, and `qnx env shell` manage or inspect it.
- A target answers **which board, VM, or guest an action addresses**. It can exist in the project config before it boots or has a network address.
- An artifact answers **which file the action consumes or produces**. A QNX executable, loadable module, IFS, and VM disk can have different compatibility checks.
- An action answers **what will happen**. A target offers the actions explicitly listed in its effective `actions` map. Connections supply parameters to those actions. A workflow orders actions explicitly.

The interface draws on npm's named scripts, Vite's local configuration, and West's separation of build selection from the tools that operate on a device. The published QNX Toolkit also keeps target connections, VM lifecycle, and application launch configuration distinct. [npm run](https://docs.npmjs.com/cli/v12/commands/npm-run/) · [Vite modes and local config](https://vite.dev/guide/env-and-mode) · [West build, flash, and debug](https://docs.zephyrproject.org/latest/develop/west/build-flash-debug.html) · [QNX Toolkit target management](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.qnxtoolkit.user_guide/topic/managing_targets.html)

The repository survey covered 32 distinct GitHub repositories. Of those sampled, 31 had a QNX build recipe or toolchain configuration, nine documented or used SCP, seven showed a QEMU boot workflow, and four showed SD-card boot or provisioning. Those patterns support a shared action interface with different build, staging, boot, and runtime strategies. [QNX Ports](https://github.com/qnx-ports/build-files) · [CTU CAN FD quickstart](https://github.com/NikhilGogu/qnx-ctucanfd/blob/HEAD/scripts/quickstart.sh) · [Hailo8 PCIe driver](https://github.com/qnx/hailo8-qnx-pcie-driver/blob/HEAD/README.md) · [STM32MP257F BSP](https://github.com/KozhinovAlexander/qnx8-bsp-stm32mp257f-dk/blob/HEAD/README.md)

## Verified baseline

| Area | Evidence and limits |
| --- | --- |
| Setup and licensing | Fresh Ubuntu 22.04.5 AArch64 Lima onboarding installed QSC 2.0.4 and the SDP 8.0 baseline `com.qnx.qnx800/8.0.0.00141T202311271501L`. `-verifyInstallation` and a real build passed. License sync omitted the deployed entitlement in the tested account, and explicit activation succeeded. QSC wrote sensitive values to diagnostic logs during one check even when given a private options file. The current runner uses private inputs and redacts checked literals on normal completion. |
| macOS build host | On Apple Silicon, Lima 2.3.1 with VZ, Rosetta binfmt, and an amd64 runtime ran the Linux x86-64 QNX compiler in Debian 12 and Ubuntu 22.04 guests. GCC 12.2.0 produced AArch64 and x86-64 QNX ELF executables with the QNX dynamic loader. Make and CMake also linked real binaries for both architectures. This translated host setup is experimental. |
| CLI and environment shell | The installed wheel worked outside the checkout. `qnx init` scaffolded a project and `qnx env shell` opened the saved Debian guest with SDP loaded, ran `qcc -V`, and returned the shell's exit status. The default suite passed 85 tests with one opt-in integration test skipped. Previous live compiler runs covered both target architectures and a compiler failure that left no new artifact. |
| QNX application runtime | On 11 December 2026, QEMU 7.2.22 used software emulation inside `qnx-dev` to boot an x86-64 QNX 8.0.0 image. macOS connected through a loopback-only SSH forward and tunnel. `qnx deploy --target qemu` preserved executable permissions and the remote file matched the local ELF byte for byte. `qnx run --target qemu` printed `Hello from QNX!` and exited 0. |
| Open integration work | Native x86-64 Linux execution and Lima process cancellation still need live coverage. Physical-media staging, board netboot, and Hypervisor guest startup have no live workflow verification in this repo. An earlier AArch64 image attempt lacked `startup-qemu-virt`, and an attempted Hypervisor host build lacked Hypervisor Core. Check installation and entitlement on the actual host before scheduling either milestone. |

The old documents remain in Git. Use `git show f549818:STATUS.md` for the detailed verification history and `git show f549818:qnx-cli-implementation-plan-v0.4.md` for the original plan. Vendor references for the build baseline and image prerequisites are the [SDP release notes](https://www.qnx.com/developers/docs/relnotes8.0/com.qnx.doc.release_notes/topic/sdp8_rn.html), [QSC CLI](https://www.qnx.com/developers/docs/qsc/com.qnx.doc.qsc.user_guide/topic/commandline_qsc.html), [Lima multi-architecture support](https://lima-vm.io/docs/config/multi-arch/), and [QNX QEMU startup package](https://myqnx.com/developers/docs/relnotes8.0/com.qnx.doc.release_notes/topic/8.0.1_prod_release_notes/8.0.1_device_drivers.html).

## v2 command interface

| Command | Contract |
| --- | --- |
| `qnx target list` | List configured targets, architecture and platform facts when present, and the saved selection. |
| `qnx target show NAME` | Show one target's declared actions, connections, and which local resources still need configuration. |
| `qnx target select NAME` | Save a known target in `.qnx/config/local.yaml`. An interactive invocation without a name opens a picker. |
| `qnx action list --target NAME` | List the exact action names exposed for this target, with their summaries and configured effects. |
| `qnx action plan ACTION --target NAME` | Expand the action in order. Show the chosen strategies, inputs, destinations, relevant prerequisites, changes to inherited actions, and any unresolved values. |
| `qnx do ACTION --target NAME` | Run the exact declared action. A leaf can take explicit `--arg name=value` overrides. |
| `qnx config show --origin` | Show the effective config and the source file and line for overridden values. Redact designated sensitive values. |

A target-scoped command takes `--target NAME` or a saved selection. Without either, report the choices and how to select one. Warn if a saved target has disappeared and ask for an explicit choice. `--scope project` selects the root `actions` map for operations that need only a build environment or local files. It is mutually exclusive with `--target`. Each run fixes its target identity at planning time.

`qnx do` is the execution command. Top-level shortcuts such as `qnx dev`, `qnx build`, `qnx deploy`, and `qnx run` dispatch as `qnx do` with their exact literal names in v2. A missing shortcut action should point to `qnx action list`. A qualified name such as `gateway:deploy` is a single action ID. The CLI reserves a colon for the qualifier separator and does not build an action ID from positional component names. When an invocation uses a saved selection, display the resolved action and target before execution.

Forward arguments after `--` only to a leaf that declares a receiving argument, for example `forward_args: argv`. Reject supplying the same argument through both `--arg` and `--`. Workflow steps pass parameters through their explicit `args` mappings. Project authors can declare a `dev` workflow with build, deploy, and run steps, while a `run` action can launch an existing remote executable on its own.

Inventory, selection, and planning work without contacting a target or importing project strategy code. Selection writes only the local selection. Plans use local configuration and file metadata and identify any checks that require execution-time evidence.

## Minimal app configuration

A small project can declare its four target actions inline. It can split them into fragments or extract recipes as it grows.

```yaml
# qnx.yaml
version: 2
project: {name: hello}
toolchain: {sdp: "8.0", architecture: x86_64}
targets:
  qemu:
    arch: x86_64
    connections:
      runtime: {kind: ssh, host: 127.0.0.1, port: 2222, user: qnxuser}
    actions:
      build:
        strategy: qcc
        args: {source: main.c, output: build/hello}
      deploy:
        strategy: scp.copy
        args: {connection: runtime, source: build/hello, destination: /tmp/hello}
      run:
        strategy: ssh.exec
        args: {connection: runtime, executable: /tmp/hello}
      dev:
        steps: [build, deploy, run]
```

Use `qnx target select qemu` and `qnx action plan dev` to inspect this project. Run `qnx dev` when the QNX VM is reachable at the configured endpoint.

## Configuration for a multi-service project

A root file composes component fragments and a lab target. Each fragment owns its build and service details. The root file explicitly publishes actions for the target and wires them into a workflow.

```yaml
# qnx.yaml
version: 2
project: {name: rover}
toolchain: {sdp: "8.0", architecture: aarch64le}
extends:
  - ./services/telemetry/qnx.fragment.yaml
  - ./services/gateway/qnx.fragment.yaml
  - ./qnx/lab-pi5.yaml

targets:
  lab-pi5:
    actions:
      "telemetry:build": {use: telemetry.build}
      "telemetry:deploy": {use: telemetry.stage}
      "telemetry:activate": {use: telemetry.activate}
      "gateway:build": {use: gateway.build}
      "gateway:deploy": {use: gateway.deploy}
      "gateway:run": {use: gateway.run}
      dev:
        steps:
          - "telemetry:build"
          - "gateway:build"
          - action: "telemetry:deploy"
            id: staged
          - "gateway:deploy"
          - action: "telemetry:activate"
            args:
              release: {from: staged.release}
          - "gateway:run"
```

```yaml
# services/telemetry/qnx.fragment.yaml
components:
  telemetry:
    root: .
    artifacts:
      daemon:
        path: "build/{target.arch}/telemetryd"
        format: qnx-elf
      config:
        path: etc/telemetry.conf
    recipes:
      build:
        strategy: make
        args:
          makefile: "{component.root}/Makefile"
          make_rule: telemetryd
          architecture: "{target.arch}"
          output: {artifact: telemetry.daemon}
        outputs:
          daemon: {artifact: telemetry.daemon}
      stage:
        summary: Stage a new telemetry release with its configuration
        strategy: project:stage-release
        args:
          connection: runtime
          destination: /data/staging/telemetry
          files:
            - {artifact: telemetry.daemon, as: bin/telemetryd}
            - {artifact: telemetry.config, as: etc/telemetry.conf}
        outputs:
          release: {result: release, type: string}
      activate:
        summary: Activate the named release, restart telemetry, and check readiness
        strategy: project:activate-service
        requires_args: [release]
        args: {connection: runtime, service: telemetryd}
```

```yaml
# services/gateway/qnx.fragment.yaml
components:
  gateway:
    root: .
    artifacts:
      program:
        path: "build/{target.arch}/gateway"
        format: qnx-elf
    recipes:
      build:
        strategy: make
        args:
          makefile: "{component.root}/Makefile"
          make_rule: gateway
          architecture: "{target.arch}"
          output: {artifact: gateway.program}
        outputs:
          program: {artifact: gateway.program}
      deploy:
        strategy: scp.copy
        args:
          connection: runtime
          source: {artifact: gateway.program}
          destination: /tmp/gateway
      run:
        strategy: ssh.exec
        args: {connection: runtime, executable: /tmp/gateway}
        forward_args: argv
```

```yaml
# qnx/lab-pi5.yaml
targets:
  lab-pi5:
    arch: aarch64le
    board: rpi5
    connections:
      runtime: {kind: ssh, host: rover-pi5.local, port: 22, user: qnxuser}
```

```yaml
# .qnx/config/local.yaml
selected_target: lab-pi5
resources:
  pi5-boot: {mount: /Volumes/QNXBOOT}
  pi5-uart: {device: /dev/cu.usbserial-AB123}
```

```sh
qnx action list --target lab-pi5
qnx action plan dev --target lab-pi5
qnx do gateway:build --target lab-pi5
qnx do gateway:deploy --target lab-pi5
qnx do gateway:run --target lab-pi5 -- --verbose
qnx do telemetry:deploy --target lab-pi5
qnx do telemetry:activate --target lab-pi5 --arg release='"20261212-003"'
qnx dev
```

The Makefiles in this example need rules that write the requested `QNX_OUTPUT` path. The project supplies `project:stage-release` and `project:activate-service` in `.qnx/strategies/stage-release.py` and `.qnx/strategies/activate-service.py`. Activation takes a release supplied by the operator or by the named staging step. `qnx dev` uses that exact staged release and waits for activation readiness before starting the gateway.

### Inheritance and local overrides

1. Find the nearest ancestor containing `qnx.yaml`. Resolve `extends` entries relative to the file declaring them. Traverse them depth-first in listed order and apply each canonical file once, before its consumers. Report cycles with the full include chain. Apply the root file after its parents and the gitignored local overlay last. The root owns the schema version. Fragments can be partial.
2. Merge configuration by explicit schema rules. Combine named targets, components, resources, and actions by ID. Merge a target's structural fields and named maps, but treat a named connection, artifact, recipe, resource, or action as a whole record when replaced. Replace lists, including workflow steps, as units. Binding `args` can override recipe arguments by key for the selected strategy. Replacing a strategy definition brings its own argument map.
3. Preserve the file and line of each effective definition and the definitions it superseded. An action or recipe replacement that changes behavior emits a warning showing the old and new sources and a readable diff. For a workflow replacement, show added, removed, or reordered steps. Emit the warning before any affected execution, including in noninteractive mode. Configuration reads can calculate the replacement in memory to describe it. A future config writer must show the same diff before writing the override to disk. Diagnostics go to stderr so structured output stays parseable.
4. Resolve a component `root` relative to the file that declares it and artifact paths relative to the effective component root. Resolve inline strategy arguments according to their schemas. Keep opaque argument strings intact. Parse YAML as data, reject duplicate keys and unknown schema fields, and validate the completed config after merging so fragments can reference one another.
5. Target selection updates only `selected_target` in the local file. Preserve other entries and comments, and use an atomic write. Protect the read-modify-write against concurrent selection updates. Read-only commands leave the config and selection untouched.

Built-in local path arguments are relative to the project root for inline actions and shared recipes, or to the component root for component recipes. The preview displays absolute local paths. Connection and action declarations can name local resource IDs. Inspection reports missing definitions and unavailable paths for those resources. Config, plan, and diff output mask values under keys such as `password`, `token`, `api_key`, and `private_key`.

Example replacement diagnostic:

```text
Warning: lab-pi5 action 'dev' is replaced
  Inherited   qnx.yaml:19
    telemetry:build → gateway:build → telemetry:deploy → gateway:deploy
    → telemetry:activate → gateway:run
  Replacement .qnx/config/local.yaml:9
    gateway:build → gateway:run
  Removed      telemetry:build, telemetry:deploy, gateway:deploy, telemetry:activate
```

## Implementation design

### Models and references

- Use strict Pydantic models for v2. A declaration has exactly one execution form: a leaf with `strategy`, a recipe binding with `use`, or a workflow with `steps`. Shared and component recipes are implementation definitions. The effective project and target action maps are the callable interfaces.
- A leaf uses a strategy ID and an `args` map. Use short IDs for tools with one primary operation, such as `qcc`, `make`, and `cmake`. Use `tool.operation` when the operation adds meaning, such as `scp.copy` and `ssh.exec`. One strategy can serve several declared actions. The target's action map still determines what the CLI exposes.
- For GNU Make, use `make_rule` for the requested rule, `makefile` for the file, `architecture` for compiler selection, and `output` for the expected output path. `--target` and the config `targets` map refer to QNX runtime targets.
- A leaf may declare `requires_args` and `forward_args` as data. The planner uses those declarations to identify missing arguments and unsupported forwarding without loading a project module. The trusted runner still validates the effective arguments against the strategy's typed signature.
- Resolve `{component.root}` and `{target.arch}` from the selected context. Resolve `{artifact: component.name}` to a declared file, and `{from: step.output}` to a named output from an earlier step in the same workflow. Restrict substitution to documented references. Keep typed values typed and keep substituted command arguments separate from shell syntax.
- Use one `outputs` map for artifacts and values. `{artifact: component.name}` must correspond to a regular artifact expected from the strategy and pass its configured checks. `{result: key, type: string}` exposes that `StrategyResult.data` key only after success and type validation. A step that stages a release returns its unique ID. The activation strategy consumes the explicit ID, including when several releases exist on one target.
- Architecture and board constraints are action-specific. An app deploy checks executable format and architecture. An IFS action can require a board or BSP and a media format. A VM launcher validates its image format, architecture, and machine profile. The selected target supplies facts that a recipe may explicitly reference. A target selection does not itself change the project build architecture.

### Planner and execution

1. Resolve the requested action and its scope once. Expand named steps and check action and recipe recursion, duplicate step IDs, unknown connections, argument references, and references to outputs that are missing or come later. Capture one config snapshot for the run.
2. Build a plan from the resolved steps, strategy references, inputs, outputs, effects, and diagnostics. For a built-in, show the concrete operation and destination. For project code, show the declared summary, strategy identity, and resolved inputs. Plans describe unknown runtime values as pending. They do not boot, transfer, probe a remote system, or import project code. Validate what is available locally and identify checks deferred to execution.
3. Display the target and action at invocation, and surface merge warnings before the first step. Once project trust is established, use the existing typed strategy runner for leaf validation. A declared dependency on an earlier output can satisfy input planning, but the runtime must validate the output before using it. A standalone deployment with a missing artifact fails with its expected path and action name.
4. Execute the declared sequence. Preserve child exit status where the transport exposes it and return 130 for a user interrupt. Report completed steps and failed checks. Keep artifact or release IDs scoped to that run, with separate handling for an explicit user-supplied release. Leave retries, cleanup, and rollback to the strategies or named workflows that specify them. For release uploads, use separate staging directories and let the activation strategy implement the service's commit and readiness procedure.
5. For QEMU and other managed targets, treat a running VM and its connection details as execution state. A boot strategy can return a typed endpoint or save a session record identified by the target and VM instance. A run or deploy action can explicitly use that session. A stale session reports the missing VM or endpoint. The operator can invoke the declared boot action to recover it.

### Reuse and packaging

Keep Python 3.11+, Typer, Pydantic, ruamel.yaml, and the existing wheel entry point. Keep command registration in [cli.py](src/qnx_cli/cli.py). Add target and action commands under [commands](src/qnx_cli/commands) and keep loading, planning, and execution callable independently of Typer. Preserve source provenance in the loader and a plain structured plan in the planner so terminal and JSON output share semantics.

Reuse `StrategyContext`, `StrategyResult`, keyword argument validation, and existing trust decisions. Add a v2 catalog that maps public IDs `qcc`, `make`, `cmake`, `scp.copy`, and `ssh.exec` to the existing implementation files for `build/qcc`, `build/make`, `build/cmake`, `deploy/scp`, and `run/ssh`. Resolve `project:NAME` to `.qnx/strategies/NAME.py` inside the project and apply the existing path containment and trust checks. Strategy discovery supplies implementations for actions the project has explicitly declared. [Config loader](src/qnx_cli/config.py) · [Strategy runner](src/qnx_cli/strategy.py) · [Public contracts](src/qnx_cli/contracts.py)

Add explicit resolved architecture and connection information where the existing strategies had read project-wide or SSH-shaped target fields. Keep using `BuildEnvironment` for native and Lima execution and host OpenSSH for transfers. Preserve host-key checks, secure argument boundaries, and existing error handling when adapting deploy and run. [Environment backend](src/qnx_cli/environment.py)

Select strategies through explicit action declarations. Use the v2 hello-world template for `qnx init` after the packaged CLI and live VM round trip pass.

## Workflows the design must cover

| Use case | Expected configuration and behavior |
| --- | --- |
| Single C app on an existing QNX system | One build, deploy, and run action, plus an explicit `dev` sequence. |
| Run an already installed app | A run action uses the configured remote executable and accepts explicitly forwarded arguments. |
| Several executables and background services | Components own artifacts and recipes. The target exposes qualified names and the workflow orders deployment, activation, readiness, and launch. |
| Build or package without a runtime target | Project-scoped action uses a declared architecture and the saved SDP or a native environment as appropriate. |
| Stage a dependency-inclusive package | Project strategy receives explicit file inputs and a destination, and publishes a release or package identifier when applicable. |
| Deploy and restart a user-space driver | Separate transfer and activation actions or an explicitly composed workflow. The activation strategy owns device-node and service readiness checks. |
| Load a module into `io-sock` | A project action names the module and intended network stack. Runtime connection and module activation stay distinct. [SocketCAN workflow](https://github.com/qnx/socketcan/blob/HEAD/README.md) |
| Debug with `qconn`, deploy with SCP | Two explicitly declared actions on the same target, each using the connection it needs. |
| Stage a BSP image to prepared media | A stage action declares the IFS, BSP requirement, mounted volume, and destination. It can run while the board is off. A raw-media write is a distinct action with explicit device identity and image checks. |
| Netboot a physical target | An explicit bootloader action names its console and image delivery method. Its plan distinguishes loading into RAM from updating persistent storage. [QNX IFS transfer guide](https://qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.building/topic/bsp/bsp_img_tfr.html) |
| Boot a QEMU target and reuse app actions | Boot starts the declared image. A separate runtime connection is configured or supplied by the boot session. Application actions behave as they do on an existing target. [QNX image generator](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.utilities/topic/m/mkqnximage.html) |
| Start a QNX Hypervisor guest | Host and guest can have distinct build and boot actions. The guest action declares the hypervisor host it uses. Runtime actions address the guest itself. [QNX Hypervisor build methods](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.hypervisor.user/topic/build/build_methods.html) |
| Hardware-in-the-loop CI | Automation pins its target and plan. Lab strategies can own reservation, readiness, log collection, and release. The workflow exposes the intended order and reports partial failure. |

## Delivery sequence and acceptance gates

1. **Configuration and inspection.** Add v2 `extends`, component recipes, exact action declarations, config provenance, and replacement warnings. Deliver `qnx target list/show/select`, `qnx action list/plan`, and `qnx config show --origin`. Verify the two-component example from a root and a nested directory. Use source-marked fixtures for duplicate keys, cycles, missing parents, override ordering, and replacement diagnostics. Check that discovery and planning leave the SDK, target, and selection untouched.
2. **Real application round trip.** Add `qnx do`, single-step and ordered workflow execution, trust checks, and named artifact validation. Connect the existing implementations through `qcc`, `make`, `scp.copy`, and `ssh.exec`. Verify `make_rule` against a real Makefile. Verify an installed wheel can build an x86-64 app in the existing Lima environment, transfer it to QNX in QEMU, and run it. Record the QNX version, ELF architecture, byte match, executable mode, output, and exit status.
3. **Multi-service handoff.** Implement named result bindings and test stage-to-activate with two staged release IDs. Demonstrate that `dev` uses the ID from its own staging step, waits for readiness, and starts the gateway afterward. Test partial failures and unavailable outputs. Inspect preview and stderr/JSON separation in noninteractive mode. Verify that overriding `dev` warns before the first side effect.
4. **Target lifecycle and BSP examples.** Add one QEMU boot strategy that provides a usable runtime connection, then exercise existing deploy and run actions against it. Add a prepared-media staging example and a board-specific netboot strategy only when their inputs and hardware are available. Record VM and hardware outcomes individually. Add Hypervisor lifecycle support after the necessary packages, supported host, and guest boot are verified.
5. **Remaining CLI work.** Use the same action and inspection surface for `qnx clean`, environment inspection, `qnx down`, debugging, logs, and test workflows where appropriate. `qnx down` stops the managed build VM and preserves its data. Define the scope of `clean` from known build outputs. Track native Linux and Lima cancellation coverage separately from individual target adapters.

### Verification discipline

- Run the default suite with `.venv/bin/python -m pytest -q`. Keep licensing, installer, VM, and board operations in opt-in integration checks. Test config and plan behavior with dummy strategies and verify a live result before claiming runtime support.
- Cover source-relative includes, missing and stale selections, exact action names, input and output typing, paths with spaces, and argument forwarding. Exercise project trust before imports and when a workflow contains several project strategies. Protect the local selection file from lost updates and verify that previews perform zero target actions.
- Keep the QSC installer origin and integrity checks, interactive vendor agreement, license reuse, private options files, log redaction, and compiler smoke test in the provisioning path. Keep credentials, keys, proprietary installers, and activated images out of project config and Git.
- Publish milestone evidence in this document or link the relevant verification commit. Distinguish unit, simulated subprocess, Linux transport, QNX VM, and physical-board results. Record which operation and target were actually exercised.

## Live verification

12 December 2026

| Gate | Observed result |
| --- | --- |
| Configuration and inspection | The documented two-component `lab-pi5` example expanded identically from the root and a nested directory. Tests covered source-marked YAML errors, replacement history, exact action names, selection, and pending outputs. A sentinel verified planning skipped project module imports. The interactive picker saved the target chosen with Down and Enter. Twelve concurrent CLI selections preserved comments and resource settings while repeated reads succeeded. |
| Toolchain and packaging | The installed wheel scaffolded a v2 project and `qnx doctor` verified GCC 12.2.0 and a writable Lima mount. QNX Software Center reverified the existing SDP and reported zero errors. The full suite passed 102 tests with the live integration enabled. That test built AArch64 and x86-64 executables and verified an intentional compiler failure left its destination absent. The default suite passed 101 tests with one integration skip. |
| Application round trip | The installed wheel built on Debian 12 in Lima and ran on x86-64 QNX 8.0.0 build `2026/10/30-09:10:05EDT` under QEMU 7.2.22. The hello-world ELF used `/usr/lib/ldqnx-64.so.2`. SCP preserved mode `0755`, and the downloaded copy matched byte for byte. The scaffold printed `Hello from QNX!` and exited 0. A second executable printed a literal argument containing spaces and a semicolon and returned 23 through SSH. |
| Multi-service handoff | GNU Make built telemetry with its named `make_rule`, and `qcc` built the gateway. The final wheel staged distinct releases `8d17d993733f` and `14dfaab5c67c` on QNX. Activation waited for the latter release's readiness file before the gateway ran and reported the same ID. A separate live staging step returned the wrong output key. The workflow reported the completed build and skipped activation and launch. The replacement warning preceded execution, and the JSON preview parsed independently of stderr. |
| QEMU lifecycle and logs | `qemu.boot` started the image as a temporary disk snapshot with a loopback SSH forward. The selected session supplied the connection for a subsequent deploy and run, and `qemu.logs` returned the QNX serial banner. After SSH stopped, the CLI reported the unavailable endpoint. After `qemu.stop`, it reported the stale session. |
| Prepared media | The [staging example](examples/prepared-media/README.md) verified a real x86pc IFS with `dumpifs` and staged it onto a mounted virtual FAT32 volume. The staged file matched the SDK output byte for byte. No physical board was used in this test. |
| Debugging, test, and clean | `gdb.qconn` attached to the disposable test executable through a loopback SSH tunnel, captured a backtrace containing `wait_for_debugger`, and detached. CMake 3.31.6 identified QCC 12.2.0 and built an app that printed `Hello from QNX CMake!` over SSH. A pinned `test` workflow also ran the active gateway. `files.clean` previewed and removed its declared build output. [QNX debugger example](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.prog/topic/devel_Debug_session.html). |
| Driver and module actions | An x86-64 resource-manager test driver was built, copied, launched, and restarted by declared actions. The process ID changed, and `/dev/qnx-v2-probe` became ready again. A separate workflow started an alternate `io-sock` instance and loaded `mods-phy.so`. Its scoped `sysctl` reported `qnx.module.phy`. [QNX io-sock driver management](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.io_sock/topic/start_io-sock.html), [QNX resource manager example](https://qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.resmgr/topic/skeleton_SIMPLE_ST_EG.html). |
| Lima cancellation | The first live SIGINT probe exposed a command that remained active in the guest. With the guest subprocess supervisor, SIGINT returned 130, printed `Canceled.`, and ended the guest process. |
| Build environment lifecycle | `qnx env show` read the saved Lima environment and `qnx env shell` loaded the SDK and relayed shell exit status 17. `qnx down` stopped `qnx-dev` and preserved its environment record. The original Lima configuration was restored, the VM restarted, and its existing SDK was still present. |

### Gates awaiting prerequisites

- The live AArch64 image build reached `mkifs` and failed because `startup-qemu-virt` was absent. The live Hypervisor host build stopped because the SDK lacked Hypervisor Core. Guest launch awaits the compatible packages and supported host. [QNX QEMU startup package](https://myqnx.com/developers/docs/relnotes8.0/com.qnx.doc.release_notes/topic/8.0.1_prod_release_notes/8.0.1_device_drivers.html), [QNX Hypervisor build methods](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.hypervisor.user/topic/build/build_methods.html).
- Physical media boot, board netboot, and hardware-in-the-loop checks await a board, console, and the matching BSP. VM actions and virtual FAT staging were exercised.
- The available build host was Linux AArch64 under Lima with Rosetta translation for the QNX tools. Native x86-64 Linux execution awaits an x86-64 Linux host.
