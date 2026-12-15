# CLI acceptance results

## December 15, 2026

The licensed hello-world walkthrough passed from a fresh, isolated Apple Silicon Lima inventory. `ark up` installed and verified QNX SDP 8.0 with qcc GCC 12.2.0. The generated project produced an x86-64 QNX ELF and created the QEMU disk with the relative SSH public-key path. With the Lima VM stopped, host QEMU booted the disk, the CLI transferred the executable, and `ark run` printed `Hello from QNX!` and exited zero.

Interrupting a separate SCP upload left a partial remote file. A retry restored the original executable byte for byte, preserved executable permissions, and ran successfully. The guest and build VM were stopped. A separate host QEMU check recovered and stopped a guest after process inspection failed and the PID file was removed.

On the same licensed SDK, a fresh settings directory containing a malformed environment record recovered through `ark up --sdp-root`. The SDK passed `doctor`, and `up` skipped the unused installer path. The disposable Lima VM was stopped afterward.

The `arkup` wheel installed with pipx. The Homebrew candidate installed from source using Python 3.13 with the already installed Lima and QEMU. Both installed executables passed 54 local acceptance tests, with two opt-in lifecycle tests skipped in those runs. The explicit `brew test` preflight reported outdated dependencies on the test machine. The equivalent scaffold check and acceptance suite passed through the Homebrew-installed executable.

## December 12, 2026

Tested a locally built wheel on Apple Silicon with macOS 27.2.1, Lima 2.3.1, Debian 12 with Rosetta, QNX Software Center 2.0.4, and host QEMU 11.1.4.

### Project trust verification

The local suite passed 56 tests with the two opt-in tests skipped. On the preserved shared SDK VM, `trust_project: false` blocked a Make build, `--trust-project` allowed the build to produce a QNX ELF, and the next invocation was blocked again. The same wheel ran the Rover target lifecycle without a trust flag, including host QEMU, deployment, and service replacement and recovery. The target and build VM were stopped afterward.

### End-to-end rerun

Both opt-in tests passed from fresh, isolated Lima inventories using the same rebuilt wheel. The custom-instance test completed in 11 minutes 25 seconds, including deliberate setup cancellation and retry, SDK package reconciliation, temporary checkout access, and the complete host QEMU service lifecycle. The shared-default test completed in 10 minutes 15 seconds and verified that two checkouts reused the same VM and disk. The local suite also reported 52 passed and two opt-in skips.

An earlier clean run exposed APT lock contention during the retry after setup cancellation. `ark up` now retries the package-manager lock directly. This requires no cloud-init check in the CLI.

| Live test | Preserved Lima instance | Lima inventory |
| --- | --- | --- |
| Custom lifecycle | `qnx-acceptance-ff74ea36c4` | `/tmp/qnx-a-50pn68u5` |
| Shared default | `qnx-dev` | `/tmp/qnx-a-pv9skv73` |

### Earlier verification

| Verification | Observed result |
| --- | --- |
| Local acceptance | 52 passed. The two opt-in live tests were skipped in the local run. |
| Shared default | Passed on an isolated `qnx-dev` instance. Two projects reused the same VM and disk. The second added its declared QEMU driver package. Both built and released their checkout access. The disk was preserved after `down`. |
| Custom instance and reconciliation | Observed initial cancellation, retry on the same VM, and a repeated healthy `up` that preserved the package file's timestamps and inode. Independent QSC inventories verified the pinned QEMU and Hypervisor Core packages, unchanged inventory across `doctor`, and installed packages preserved after rejection of version `999.0.0`. An unprovisioned named sibling remained unavailable. |
| SDK builds and checkout access | Repeated nested-directory builds and two concurrent build invocations produced QNX ELF files. A compiler error preserved the prior ELF. SIGINT returned 130 and terminated the guest Make process. The guest lost checkout access after each phase. A separate CMake smoke project also produced an x86-64 QNX ELF and released checkout access. |
| Host QEMU and runtime | Passed the target phase. The guest SDK created the disk image. Host QEMU booted it with Lima stopped. OpenSSH used a temporary identity and pinned host key. Deploy preserved executable mode and bytes at a remote path containing spaces. Run forwarded arguments and returned exit 23. |
| QNX services | Passed the live two-service workflow. Two staged releases had distinct IDs. The gateway reported the selected release after readiness, and telemetry samples increased while Lima was stopped. The v2 deployment retired both v1 processes. A readiness failure preserved the active release and a corrected retry succeeded. |

The live harness supplied the vendor agreement response. The shared-default test passed as a single run. The fresh custom run passed setup, package reconciliation, and the build and cancellation checks. Its earlier image fixture used an absolute public-key path that the vendor tool rejected. The corrected target phase then passed on the same VM and disk. The fixture uses a relative key path, quotes the OpenSSH known-hosts option, reads complete socket replies, and explicitly trusts the authored health action.

QEMU and the test VMs were stopped. The fresh custom VM is `qnx-acceptance-909f8ba5bf` in `/tmp/qnx-a-lkgpo0ik`. The shared `qnx-dev` is in `/tmp/qnx-a-xo0axk5n`. The earlier custom run is in `/tmp/qnx-a-h6xxl7fo`, and the early boot diagnostic VM is in `/tmp/qnx-a-nj5n8dyn`. Their disks remain available for inspection.

To make room for the rerun, the earlier custom VM's raw disk was converted to `disk.qcow2`. QEMU verified the archive and compared its contents byte for byte against the raw disk before the raw copy was removed. To restore the disk for Lima, run this from `/tmp/qnx-a-h6xxl7fo/qnx-acceptance-064adad294` with adequate free space.

```sh
test ! -e disk && qemu-img convert -f qcow2 -O raw disk.qcow2 disk
```

Physical boards, netboot, hardware-in-the-loop, Hypervisor guest execution, and native x86-64 Linux remain outside these runs. Package downgrades, license activation failure recovery, and CMake component recipes still need acceptance coverage.
