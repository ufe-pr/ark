import shlex

from qnx_cli import StrategyContext, StrategyResult
from qnx_cli.contracts import StrategyError
from qnx_cli.environment import EnvironmentError, run as run_process
from qnx_cli.targets import remote_path, ssh_endpoint, ssh_file_options


def run(context: StrategyContext, *, executable: str, argv: list[str] | None = None) -> StrategyResult:
    """Run an existing executable on a QNX target through OpenSSH."""
    endpoint, port = ssh_endpoint(context)
    command = "exec " + shlex.join([remote_path(executable), *(argv or [])])
    try:
        result = run_process(
            None, ["ssh", "-T", "-p", port, *ssh_file_options(context), "--", endpoint, command],
            cwd=context.project_root,
        )
    except EnvironmentError as exc:
        raise StrategyError(str(exc)) from None
    if result.returncode:
        return StrategyResult(
            False, f"SSH exited with status {result.returncode}.", data={"exit_code": result.returncode}
        )
    return StrategyResult(True)
