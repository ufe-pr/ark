"""Command-line interface for building QNX projects."""

import logging
import sys
from contextlib import contextmanager
from importlib.resources import files
from pathlib import Path, PurePosixPath
from typing import Annotated

import typer
from ruamel.yaml import YAML

from .config import ConfigError, find_project_root, load_project_config, resolve_action
from .contracts import StrategyContext, StrategyError
from .environment import BuildEnvironment, EnvironmentError, host_description, read_environment, run
from .provisioning import myqnx, software_center
from .provisioning.setup import LimaSelection, MissingSdp, create_lima, ensure_environment, probe_compiler
from .provisioning.wizard import Wizard
from .strategy import StrategyRef, list_strategies, load_strategy, parse_cli_args, resolve_strategy
from .targets import select_target

app = typer.Typer(no_args_is_help=True, pretty_exceptions_enable=False)
strategies = typer.Typer(no_args_is_help=True)
app.add_typer(strategies, name="strategy")

TrustOption = Annotated[
    bool, typer.Option("--trust-project", help="Allow project strategies and build scripts to run with your user permissions.")
]
ArgOption = Annotated[list[str] | None, typer.Option("--arg", help="Set a strategy argument as name=YAML.")]
StrategyOption = Annotated[str | None, typer.Option(help="Override the configured strategy.")]
TargetOption = Annotated[str | None, typer.Option(help="Select a target from qnx.yaml.")]


@contextmanager
def report_errors():
    try:
        yield
    except (KeyboardInterrupt, typer.Abort):
        typer.echo("Canceled.", err=True)
        raise typer.Exit(130) from None
    except (ConfigError, EnvironmentError, StrategyError, OSError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from None


@app.command()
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


@app.command()
def init(directory: Annotated[Path, typer.Argument(help="Directory for the new project.")]) -> None:
    """Create a hello-world QNX project."""
    with report_errors():
        destination = directory.absolute()
        if destination.exists() or destination.is_symlink():
            raise ConfigError(f"{directory} already exists. Choose a new project directory.")
        template = files("qnx_cli").joinpath("templates", "hello-world")
        yaml = YAML(typ="safe")
        config = yaml.load(template.joinpath("qnx.yaml").read_text(encoding="utf-8"))
        config["project"]["name"] = destination.name
        yaml.default_flow_style = False
        destination.mkdir()
        with (destination / "qnx.yaml").open("x", encoding="utf-8") as stream:
            yaml.dump(config, stream)
        for template_name, output_name in (("main.c", "main.c"), ("gitignore", ".gitignore")):
            with (destination / output_name).open("xb") as output:
                output.write(template.joinpath(template_name).read_bytes())
        typer.echo(f"Created {directory}.")


@app.command()
def build(
    arg: ArgOption = None,
    strategy: StrategyOption = None,
    trust_project: TrustOption = False,
) -> None:
    """Run one build strategy for the current QNX project."""
    _invoke_action("build", arg, strategy, trust_project)


@app.command()
def deploy(
    arg: ArgOption = None,
    strategy: StrategyOption = None,
    target: TargetOption = None,
    trust_project: TrustOption = False,
) -> None:
    """Deploy an existing artifact to a QNX target."""
    _invoke_action("deploy", arg, strategy, trust_project, target)


@app.command("run")
def run_target(
    arg: ArgOption = None,
    strategy: StrategyOption = None,
    target: TargetOption = None,
    trust_project: TrustOption = False,
) -> None:
    """Run a previously deployed executable on a QNX target."""
    _invoke_action("run", arg, strategy, trust_project, target)


def _invoke_action(
    name: str,
    args: list[str] | None,
    strategy: str | None,
    trust_project: bool,
    target_name: str | None = None,
) -> None:
    with report_errors():
        project = find_project_root()
        config = load_project_config(project)
        action = resolve_action(config, name, strategy=strategy, overrides=parse_cli_args(args or []))
        target = select_target(config, target_name) if name in ("deploy", "run") else None
        ref = resolve_strategy(project, name, action.strategy)
        runs_build_scripts = name == "build" and ref.name in ("cmake", "make") and not ref.is_project
        approved = _trust(ref, trust_project, runs_build_scripts=runs_build_scripts)
        if runs_build_scripts and not approved:
            raise StrategyError(f"{ref.label} runs project build scripts. Approve this invocation with --trust-project.")
        selected = load_strategy(ref, trust_project=approved)
        environment = read_environment() if name == "build" else None
        context = StrategyContext(project, config, environment, name, action.strategy, target)
        result = selected.invoke(context, action.args)
        if not result.success:
            typer.echo(f"Error: {result.message or f'{ref.label} failed.'}", err=True)
            code = result.data.get("exit_code")
            raise typer.Exit(code if type(code) is int and 1 <= code <= 255 else 1)
        if result.message:
            typer.echo(result.message)
        for artifact in result.artifacts:
            typer.echo(str(project / artifact))


@app.command()
def doctor() -> None:
    """Report the host, build environment, mount and compiler status."""
    typer.echo(f"Host {host_description()}")
    with report_errors():
        environment = read_environment()
        if environment is None:
            raise EnvironmentError("No verified build environment. Run qnx up.")
        typer.echo(f"Backend {environment.backend}" + (f" ({environment.instance})" if environment.instance else ""))
        typer.echo(f"SDP {environment.sdp} at {environment.root}")
        result = run(environment.instance, ["uname", "-sm"], capture=True)
        if result.returncode or not result.stdout.strip():
            raise EnvironmentError("Build environment is unreachable. Run qnx up.")
        typer.echo(f"Build host {result.stdout.strip()}")
        cwd = Path.cwd().resolve()
        environment.verify_mount(cwd)
        if environment.instance:
            typer.echo(f"Read/write mount verified at {cwd}")
        compiler = probe_compiler(environment)
        typer.echo(f"Verified qcc GCC {compiler}")


def _optional_project() -> Path | None:
    try:
        return find_project_root()
    except ConfigError:
        return None


def _trust(ref: StrategyRef, explicit: bool, *, runs_build_scripts: bool = False) -> bool:
    if (ref.is_project or runs_build_scripts) and not explicit and sys.stdin.isatty():
        subject = f"the project's {ref.name} build scripts" if runs_build_scripts else str(ref.path)
        return typer.confirm(f"Run {subject} with your user permissions?", default=False)
    return explicit


@strategies.command("list")
def show_strategies() -> None:
    """List strategies without importing their Python modules."""
    with report_errors():
        for item in list_strategies(_optional_project()):
            typer.echo(f"{item.label} ({'project' if item.is_project else 'built-in'})  {item.path}")


@strategies.command("inspect")
def inspect_strategy(action: str, name: str, trust_project: TrustOption = False) -> None:
    """Show a strategy's description and typed arguments."""
    with report_errors():
        ref = resolve_strategy(_optional_project(), action, name)
        strategy = load_strategy(ref, trust_project=_trust(ref, trust_project))
        typer.echo(ref.label)
        if strategy.description:
            typer.echo(strategy.description)
        for parameter in strategy.parameters:
            requirement = "required" if parameter.required else f"default {parameter.default!r}"
            annotation = getattr(parameter.annotation, "__name__", str(parameter.annotation))
            typer.echo(f"  {parameter.name}  {annotation}  {requirement}")


def main() -> None:
    app()
