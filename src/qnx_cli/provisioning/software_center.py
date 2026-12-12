"""Install and operate QNX Software Center inside the selected build environment."""

import json
import re
from importlib.resources import files
from pathlib import Path, PurePosixPath
from time import monotonic, sleep

from ..environment import BuildEnvironment, EnvironmentError, run

_PACKAGE_ROW = re.compile(r"(?m)^([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)\s*$")

_CHECK_QSC = r'''
for root in "$HOME/qnx" "$HOME/qnxinstall" /opt/qnx /mnt/lima-*/qsc; do
    path="$root/qnxsoftwarecenter/qnxsoftwarecenter_clt"
    if [ -x "$path" ]; then
        realpath -- "$path"
        exit
    fi
done
'''

_RUN_INSTALLER = r'''
# The enclosed QSC installer inherits this function. Leave its pager attached to the terminal.
echo() {
    if [[ $# == 1 ]]; then
        case "$1" in
            "Installing QNX Software Center into "*|"User configuration is stored in "*) return 0 ;;
        esac
    fi
    builtin echo "$@"
}
export -f echo
exec bash "$@"
'''

_AMD64_SOURCES = r'''
set -e
. /etc/os-release
case "$ID:$VERSION_CODENAME" in
    debian:bookworm|ubuntu:jammy) ;;
    *)
        echo "Automatic amd64 runtime setup requires Debian 12 or Ubuntu 22.04." >&2
        exit 1
        ;;
esac
sudo dpkg --add-architecture amd64
if [ "$ID" = ubuntu ]; then
    sudo sed -i -E 's@^deb (https?://ports\.ubuntu\.com/)@deb [arch=arm64] \1@' /etc/apt/sources.list
    printf '%s\n' \
        'deb [arch=amd64] https://archive.ubuntu.com/ubuntu jammy main universe' \
        'deb [arch=amd64] https://archive.ubuntu.com/ubuntu jammy-updates main universe' \
        'deb [arch=amd64] https://security.ubuntu.com/ubuntu jammy-security main universe' |
        sudo tee /etc/apt/sources.list.d/qnx-amd64.list >/dev/null
fi
'''

def _install_apt_packages(instance: str | None, packages: list[str]) -> None:
    for arguments in (["update"], ["install", "-y", "--no-install-recommends", *packages]):
        deadline = monotonic() + 180
        while True:
            result = run(
                instance, ["sudo", "env", "LC_ALL=C", "DEBIAN_FRONTEND=noninteractive", "NEEDRESTART_MODE=l",
                           "apt-get", *arguments], capture=True,
            )
            if not result.returncode:
                break
            # The package lists and dpkg database use different APT locks.
            if "Could not get lock" not in result.stderr or monotonic() >= deadline:
                details = "\n".join((result.stderr or result.stdout).strip().splitlines()[-8:])
                raise EnvironmentError(f"APT {arguments[0]} failed while preparing the build VM.\n{details}")
            sleep(2)


def build_home(instance: str | None) -> PurePosixPath:
    result = run(instance, ["bash", "-c", 'printf "%s" "$HOME"'], capture=True)
    home = PurePosixPath(result.stdout.strip())
    if result.returncode or not home.is_absolute() or home == PurePosixPath("/"):
        raise EnvironmentError("Could not determine the build user's home directory.")
    return home


def find_qsc(instance: str | None) -> str | None:
    result = run(instance, ["bash", "-c", _CHECK_QSC], capture=True)
    if result.returncode:
        raise EnvironmentError("Could not check for QNX Software Center in the build environment.")
    return result.stdout.strip() or None


def check_destination(instance: str | None, destination: str) -> None:
    result = run(
        instance, ["bash", "-c",
                   '[[ ! -e "$1" && ! -L "$1" ]] || '
                   '[[ -d "$1" && ! -L "$1" && ( -d "$1/.packages" || -z "$(ls -A -- "$1")" ) ]]',
                   "qnx-destination", destination],
        capture=True,
    )
    if result.returncode:
        raise EnvironmentError("Choose an empty SDP destination or a QSC installation directory to resume.")


def ensure_runtime(instance: str | None, architecture: str) -> None:
    if architecture != "aarch64":
        return
    loader = ["/lib64/ld-linux-x86-64.so.2", "--version"]
    registration = run(instance, ["test", "-f", "/proc/sys/fs/binfmt_misc/rosetta"], capture=True)
    if registration.returncode:
        raise EnvironmentError("Enable Rosetta binfmt in the AArch64 Lima instance or use x86-64 Linux.")
    if run(instance, loader, capture=True).returncode == 0:
        return
    configured = run(instance, ["bash", "-c", _AMD64_SOURCES], capture=True)
    if configured.returncode:
        details = "\n".join((configured.stderr or configured.stdout).strip().splitlines()[-8:])
        raise EnvironmentError(f"Could not configure the compiler runtime package sources.\n{details}")
    _install_apt_packages(instance, ["libc6:amd64", "libstdc++6:amd64", "zlib1g:amd64", "libncurses6:amd64"])
    if run(instance, loader, capture=True).returncode:
        raise EnvironmentError("The compiler runtime was installed but the x86-64 loader could not start.")


def ensure_checkout_tools(instance: str) -> None:
    required = ["sshfs", "make", "cmake"]
    missing = [tool for tool in required if run(instance, ["which", tool], capture=True).returncode]
    if missing:
        _install_apt_packages(instance, missing)


def install_qsc(instance: str | None, installer: Path, home: PurePosixPath) -> str:
    # Keep Makeself's extraction quiet. The enclosed installer still owns the license prompt.
    arguments = ["--quiet", "--", "disable-auto-start", str(home / "qnx")]
    launch = ["bash", "-c", _RUN_INSTALLER, "qnx-installer"]
    if instance is None:
        result = run(None, [*launch, str(installer.resolve()), *arguments])
    else:
        staged = run(instance, ["mktemp", "-d", "/tmp/qnx-wizard.XXXXXX"], capture=True)
        directory = staged.stdout.strip()
        if staged.returncode or not directory.startswith("/tmp/qnx-wizard.") or "/" in directory[len("/tmp/"):]:
            raise EnvironmentError("Could not allocate a private installer directory in the guest.")
        guest_installer = directory + "/qsc.run"
        try:
            with installer.open("rb") as stream:
                copied = run(
                    instance, ["bash", "-c", 'umask 077; cat > "$1"', "qnx-copy", guest_installer],
                    stdin=stream, capture=True,
                )
            if copied.returncode:
                raise EnvironmentError("Could not transfer the verified QSC installer into the guest.")
            result = run(instance, [*launch, guest_installer, *arguments])
        finally:
            run(instance, ["python3", "-c", "import shutil, sys; shutil.rmtree(sys.argv[1])", directory], capture=True)
    qsc = find_qsc(instance) if result.returncode == 0 else None
    if qsc is None:
        raise EnvironmentError("QNX Software Center setup did not finish. Rerun qnx up to resume.")
    return qsc


def qsc_command(
    instance: str | None,
    executable: str,
    stage: str,
    arguments: list[str],
    *,
    credentials: tuple[str, str] | None = None,
    license_key: str | None = None,
    probe: str = "",
) -> str:
    secret_values: list[str] = []
    if credentials:
        user, password = credentials
        arguments = [f"-myqnx.user={user}", f"-myqnx.password={password}", *arguments]
        secret_values.extend([password, user])
    if license_key:
        secret_values.append(license_key)
        if "-addLicenseKey" in arguments:
            arguments = [*arguments, license_key]

    script = files("qnx_cli").joinpath("provisioning", "qsc_runner.py").read_text(encoding="utf-8")
    result = run(
        instance, ["python3", "-c", script, executable], capture=True,
        input_text=json.dumps({
            "arguments": arguments, "secrets": secret_values, "probe": probe, "key": license_key or "",
        }),
    )
    if result.returncode:
        raise EnvironmentError(
            f"QSC {stage} failed (exit {result.returncode}). Check your account, license and guest QSC diagnostics."
        )
    return result.stdout.strip()


def installed_packages(environment: BuildEnvironment, qsc: str) -> set[str]:
    result = environment.run([qsc, "-destination", environment.root, "-offline", "-listInstalled"], capture=True)
    if result.returncode:
        raise EnvironmentError("Could not read the installed SDP package inventory from Software Center. Run qnx up.")
    return set(_PACKAGE_ROW.findall(result.stdout))


def missing_packages(
    environment: BuildEnvironment, required: dict[str, str],
) -> tuple[str | None, set[str], list[str]]:
    if not required:
        return None, set(), []
    qsc = find_qsc(environment.instance)
    installed = installed_packages(environment, qsc) if qsc else set()
    missing = [f"{name}/{version}" for name, version in required.items() if f"{name}/{version}" not in installed]
    return qsc, installed, missing


def install_packages(
    environment: BuildEnvironment, qsc: str, installed: set[str], missing: list[str],
    credentials: tuple[str, str],
) -> None:
    instance = environment.instance
    destination = ["-destination", environment.root]
    catalog = qsc_command(
        instance, qsc, "accessible catalog", [*destination, "-listAccessible"],
        credentials=credentials, probe="packages",
    )
    unavailable = sorted(set(missing).difference(catalog.splitlines()))
    if unavailable:
        raise EnvironmentError("Required QNX packages are unavailable: " + ", ".join(unavailable))

    installed_ids = {row.split("/", 1)[0] for row in installed}
    new = [row for row in missing if row.split("/", 1)[0] not in installed_ids]
    if new:
        qsc_command(
            instance, qsc, "package installation", [*destination, "-installPackage", ",".join(new)],
            credentials=credentials,
        )
    for row in missing:
        if row not in new:
            qsc_command(instance, qsc, f"package update for {row}", [*destination, "-updatePackage", row],
                        credentials=credentials)
    remaining = sorted(set(missing).difference(installed_packages(environment, qsc)))
    if remaining:
        raise EnvironmentError("QSC did not install the required QNX packages: " + ", ".join(remaining))
