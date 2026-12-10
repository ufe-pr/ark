from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from qnx_cli import StrategyContext, StrategyResult
from qnx_cli.compiler import VARIANTS
from qnx_cli.project_build import project_output, project_toolchain, run_build_tool, verify_build_output


def run(
    context: StrategyContext,
    *,
    build_dir: Path = Path("build/cmake"),
    artifact: Path = Path("hello"),
    build_type: Literal["Debug", "Release", "RelWithDebInfo", "MinSizeRel"] = "Debug",
    target: str | None = None,
) -> StrategyResult:
    """Configure and build a CMake project with the QNX qcc and q++ toolchain."""
    root = context.project_root.resolve()
    if not (root / "CMakeLists.txt").is_file():
        return StrategyResult(False, "Place a CMakeLists.txt at the project root.")
    if target is not None and (not target or target.startswith("-")):
        return StrategyResult(False, "Choose a CMake target name.")
    architecture = context.config.toolchain.architecture
    directory = project_output(root, build_dir / architecture)
    output = (directory / artifact).resolve()
    if not output.is_relative_to(directory) or output == directory:
        return StrategyResult(False, "Choose an artifact path inside the CMake build directory.")
    environment = project_toolchain(context)
    directory.mkdir(parents=True, exist_ok=True)
    toolchain = directory / "qnx-toolchain.cmake"
    toolchain_contents = files("qnx_cli").joinpath("templates", "cmake", "qnx.cmake").read_bytes()
    with TemporaryDirectory(prefix=".qnx-toolchain-", dir=directory) as temporary:
        staged = Path(temporary, toolchain.name)
        staged.write_bytes(toolchain_contents)
        staged.replace(toolchain)

    cmake = [
        "env", f"QNX_CMAKE_ARCH={architecture}", f"QNX_CMAKE_VARIANT={VARIANTS[architecture]}", "cmake",
    ]
    run_build_tool(
        environment, root,
        [*cmake, "-S", str(root), "-B", str(directory), "-G", "Unix Makefiles",
         f"-DCMAKE_TOOLCHAIN_FILE={toolchain}", f"-DCMAKE_BUILD_TYPE={build_type}"],
        "CMake configure",
    )
    command = [*cmake, "--build", str(directory)]
    if target is not None:
        command.extend(["--target", target])
    run_build_tool(environment, root, command, "CMake build")
    return verify_build_output(root, output, architecture)
