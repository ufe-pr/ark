# QNX CLI — Product and Implementation Plan

**Version:** 0.4 | **Date:** 10 December 2026 | **Status:** Implementation handoff for Codex

## 1. Mission and delivery contract

Build a unified, extensible QNX developer CLI inspired by Zephyr west, with environment onboarding as a first-class capability. Standardize the interface and extension contract, not the underlying workflow. Hide routine platform differences without hiding diagnostics or removing escape hatches. Use existing vendor tools; do not implement a compiler, license manager or debugger.

The first day must produce a real project, not merely a framework. The desired demonstration is:

```sh
pipx install .
qnx up
qnx init hello-world
cd hello-world
qnx build
```

A successful build produces a genuine QNX executable. On an available compatible QNX target, optionally demonstrate `qnx deploy` and `qnx run` printing `Hello from QNX!`. Linux build guests are not QNX runtime targets.

**Day-one release gate:** one verified development environment (existing SDP reuse is acceptable), real compilation, minimal typed strategy engine, safe project override, reproducible instructions and tests. **Onboarding stretch gate:** fresh authenticated installation and activation on the developer's actual host, preferably macOS if that is the available machine. Do not label fresh installation or macOS support complete unless tested. Windows and full multi-platform automation remain product goals, not one-day promises.

## 2. Instructions for the coding agent

Start by inspecting the local repository, uncommitted changes, existing myQNX authentication/dashboard scraping, installer scripts, tests and host tools. Do not overwrite working code or assume the existing implementation's language or interfaces. Reuse or wrap it; refactor only where necessary. Never commit credentials, cookies, license keys, downloaded proprietary binaries or activated VM images. Do not print secrets in logs or test output. Ask the operator to perform account authentication, accept license terms, approve privileged installation or VM changes when needed. Do not bypass MFA, access controls or license restrictions.

Run the compatibility spike first and start authorized downloads early. Work in small testable increments. Prefer a functioning native/guest build over a comprehensive architecture. Keep a short `STATUS.md` recording commands tested, host/guest architecture, actual outcomes, blockers and next actions (no secrets). Mark mock results separately from real integration results. Do not claim completion based on generated code alone.

## 3. Verified research and hypotheses

| Finding | Evidence and implication |
|---|---|
| QSC supports license synchronization, explicit key activation, listing, baseline installation and verification | Official QSC CLI reference [1]. Use supported tooling for installation and activation. |
| Non-commercial license synchronization may fail | User's local observation, not a confirmed universal limitation. QNX documents that a self-owned non-commercial license must be accepted and deployed to the user's account [2]. Verify entitlement state before diagnosing synchronization. Keep the existing dashboard key retrieval as a fallback. |
| Explicit key activation is supported | QNX documents `-addLicenseKey` and requires the key to be registered to the authenticated account [1,3]. Run activation as the same guest user who builds. |
| SDP 8 host support excludes ARM and macOS | Official quickstart and GA release notes [2,4]. A translated guest is experimental from the CLI's perspective, not vendor-certified. |
| Lima VZ + Rosetta can execute x86-64 Linux userspace on Apple Silicon | Lima and Apple documentation [5,6]. This validates the proposed mechanism, not QSC/SDP compatibility. ARM kernel remains ARM; x86 loader, libraries, Java/installer and license checks require testing. |
| Full x86 guest emulation is possible | Lima QEMU mode [5]. Slower fallback; not guaranteed to satisfy licensing or support requirements. |

### License experiment (do not expose actual keys)

1. Confirm the account owns the appropriate SDP 8 entitlement, has accepted applicable terms and deployed it to itself if required. Do not request a new entitlement automatically.
2. As the build user, run the documented QSC metadata/authentication flow, synchronize keys, and inspect `-listLicenseKeys` locally. Record only whether the expected entitlement is present.
3. If present, activate the intended entitlement; avoid activating unrelated keys. If absent, reuse the existing authenticated dashboard extraction or accept a manually supplied key. Verify account association and invoke `-addLicenseKey` with the chosen key.
4. Verify activation and compile. If synchronization fails but explicit activation works, record that observation for the tested account/QSC version; do not generalize to all non-commercial licenses. If activation fails, stop with actionable instructions, not a bypass.

### Apple Silicon experiment

Use a dedicated Lima instance and Ubuntu guest; check current SDP release notes for supported x86 distributions. Prefer native ARM Linux VM using VZ and Intel binary translation first. Example starting point (verify installed Lima version and template syntax):

```sh
limactl start --name=qnx-dev --vm-type=vz --rosetta
```

Template intent: `vmType: vz`, `arch: aarch64`, `rosetta.enabled: true`, `rosetta.binfmt: true`; explicit writable project mount and persistent guest storage. Check `uname -m`, binfmt registration, and run a known x86-64 Linux executable. Inspect actual installer/tool binaries and interpreter dependencies (`file`, `readelf`, appropriate loader checks). If necessary use an amd64 userspace/container with translation and required libraries; do not assume an ARM package manager installs x86 dependencies automatically. Keep installation and builds in the same stable guest identity/user and userspace. Test QSC launch, activation, SDP environment script, `qcc -V`, then real compilation. A successful trivial x86 binary alone is insufficient.

Fallback: a separate x86-64 QEMU Lima instance (`limactl start --name=qnx-x86 --vm-type=qemu --arch=x86_64`, with compatible template and dependencies), or an existing x86 Linux host. Never mutate an existing VM's architecture or delete it automatically. Timebox initial translation investigation to 60 minutes; continue on a known working environment if blocked. Do not activate repeatedly across VMs without checking entitlement limits.

## 4. Architecture and technology

Python 3.11+, Typer (CLI only), Pydantic v2 (configuration and argument validation), ruamel.yaml (safe parsing, round-trip edits where needed), Rich, pytest, pipx. Textual is future work. Package resources in the wheel; expose `qnx = qnx_cli.cli:main`.

Four boundaries: CLI presentation; provisioning (`up`); execution environment (native or Lima); strategy engine (discover, resolve, validate, invoke). Provisioning is sequential and may perform multiple setup operations; build/deploy/run/clean each invoke exactly one strategy. No action pipelines or implicit chaining. Strategies are ordinary host-side Python functions and use the execution environment for guest tools. Project Python dependencies are explicit, never automatically installed.

```text
src/qnx_cli/
  __init__.py          # public context/result exports
  cli.py
  config.py
  contracts.py
  strategy.py         # discovery, trust, signature, invocation
  environment.py      # native and Lima execution
  provisioning/
    setup.py
    myqnx.py          # adapter to existing local implementation
    software_center.py
  templates/
    lima.yaml
    hello-world/qnx.yaml
    hello-world/main.c
  strategies/builtins/
    build/fixture.py
    build/qcc.py
    deploy/scp.py     # optional day one
    run/ssh.py        # optional day one
tests/
  test_strategy.py
  test_config.py
  test_environment.py
  test_provisioning.py
pyproject.toml
README.md
STATUS.md
```

Do not create empty modules for deferred features. Use package resources rather than assuming a source checkout.

## 5. Configuration

```yaml
version: 1
project:
  name: hello-world
toolchain:
  sdp: "8.0"
  architecture: aarch64le
build:
  strategy: qcc
  args:
    source: main.c
    output: build/hello
```

Find nearest ancestor containing `qnx.yaml`; fail clearly if absent for project commands. `up` works without a project. Validate top-level fields with Pydantic, reject unknown fields and malformed YAML. Strategy args remain a mapping until effective strategy is selected. Precedence: signature defaults < shared `qnx.yaml` < `.qnx/config/local.yaml` < explicit CLI overrides. Merge argument keys, replace individual values (not recursive arbitrary nested merges). If strategy selection changes, discard lower-layer arguments belonging to a different strategy; validate against the effective signature. Document this rule and test it. Local config and build outputs are gitignored. No argument manifests or registry files.

Use a user-local environment record (e.g. `~/.config/qnx/environment.yaml` on Unix; platform-appropriate location later) with backend, instance name, SDP version/root, environment script path and guest architecture. No credentials. One reusable environment initially; refuse incompatible project SDP requirements rather than silently switching. Write atomically after verification. Project target architecture is distinct from guest CPU architecture.

## 6. Strategy contract

```python
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

@dataclass
class StrategyContext:
    project_root: Path
    config: ProjectConfig
    environment: BuildEnvironment | None
    action: str
    strategy: str
    target: TargetConfig | None = None

@dataclass
class StrategyResult:
    success: bool
    message: str = ""
    artifacts: list[Path] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)
```

Types referenced above are implemented in their respective modules; use forward annotations/TYPE_CHECKING as needed. Context environment is optional for fixtures. Strategies requiring SDP call a helper that raises a clear setup error if absent.

Discover `strategies/builtins/<action>/<name>.py` and `<project>/.qnx/strategies/<action>/<name>.py`; project overrides same action/name completely. List paths without imports. Validate names, reject path traversal and symlinks escaping the trusted root. Load only selected strategy after approval. Use unique module names; no implicit sys.path mutation or dependency installs. Trust prompt before import or annotation evaluation, including inspect/help/config validation that loads code. For day one require explicit per-invocation approval or `--trust-project` for noninteractive use; no persistent trust database necessary. Explain that project code executes with user permissions, not sandboxed.

`run(context: StrategyContext, *, ...) -> StrategyResult` is the only strategy entry point. Reject async functions, variadic parameters, untyped parameters, extra positional parameters and invalid return contract. Use `inspect.signature` and `typing.get_type_hints(include_extras=True)` after trust. Required means no default; nullable does not imply optional. Use per-parameter `TypeAdapter(annotation).validate_python(value)` including defaults; deep-copy mutable defaults or reject them initially. Support primitives, Path, Literal and Annotated constraints; document coercion. Reject unknown keys before invoking. Validate all arguments then call `run(context, **validated)` internally; this expands explicitly declared keyword parameters and is not a variadic strategy interface. No dynamic Pydantic models unless a concrete need emerges. Docstrings supply description; parameter documentation is optional initially.

CLI overrides use repeatable `--arg name=value`, split at first equals, reject duplicates, parse values with safe YAML scalar/collection parsing, document quoting and null/boolean behavior. CLI-owned flags remain distinct. `strategy inspect` prints name, type, required/default and docstring; `strategy list` never imports project code. Errors identify action, strategy and argument without exposing sensitive values. Return nonzero on failure, 130 on interruption; no traceback by default. Validate returned result and artifact existence before reporting successful build.

## 7. Execution environment

Minimal protocol: `run(argv, *, cwd=None)` and `run_qnx(argv, *, cwd=None)` return a process result with exit status; stream output for normal commands, capture only for probes. Native uses subprocess argument arrays; Lima uses `limactl shell INSTANCE -- ...` with guest cwd and paths. Verify exact syntax against installed Lima. For day one require same absolute project path in host and guest (explicit writable mount), or fail with instructions; avoid guessing arbitrary argument path translations. Verify mount by writing a temporary probe and reading it from both sides. Keep SDP and license in guest storage, not host mounts.

Load the actual SDP environment script inside the execution environment for every QNX command. A controlled POSIX wrapper can use `bash -c 'source "$1" && shift && exec "$@"' qnx-wrapper SCRIPT COMMAND ARG...`; use positional arguments, never interpolate untrusted values into shell text. Set cwd independently or via a positional wrapper. Verify script exists and QNX_HOST/QNX_TARGET point to the intended installation. Never source guest environment into macOS Python. Use the same guest user for activation and compilation. Handle interrupts and child cleanup; document that guest process cancellation requires real testing. Do not claim robust remote cancellation before verified.

## 8. Provisioning: qnx up

Host detection -> environment selection -> existing SDP probe -> prerequisites -> account authentication -> QSC acquisition/install -> entitlement resolution/activation -> baseline install -> compiler smoke test -> save environment. Implement ordinary `ensure_*` functions, no workflow framework. Separate prompts from operations for later noninteractive use. Probe real state on each rerun; resume safely without deleting existing installations. Use manual fallback for installer path, key and existing SDP root. If an existing compatible SDP compiles, skip authentication and installation.

Use official QSC installer for the execution OS/architecture, not the macOS host. Reuse existing scraping for authenticated download links and key lookup when needed. Verify official origin/redirects and published checksums/signatures where available; never disable TLS. Use private temporary files, clean up sessions and secrets, avoid raw HTML dumps. QSC supports `@options_file` with one argument per line [1]; investigate using mode 0600 files inside the execution environment for credentials/key rather than exposing them in process arguments. Delete on exit, redact logs, do not persist passwords. Respect interactive consent and account terms.

Use official QSC documentation [1,3] to establish exact installed-version syntax for metadata mirror, license list/sync/add, baseline selection, destination and verification. Discover actual available baseline/package identifiers; do not guess them. Pin the verified baseline in documentation. Avoid `-cleanInstall` and destructive repair by default. Verify actual compilation, not just installation directory presence. Fail with stage-specific diagnostic and retry guidance. `qnx doctor` reports host/guest, backend, mount, SDP root/version and compiler probe; no secrets.

## 9. First project and built-in strategies

`qnx init hello-world` creates the config above, `.gitignore` and `main.c` without overwriting existing files.

```c
#include <stdio.h>
int main(void) {
    puts("Hello from QNX!");
    return 0;
}
```

`qcc` strategy accepts `source: Path = Path("main.c")`, `output: Path = Path("build/hello")`; derive architecture from project toolchain (one source of truth). Resolve project-relative paths, ensure output directory exists, invoke `qcc -V gcc_ntoaarch64le main.c -o build/hello` for AArch64, or verified x86-64 variant for x86 targets. Check actual variants using `qcc -V`. Use the selected execution backend, return artifact path on success. Verify ELF architecture and compiler provenance; ELF alone does not prove QNX compatibility. No artifact database. Fixture strategy creates a text file and works with no SDP. CMake and Make follow after the first build.

Optional target support: named targets in YAML with host, user, architecture, optional port; select explicitly or use a single configured target. SCP deploy accepts source and destination, SSH run accepts executable. Use host-side SSH/SCP when host can reach target and artifact is mounted. Preserve host-key checks; validate target architecture, quote remote paths safely (SSH remote commands may use a shell), no implicit build or deploy. QNX target must have SSH enabled. Report actual remote exit status. qconn remains a later strategy. No automatic target VM provisioning on day one.

## 10. Command scope

| Priority | Commands |
|---|---|
| P0 | `qnx up`, `qnx init`, `qnx build`, minimal `qnx doctor` |
| P1 | `qnx strategy list`, `qnx strategy inspect ACTION NAME`, `qnx deploy`, `qnx run` |
| Next | `qnx clean`, `qnx env`, `qnx config show`, `qnx target list/select`, `qnx shell`, `qnx down` |
| Later | debug, logs, test, BSP/image, virtual QNX targets, Textual TUI |

`qnx shell` should open the actual build environment with SDP loaded; useful escape hatch. `qnx down` stops managed VM without deleting data. Windows native/WSL2 and Linux ARM are future backend investigations; report unsupported combinations clearly. Do not promise all OS support until tested.

## 11. Eight-hour sprint (engineering time, not download duration)

| Time | Deliverable | Exit gate |
|---|---|---|
| 0–1h | Inspect repo; license and Lima spike; start downloads; locate fallback SDP | Credible compiler path; record blockers |
| 1–2.25h | Package, config, fixture, discovery, trust, signature validation | Fixture and project override pass |
| 2.25–3h | Native/Lima execution boundary | Actual compiler probe or documented fallback |
| 3–5h | `up` reuse path, existing scraper adapter, QSC flow | Reuse verified SDP; fresh provisioning if feasible |
| 5–6h | `init`, qcc strategy, real compile | Genuine QNX artifact |
| 6–7h | Optional deploy/run or fix provisioning | Real target output if available |
| 7–8h | Tests, pipx install, README and status | Repeatable demo from installed CLI |

If compiler path becomes available early, implement real build immediately rather than waiting for hour five. If fresh installation is blocked, prioritize existing SDP reuse and real build; if no working SDP is available, report day-one gate unmet. Do not sacrifice trust or credential safety to meet the clock. Drop P1 commands before cutting P0 verification.

## 12. Tests and acceptance

- [ ] Installed wheel exposes `qnx --help` and packaged templates outside repo.
- [ ] Fixture runs without QNX; project override changes signature/defaults and wins.
- [ ] Required, invalid, unknown and duplicate arguments fail before invocation; precedence and strategy-switch behavior tested.
- [ ] Untrusted project code is not imported (sentinel test); explicit approval works.
- [ ] Native subprocess and Lima command construction tested; real mount/cwd verified for any claimed Lima support.
- [ ] Existing SDP detected; repeated `up` skips reinstall; failed stage retries safely (mock tests plus real run where possible).
- [ ] `doctor` reports actionable failures without secrets.
- [ ] `init` does not overwrite; `build` produces genuine QNX executable; compiler failure returns nonzero.
- [ ] Fresh QSC installation and activation tested if claimed; record actual entitlement flow without key.
- [ ] Apple Silicon translated build tested if claimed; record macOS/Lima/guest/QSC/SDP versions.
- [ ] Optional deployment and execution verified on actual QNX target, not mock.

Use pytest unit tests with temporary projects and fake subprocess runner; opt-in integration tests for actual installation/compiler/target. Never run account or installation operations in default test suite. Record exact successful commands and sanitized evidence in STATUS.md.

## 13. After day one

Days 2–3: reliable fresh onboarding, platform matrix, retries, secret handling, noninteractive provisioning and Lima compatibility. Days 4–5: CMake/Make, clean, named targets, deployment/run reliability. Week 2: Windows investigation, multiple SDP environments, configuration provenance, shell completion, CI and distribution. Later: QNX virtual targets, debug/logs/BSP and TUI. These are proposed sequencing targets, not commitments.

## 14. Sources and limitations

Official documentation consulted 10 December 2026:

1. QNX Software Center CLI reference: https://www.qnx.com/developers/docs/qsc/com.qnx.doc.qsc.user_guide/topic/commandline_qsc.html
2. SDP 8 developer setup and entitlement prerequisites: https://www.qnx.com/developers/docs/8.0/com.qnx.doc.qnxsdp.quickstart/topic/install_host.html
3. QSC unattended installation: https://www.qnx.com/developers/docs/qsc/com.qnx.doc.qsc.inst_larg_org/topic/create_headless_installation_linux_macos.html
4. SDP 8 GA release notes (check newer release-specific requirements locally): https://qnx.com/developers/docs/relnotes8.0/com.qnx.doc.release_notes/topic/sdp8_rn.html
5. Lima multi-architecture modes: https://lima-vm.io/docs/config/multi-arch/
6. Apple Intel binaries in Linux VMs: https://developer.apple.com/documentation/virtualization/running-intel-binaries-in-linux-vms
7. Non-commercial access: https://qnx.com/products/everywhere/
8. Non-commercial license agreement: https://www.qnx.com/legal/licensing/non_commercial.html
9. Lima VM drivers: https://lima-vm.io/docs/config/vmtype/

This plan supersedes v0.3 for implementation sequencing and adds provisioning/execution boundaries while preserving the typed strategy architecture. Proposed choices include per-invocation trust, same-path mounts, single environment, qcc first and SSH/SCP first. Local code, actual account behavior, VM compatibility and toolchain have not been inspected or executed in preparing this document. Treat the code fragments as implementation guidance, not tested production code. Resolve exact installer syntax and license behavior during the initial spike.
