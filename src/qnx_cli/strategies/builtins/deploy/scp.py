import os
from pathlib import Path

from qnx_cli import StrategyContext, StrategyResult
from qnx_cli.compiler import verify_executable
from qnx_cli.contracts import StrategyError
from qnx_cli.environment import EnvironmentError, run as run_process
from qnx_cli.targets import remote_path, ssh_endpoint, ssh_file_options


def run(
    context: StrategyContext, *, source: Path = Path("build/hello"), destination: str
) -> StrategyResult:
    """Copy an existing QNX executable to a target using OpenSSH SCP over SFTP."""
    endpoint, port = ssh_endpoint(context, scp=True)
    destination = remote_path(destination)
    root = context.project_root.resolve()
    artifact = (root / source).resolve()
    if not artifact.is_relative_to(root) or not artifact.is_file() or not os.access(artifact, os.X_OK):
        return StrategyResult(False, "Choose an existing executable inside the project. Run qnx build first.")
    try:
        verify_executable(artifact, context.architecture)
        result = run_process(
            None, ["scp", "-s", "-p", "-P", port, *ssh_file_options(context),
                   "--", str(artifact), f"{endpoint}:{destination}"],
            cwd=root,
        )
    except (EnvironmentError, OSError) as exc:
        raise StrategyError(str(exc)) from None
    if result.returncode:
        return StrategyResult(
            False, f"SCP exited with status {result.returncode}.", data={"exit_code": result.returncode}
        )
    return StrategyResult(True, f"Deployed {artifact.name} to {endpoint}:{destination}.")
