import shlex

from qnx_cli import StrategyContext, StrategyResult
from qnx_cli.contracts import StrategyError
from qnx_cli.environment import EnvironmentError, run as run_process
from qnx_cli.targets import remote_path, ssh_endpoint


def run(context: StrategyContext, *, executable: str) -> StrategyResult:
    """Run an existing executable on a QNX target through OpenSSH."""
    endpoint, port = ssh_endpoint(context)
    command = f"exec {shlex.quote(remote_path(executable))}"
    try:
        result = run_process(None, ["ssh", "-T", "-p", port, "--", endpoint, command], cwd=context.project_root)
    except EnvironmentError as exc:
        raise StrategyError(str(exc)) from None
    if result.returncode:
        return StrategyResult(
            False, f"SSH exited with status {result.returncode}.", data={"exit_code": result.returncode}
        )
    return StrategyResult(True)
