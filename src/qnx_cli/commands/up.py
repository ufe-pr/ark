"""Set up a QNX build environment."""

import logging
import sys
from pathlib import Path, PurePosixPath
from typing import Annotated

import typer

from ..config import ConfigError
from ..environment import BuildEnvironment, EnvironmentError
from ..provisioning import myqnx, software_center
from ..provisioning.setup import LimaSelection, MissingSdp, create_lima, ensure_environment
from ..provisioning.wizard import Wizard
from .common import report_errors


def up(
    instance: Annotated[str | None, typer.Option(help="Name of the existing Lima Linux instance.")] = None,
    sdp_root: Annotated[str | None, typer.Option(help="Absolute SDP root in the build environment.")] = None,
    installer: Annotated[Path | None, typer.Option(help="Reuse a local copy of the official Linux QSC installer.")] = None,
    check_entitlement: Annotated[bool, typer.Option(help="Only check for deployed myQNX SDP 8 entitlements.")] = False,
    sign_in: Annotated[bool, typer.Option("--sign-in", help="Prompt for myQNX credentials even if saved.")] = False,
    no_save_credentials: Annotated[
        bool, typer.Option("--no-save-credentials", help="Keep newly entered myQNX credentials in memory for this invocation.")
    ] = False,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Show diagnostic setup steps.")] = False,
    quiet: Annotated[bool, typer.Option("--quiet", "-q", help="Hide routine setup progress.")] = False,
) -> None:
    """Set up and verify a QNX SDP 8.0 build environment."""
    with report_errors():
        if verbose and quiet:
            raise ConfigError("Choose either --verbose or --quiet.")
        level = logging.DEBUG if verbose else logging.WARNING if quiet else logging.INFO
        wizard = Wizard(level)
        if check_entitlement:
            if instance is not None or sdp_root is not None or installer is not None:
                raise ConfigError("Use --check-entitlement without build environment options.")
            credentials, entered = _myqnx_credentials(sign_in)
            with wizard.progress("Checking myQNX entitlements"):
                deployed, noncommercial = myqnx.check_entitlements(credentials)
            if not deployed:
                raise myqnx.MyQnxError("No deployed SDP 8 entitlement was verified. Check the myQNX License Manager.")
            _save_myqnx_credentials(credentials, entered, no_save_credentials)
            typer.echo(f"Verified {deployed} deployed SDP 8 entitlement(s), including {noncommercial} non-commercial.")
            return

        try:
            environment, compiler = _start_environment(instance, sdp_root, wizard)
        except MissingSdp as missing:
            use_existing = sdp_root is None and sys.stdin.isatty() and wizard.choose(
                "No QNX SDK detected",
                ["Install QNX SDP 8.0", "Use an existing QNX SDP installation"],
            ) == 1
            if use_existing:
                environment, compiler = _use_existing_sdp(missing.instance, wizard)
            else:
                destination = _provision_sdp(missing, installer, sign_in, no_save_credentials, wizard)
                with wizard.progress("Checking the QNX compiler"):
                    environment, compiler = ensure_environment(instance=missing.instance, sdp_root=destination)
        typer.echo(f"✓ Verified QNX SDP {environment.sdp} (qcc GCC {compiler}).")


def _use_existing_sdp(instance: str | None, wizard: Wizard) -> tuple[BuildEnvironment, str]:
    value = typer.prompt("SDK directory or path to qnxsdp-env.sh in the build environment").strip()
    path = PurePosixPath(value)
    if value.startswith("~/"):
        path = software_center.build_home(instance) / value[2:]
    if path.name == "qnxsdp-env.sh":
        path = path.parent
    with wizard.progress("Checking the existing QNX SDK"):
        try:
            return ensure_environment(instance=instance, sdp_root=str(path))
        except MissingSdp:
            raise EnvironmentError("No qnxsdp-env.sh was found at that location in the build environment.") from None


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


def _save_myqnx_credentials(credentials: tuple[str, str], entered: bool, no_save_credentials: bool) -> None:
    if entered and not no_save_credentials:
        myqnx.persist_credentials(credentials)
        typer.echo("Saved myQNX credentials for future use.")


def _start_environment(instance: str | None, sdp_root: str | None, wizard: Wizard) -> tuple[BuildEnvironment, str]:
    try:
        with wizard.progress("Checking the QNX build environment"):
            return ensure_environment(instance=instance, sdp_root=sdp_root)
    except LimaSelection as choice:
        if not sys.stdin.isatty():
            raise
        if choice.names:
            instance = choice.names[wizard.choose("Choose a build environment", choice.names)]
        else:
            instance = "qnx-dev"
            with wizard.progress("Creating the QNX build environment", done="QNX build environment created"):
                create_lima(instance)
        with wizard.progress("Checking the QNX build environment"):
            return ensure_environment(instance=instance, sdp_root=sdp_root)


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


def _provision_sdp(
    missing: MissingSdp, installer: Path | None, sign_in: bool, no_save_credentials: bool, wizard: Wizard
) -> str:
    if not sys.stdin.isatty():
        raise EnvironmentError("Run qnx up in a terminal to set up the missing SDP and approve any license steps.")
    instance = missing.instance
    home = software_center.build_home(instance)
    destination = missing.destination or str(home / "qnx800")
    software_center.check_destination(instance, destination)
    with wizard.progress("Preparing the compiler runtime", done="Compiler runtime ready"):
        software_center.ensure_runtime(instance, missing.architecture)

    credentials, entered = _myqnx_credentials(sign_in)
    with wizard.progress("Checking myQNX entitlements"):
        entries = myqnx.deployed_entitlements(credentials)
    if not entries:
        raise myqnx.MyQnxError(
            "No deployed SDP 8 entitlement was verified. Accept and deploy the entitlement in myQNX, then rerun qnx up."
        )
    _save_myqnx_credentials(credentials, entered, no_save_credentials)
    selected = _select_entitlement(entries, wizard)
    key = selected.license_key
    if not key or any(char in key for char in "\r\n"):
        raise myqnx.MyQnxError("The selected SDP 8 entitlement has no usable license key.")
    typer.echo(f"Selected SDP entitlement: {myqnx.entitlement_name(selected)}")

    qsc = software_center.find_qsc(instance)
    if qsc is None:
        with wizard.progress("Preparing the QNX Software Center installer", done="QNX Software Center installer verified"):
            local = myqnx.prepare_installer(installer, lambda: credentials)
        typer.echo("Review the QNX Software Center license agreement when prompted.")
        qsc = software_center.install_qsc(instance, local, home)
        wizard.complete("QNX Software Center installed")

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

    with wizard.installing_sdp():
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
