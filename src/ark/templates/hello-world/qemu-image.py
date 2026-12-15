"""Generate the hello-world demo disk using the verified QNX SDK."""

from ark import StrategyContext, StrategyError, StrategyResult


def run(context: StrategyContext) -> StrategyResult:
    """Generate an x86-64 QNX disk with the demo SSH public key."""
    root = context.project_root
    key = root / "build/qemu-key.pub"
    if not key.is_file():
        raise StrategyError(f"Missing SSH public key {key}. Run ssh-keygen -t ed25519 -f build/qemu-key.")
    environment = context.require_environment()
    image = root / "build/qemu"
    image.mkdir(exist_ok=True)
    if any(image.iterdir()):
        raise StrategyError(f"Move the existing directory {image} aside before generating a new image.")
    result = environment.run_qnx(
        ["mkqnximage", "--type=qemu", "--arch=x86_64", "--graphics=no", "--ssh-ident=../qemu-key.pub"], cwd=image,
    )
    if result.returncode:
        raise StrategyError(f"mkqnximage failed (exit {result.returncode}). Check the SDK and the output above.")
    disk = image / "output/disk-qemu.vmdk"
    if not disk.is_file():
        raise StrategyError(f"The image generator did not produce {disk}.")
    return StrategyResult(True, artifacts=[disk])
