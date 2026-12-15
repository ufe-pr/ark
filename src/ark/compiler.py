"""QNX compiler variants and validation of dynamically linked artifacts."""

import struct
import tempfile
from pathlib import Path
from typing import BinaryIO

from .environment import BuildEnvironment, EnvironmentError

VARIANTS = {"aarch64le": "gcc_ntoaarch64le", "x86_64": "gcc_ntox86_64"}
ELF_MACHINE = {"aarch64le": 183, "x86_64": 62}
QNX_LOADER = b"/usr/lib/ldqnx-64.so.2\0"


def verify_executable(path: Path, architecture: str) -> None:
    with path.open("rb") as artifact:
        verify_elf(artifact, architecture)


def verify_elf(artifact: BinaryIO, architecture: str) -> None:
    header = artifact.read(64)
    if len(header) != 64 or header[:7] != b"\x7fELF\x02\x01\x01":
        raise EnvironmentError("Compiler output is not a little-endian ELF64 executable.")
    elf_type, machine = struct.unpack_from("<HH", header, 16)
    if elf_type not in (2, 3) or machine != ELF_MACHINE[architecture]:
        raise EnvironmentError(f"Compiler output does not match the {architecture} executable format.")
    offset = struct.unpack_from("<Q", header, 32)[0]
    entry_size, count = struct.unpack_from("<HH", header, 54)
    if entry_size == 56:
        for index in range(count):
            artifact.seek(offset + index * entry_size)
            entry = artifact.read(entry_size)
            if len(entry) != entry_size:
                break
            if struct.unpack_from("<I", entry)[0] == 3:  # PT_INTERP
                location = struct.unpack_from("<Q", entry, 8)[0]
                length = struct.unpack_from("<Q", entry, 32)[0]
                artifact.seek(location)
                if length == len(QNX_LOADER) and artifact.read(length) == QNX_LOADER:
                    return
                break
    raise EnvironmentError("Compiler output is missing the QNX 64-bit dynamic loader.")


def compile_source(
    environment: BuildEnvironment, cwd: Path, source: Path, output: Path, architecture: str
) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".qcc-", dir=output.parent) as directory:
        candidate = Path(directory, "output")
        result = environment.run_qnx(
            ["qcc", "-V", VARIANTS[architecture], str(source), "-o", str(candidate)], cwd=cwd
        )
        if result.returncode or not candidate.is_file():
            raise EnvironmentError(
                f"qcc failed for {architecture} (exit {result.returncode}).", exit_code=result.returncode or 1,
            )
        verify_executable(candidate, architecture)
        candidate.replace(output)
