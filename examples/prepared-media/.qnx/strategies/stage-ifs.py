"""Stage an IFS on a prepared FAT filesystem."""

import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

from qnx_cli import StrategyContext, StrategyResult
from qnx_cli.contracts import StrategyError


def _filesystem(mount: Path) -> str:
    if sys.platform == "darwin":
        result = subprocess.run(["diskutil", "info", "-plist", str(mount)], capture_output=True, check=False)
        if not result.returncode:
            return plistlib.loads(result.stdout).get("FilesystemType", "")
    elif sys.platform.startswith("linux"):
        result = subprocess.run(
            ["findmnt", "--mountpoint", str(mount), "--noheadings", "--output", "FSTYPE"],
            capture_output=True, text=True, check=False,
        )
        if not result.returncode:
            return result.stdout.strip()
    raise StrategyError(f"Could not identify the mounted filesystem at {mount}.")


def run(
    context: StrategyContext, *, image: Path, bsp: str, resource: str, destination: str,
) -> StrategyResult:
    """Verify the declared IFS and copy it atomically onto mounted FAT media."""
    if context.target is None or context.target.bsp != bsp:
        raise StrategyError(f"Select a target configured for BSP {bsp}.")
    media = context.config.resources.get(resource)
    if media is None or not media.mount or not Path(media.mount).is_absolute():
        raise StrategyError(f"Configure an absolute mount path for {resource}.")
    mount = Path(media.mount).resolve()
    if not mount.is_mount() or _filesystem(mount) not in {"msdos", "vfat"}:
        raise StrategyError(f"Mount a prepared FAT volume at {mount}.")
    name = Path(destination)
    if not destination or name.name != destination or destination in {".", ".."}:
        raise StrategyError("Choose a plain filename on the mounted volume.")
    target = mount / name
    if target.is_symlink() or (target.exists() and not target.is_file()):
        raise StrategyError(f"Choose a regular destination file at {target}.")

    image = (context.project_root / image).resolve()
    if not image.is_file() or image == target:
        raise StrategyError(f"Choose an existing IFS file separate from {target}.")
    environment = context.require_environment()
    environment.verify_mount(context.project_root)
    inspected = environment.run_qnx(["dumpifs", str(image)], capture=True)
    if inspected.returncode:
        raise StrategyError(f"The SDK could not read {image} as an IFS (exit {inspected.returncode}).",
                            exit_code=inspected.returncode)
    # The operator supplies the IFS built for this BSP. dumpifs checks the image container.
    temporary = None
    try:
        with NamedTemporaryFile(dir=mount, prefix=".qnx-stage-", delete=False) as stream, image.open("rb") as source:
            temporary = Path(stream.name)
            shutil.copyfileobj(source, stream)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return StrategyResult(True, f"Staged {image.name} at {target}.")
