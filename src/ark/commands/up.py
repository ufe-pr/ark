"""Set up a QNX build environment."""

import logging
import sys
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Annotated

import typer

from ..config import ConfigError, find_project_root, load_project_config
from ..environment import (
    EnvironmentError, InvalidEnvironmentRecord, lock_environment, read_environment, save_environment, selected_instance,
)
from ..provisioning import myqnx, software_center
from ..provisioning.setup import MissingSdp, locate_environment, probe_compiler, smoke_build, start_environment
from ..provisioning.wizard import Wizard
from .common import report_errors


def up(
    sdp_root: Annotated[str | None, typer.Option(help="Absolute SDP root in the build environment.")] = None,
    installer: Annotated[Path | None, typer.Option(help="Reuse a local copy of the official Linux QSC installer.")] = None,
    check_entitlement: Annotated[bool, typer.Option(help="Only check for deployed myQNX SDP 8 entitlements.")] = False,
    sign_in: Annotated[bool, typer.Option("--sign-in", help="Prompt for myQNX credentials even if saved.")] = False,
    save_credentials: Annotated[
        bool, typer.Option("--save-credentials/--no-save-credentials", help="Save newly entered myQNX credentials locally.")
    ] = False,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Show diagnostic setup steps.")] = False,
    quiet: Annotated[bool, typer.Option("--quiet", "-q", help="Hide routine setup progress.")] = False,
) -> None:
    """Reconcile the build environment declared by the current project."""
    with report_errors():
        if verbose and quiet:
            raise ConfigError("Choose either --verbose or --quiet.")
        level = logging.DEBUG if verbose else logging.WARNING if quiet else logging.INFO
        wizard = Wizard(level)
        if check_entitlement:
            if sdp_root is not None or installer is not None:
                raise ConfigError("Use --check-entitlement without build environment options.")
            credentials, entered = _myqnx_credentials(sign_in)
            with wizard.progress("Checking myQNX entitlements"):
                deployed, noncommercial = myqnx.check_entitlements(credentials)
            if not deployed:
                raise myqnx.MyQnxError("No deployed SDP 8 entitlement was verified. Check the myQNX License Manager.")
            if save_credentials and entered:
                _save_myqnx_credentials(credentials)
            typer.echo(f"Verified {deployed} deployed SDP 8 entitlement(s), including {noncommercial} non-commercial.")
            return

        config = load_project_config(find_project_root()).config
        requirements = config.build_environment
        instance = selected_instance(requirements.lima_instance)
        credentials = None
        entered = False

        def get_credentials() -> tuple[str, str]:
            nonlocal credentials, entered
            if credentials is None:
                credentials, entered = _myqnx_credentials(sign_in)
            return credentials

        with lock_environment(instance):
            try:
                existing = read_environment(instance)
            except InvalidEnvironmentRecord as exc:
                wizard.log.warning("%s  Searching for an installed SDK.", exc)
                existing = None
            with wizard.progress("Starting the QNX build environment"):
                architecture = start_environment(instance)
                if instance is not None:
                    software_center.ensure_checkout_tools(instance)
            try:
                environment = locate_environment(
                    instance, architecture, sdp_root, saved_root=existing.root if existing else None,
                )
            except MissingSdp:
                root = _provision_sdp(instance, architecture, installer, get_credentials, wizard)
                environment = locate_environment(instance, architecture, root)

            qsc, installed, missing_packages = software_center.missing_packages(environment, requirements.packages)
            if missing_packages and qsc is None:
                if not sys.stdin.isatty():
                    raise EnvironmentError(
                        "Software Center is required for " + ", ".join(missing_packages)
                        + ". Run ark up in a terminal to install it."
                    )
                _install_qsc(instance, installer, software_center.build_home(instance), get_credentials, wizard)
                qsc, installed, missing_packages = software_center.missing_packages(environment, requirements.packages)
            if missing_packages:
                if qsc is None:
                    raise EnvironmentError(
                        "Software Center is unavailable after setup. Rerun ark up to install " + ", ".join(missing_packages)
                    )
                with wizard.progress("Installing the required QNX packages"):
                    software_center.install_packages(environment, qsc, installed, missing_packages, get_credentials())
            with wizard.progress("Checking the QNX compiler"):
                compiler = probe_compiler(environment, config.toolchain.architecture)
                smoke_build(environment, config.toolchain.architecture)
            if existing != environment:
                save_environment(environment)
            if save_credentials and entered and credentials is not None:
                _save_myqnx_credentials(credentials)
        typer.echo(f"✓ Verified QNX SDP {requirements.sdp} (qcc GCC {compiler}).")


def _myqnx_credentials(sign_in: bool) -> tuple[tuple[str, str], bool]:
    credentials = None if sign_in else myqnx.saved_credentials()
    entered = credentials is None
    if credentials is None:
        if not sys.stdin.isatty():
            raise myqnx.MyQnxError("No usable saved myQNX credentials. Run the command in a terminal to sign in.")
        credentials = (typer.prompt("myQNX email").strip(), typer.prompt("myQNX password", hide_input=True))
        if not all(credentials):
            raise myqnx.MyQnxError("Provide both your myQNX email and password.")

    return credentials, entered


def _save_myqnx_credentials(credentials: tuple[str, str]) -> None:
    myqnx.persist_credentials(credentials)
    typer.echo("Saved myQNX credentials for future use.")


def _select_entitlement(entries: list[myqnx.LicenseEntry], wizard: Wizard) -> myqnx.LicenseEntry:
    if len(entries) == 1:
        return entries[0]
    names = [myqnx.entitlement_name(entry) for entry in entries]
    if len(set(names)) == len(entries):
        return entries[wizard.choose("Choose an SDP 8 entitlement", names)]

    typer.echo("Some entitlements share a name. Use the key shown in myQNX to identify the one you want.")
    key = typer.prompt("License key", hide_input=True).strip()
    for entry in entries:
        if key == entry.license_key:
            return entry
    raise myqnx.MyQnxError("Choose a license key deployed to the signed-in myQNX account.")


def _install_qsc(
    instance: str | None, installer: Path | None, home: PurePosixPath,
    get_credentials: Callable[[], tuple[str, str]], wizard: Wizard,
) -> str:
    with wizard.progress("Preparing the QNX Software Center installer", done="QNX Software Center installer verified"):
        local = myqnx.prepare_installer(installer, get_credentials)
    typer.echo("Review the QNX Software Center license agreement when prompted.")
    qsc = software_center.install_qsc(instance, local, home)
    wizard.complete("QNX Software Center installed")
    return qsc


def _provision_sdp(
    instance: str | None, architecture: str, installer: Path | None,
    get_credentials: Callable[[], tuple[str, str]], wizard: Wizard,
) -> str:
    if not sys.stdin.isatty():
        raise EnvironmentError("Run ark up in a terminal to set up the missing SDP and approve any license steps.")
    home = software_center.build_home(instance)
    destination = str(home / "qnx800")
    software_center.check_destination(instance, destination)
    with wizard.progress("Preparing the compiler runtime", done="Compiler runtime ready"):
        software_center.ensure_runtime(instance, architecture)

    credentials = get_credentials()
    with wizard.progress("Checking myQNX entitlements"):
        entries = myqnx.deployed_entitlements(credentials)
    if not entries:
        raise myqnx.MyQnxError(
            "No deployed SDP 8 entitlement was verified. Accept and deploy the entitlement in myQNX, then rerun ark up."
        )
    selected = _select_entitlement(entries, wizard)
    key = selected.license_key
    if not key or any(char in key for char in "\r\n"):
        raise myqnx.MyQnxError("The selected SDP 8 entitlement has no usable license key.")
    typer.echo(f"Selected SDP entitlement: {myqnx.entitlement_name(selected)}")

    qsc = software_center.find_qsc(instance)
    if qsc is None:
        qsc = _install_qsc(instance, installer, home, get_credentials, wizard)

    def qsc_stage(stage, arguments, *, auth=False, probe=""):
        wizard.log.debug("QSC %s", stage)
        return software_center.qsc_command(
            instance, qsc, stage, arguments, credentials=credentials if auth else None,
            license_key=key, probe=probe,
        )

    sync_failed = False
    with wizard.progress("Checking the QNX license", done="QNX license active"):
        active = qsc_stage("license check", ["-listLicenseKeys"], probe="license") == "active"
        qsc_stage("metadata mirror", ["-mirror"], auth=True)
        if not active:
            try:
                qsc_stage("license synchronization", ["-syncLicenseKeys"], auth=True)
            except EnvironmentError:
                sync_failed = True
            if qsc_stage("license check after synchronization", ["-listLicenseKeys"], probe="license") != "active":
                qsc_stage("activation", ["-addLicenseKey"], auth=True)
                if qsc_stage("activation verification", ["-listLicenseKeys"], probe="license") != "active":
                    raise EnvironmentError("QSC did not confirm activation. Check your deployed license before retrying.")
    if sync_failed:
        wizard.log.warning("License sync failed. QNX confirmed the selected entitlement is active.")

    with wizard.progress("Installing QNX SDP 8.0", done="QNX SDP 8.0 installed"):
        baseline = qsc_stage("accessible catalog", ["-listAccessible"], auth=True, probe="baseline")
        if baseline != "com.qnx.qnx800":
            raise EnvironmentError("QSC did not list an accessible SDP 8.0 baseline for this account.")
        qsc_stage(
            "baseline install",
            ["-destination", destination, "-installBaseline", baseline,
             "-setExperimentalEnabled=false", "-setDebugSymbolsEnabled=false"],
            auth=True,
        )
        qsc_stage("installation verification", ["-destination", destination, "-verifyInstallation"])
    return destination
