from pathlib import Path
import re
from typing import Annotated

from pydantic import Field

from qnx_cli import StrategyContext, StrategyResult
from qnx_cli.contracts import StrategyError
from qnx_cli.project_build import project_toolchain


def run(context: StrategyContext, *, symbols: Path, pid: Annotated[int, Field(gt=1)]) -> StrategyResult:
    """Attach QNX GDB through qconn, print thread backtraces, and detach."""
    connection = context.connection
    if (
        connection is None or connection.kind != "qconn" or connection.host is None
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*", connection.host)
    ):
        raise StrategyError("Configure a qconn connection with a hostname or IPv4 address.")
    debugger = {"x86_64": "ntox86_64-gdb", "aarch64le": "ntoaarch64-gdb"}.get(context.architecture)
    if debugger is None:
        raise StrategyError("Configure the target architecture for GDB.")
    symbols = (context.project_root / symbols).resolve()
    if not symbols.is_file():
        raise StrategyError(f"Debug symbols are missing: {symbols}.")
    environment = project_toolchain(context)
    remote = f"{connection.host}:{connection.port or 8000}"
    result = environment.run_qnx([
        debugger, "--batch", "--nx", "--se", str(symbols),
        "-ex", f"target qnx {remote}", "-ex", f"attach {pid}",
        "-ex", "thread apply all backtrace", "-ex", "detach",
    ], cwd=context.project_root)
    if result.returncode:
        return StrategyResult(False, f"GDB exited with status {result.returncode}.",
                              data={"exit_code": result.returncode})
    return StrategyResult(True, f"Captured backtraces from process {pid} on {remote}.")
