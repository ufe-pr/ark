# QNX CLI implementation status

## Live integration (10 December 2026)

- The workspace arrived without Git metadata. The plan and the existing myQNX scripts, installer and Lima templates were inventoried. There was no Git baseline for comparing local changes.

### Licensing and QSC

- Guest QSC `-version` reported 2.0.4:v202501021438. The local `-listLicenseKeys` probe exited 0. Its output was captured privately and yielded no recognizable SDP or non-commercial product label. Entitlement identity and account synchronization remain unverified.
- The existing `fetch_qsc_linux.py --list` discovered the live public QSC Linux release and its published checksum. The already-downloaded installer matched both the official MD5 and 104701288-byte size. No second download was needed. [Official installer metadata](https://www.qnx.com/download/feature.html?programid=79441).
- Guest QSC accepted a mode-0600 `@options_file` containing only `-version`. The local installed-root query returned baseline `com.qnx.qnx800/8.0.0.00141T202311271501L`. QSC `-verifyInstallation` exited 0 for that SDK.

### Lima and Rosetta

- The existing `qnx-builder` instance was stopped. It booted with the existing virtual machine configuration and SDK disk after host approval. macOS 27.2.1 arm64, Lima 2.3.1, VZ, Debian 12 aarch64. Rosetta binfmt was enabled and the guest had `libc6:amd64`. The workspace was mounted read/write over virtiofs at the same absolute path.
- Sourced `/mnt/lima-build-sdk/qnx800/qnxsdp-env.sh` and ran `qcc -V`. The compiler is a Linux x86-64 ELF and reported GCC 12.2.0 target variants `gcc_ntoaarch64le` and `gcc_ntox86_64`. The preprocessor reports `__QNX__ 800`. Both variants compiled the hello source in the shared project mount. `file` identified AArch64 and x86-64 PIE executables with interpreter `/usr/lib/ldqnx-64.so.2`. This establishes that the existing guest can build with the current license state.
- The sandbox can invoke an already-running guest but prints Lima boot-session permission diagnostics. Running Lima status and boot outside the sandbox established actual guest state.
- The experiment uses the existing Debian guest to preserve the working installation and license state. SDP 8.0 GA release notes list Ubuntu 20.04/22.04 and RHEL 9 for Linux development hosts. This Rosetta setup is experimental.

### Installed CLI

- Installed the CLI with `pipx install --python /opt/homebrew/bin/python3.13 .` in an isolated pipx directory. `qnx --help`, built-in discovery, and scaffold creation worked outside the checkout. From the mounted workspace, ran `qnx up` twice, `qnx init hello-world`, then `qnx doctor` and `qnx build` inside the project.
- The delivered `hello-world/build/hello` is an AArch64 QNX PIE with interpreter `/usr/lib/ldqnx-64.so.2`. SDP's `ntoaarch64-readelf -l -n` also reported a `QNX stack` note and build ID `fb3d3e40ecf14f2d2eff9c472631a475`.

## Decisions and open work

- The day-one build uses the working guest SDP and license state. The CLI's fresh provisioning remains an operator-run fallback documented in README. The separate onboarding experiment is recorded below.
- QSC documents `-mirror`, `-syncLicenseKeys`, `-listLicenseKeys`, and `-addLicenseKey`. Use `@options_file` to keep credentials out of command arguments. The fresh test found that QSC 2.0.4 can still write the password to diagnostic logs. Select a baseline from the account's accessible catalog.
- No compatible QNX runtime target was identified for this test. Deployment and execution on QNX remain open. Native x86-64 Linux execution and guest cancellation have no live coverage. The new Ubuntu Lima template passed schema validation.
- Official references [QSC CLI](https://www.qnx.com/developers/docs/qsc/com.qnx.doc.qsc.user_guide/topic/commandline_qsc.html), [QNX SDP release notes](https://qnx.com/developers/docs/relnotes8.0/com.qnx.doc.release_notes/topic/sdp8_rn.html), [Lima multi-architecture support](https://lima-vm.io/docs/config/multi-arch/).

## Automated tests and mocks

- `.venv/bin/python -m pytest -q` passed 46 tests, with the opt-in live integration skipped by default. This suite covers config precedence and validation, trust before import, CLI behavior, subprocess argument construction, atomic environment saves, and simulated failure and retry. The fixture writes text and does not exercise the SDK.
- The opt-in integration test passed against the running Lima guest. It built AArch64 and x86-64 QNX executables, exercised quoted paths with spaces and a semicolon, and confirmed that an intentional real compiler failure exited 1 without publishing an artifact.

## Fresh onboarding follow-up (10 December 2026)

- Created a separate `qnx-onboarding` VZ instance from the Ubuntu 22.04 template with a clean Ubuntu 22.04.5 LTS AArch64 image, an 18 GiB guest disk, a writable project mount and Rosetta binfmt. Installed amd64 runtime packages inside the new guest. The working `qnx-builder` guest and its license state were preserved.
- Reused the existing saved-credential loader and dashboard scraper in memory. Authentication succeeded and the dashboard showed one deployed non-commercial SDP 8 entitlement. The account, key and password are omitted from the record.
- After the operator accepted the bundled installer agreement, installed QSC 2.0.4 from the checksum-verified local installer into the new guest user's home. No SDK tree or activation files were imported from the working guest.
- Authenticated QSC `-mirror` and `-syncLicenseKeys` both exited 0, but `-listLicenseKeys` did not contain the selected entitlement. Authenticated `-addLicenseKey` using only the dashboard-matched key exited 0. The subsequent list showed the same entitlement active. This is the observed behavior for this account and QSC release.
- Passed credentials and key through guest-local mode-0600 QSC options files over stdin. Removed each file after its command. No secrets were written to the project or printed.
- Re-ran the existing authenticated downloader separately. The download followed HTTPS redirects from the official QNX site to `support7.qnx.com`, then matched the published MD5 and 104701288-byte size. The cached installer used for guest setup matched the same metadata.
- Re-ran the `qnx-builder` smoke build after activation in the new VM. The original guest still compiled successfully. The validation used a separate environment record.
- Installed the accessible `com.qnx.qnx800` baseline at `/home/ufedojo.guest/qnx800`. QSC listed `com.qnx.qnx800/8.0.0.00141T202311271501L` as the installed root and `-verifyInstallation` exited 0.
- A pipx-installed CLI ran `qnx up --instance qnx-onboarding --sdp-root /home/ufedojo.guest/qnx800`, `qnx doctor`, and `qnx build --arg output=build/hello-onboarding` with a separate environment record. `file` and SDP `ntoaarch64-readelf` verified an AArch64 QNX ELF with the QNX dynamic loader and stack note. The opt-in integration test passed against this new guest for both architectures and the real compiler failure case.
- The QSC log audit found the literal password in five diagnostic logs even though QSC was invoked through private options files. Redacted those copies and a license-key copy in one additional log. The audit confirmed zero remaining literal matches in the checked logs and zero leftover options files. The saved credentials file and the working guest's files were outside the cleanup scope.
