"""Resolve a project target and validate arguments for OpenSSH."""

import re
from ipaddress import IPv6Address
from typing import TYPE_CHECKING

from .compiler import VARIANTS
from .config import ConfigError, ProjectConfig, TargetConfig
from .contracts import StrategyError

if TYPE_CHECKING:
    from .contracts import StrategyContext


def select_target(config: ProjectConfig, name: str | None) -> TargetConfig:
    if name is not None:
        if name not in config.targets:
            raise ConfigError("Unknown target. Choose a name from the project's targets mapping.")
        target = config.targets[name]
    elif len(config.targets) == 1:
        target = next(iter(config.targets.values()))
    elif config.targets:
        raise ConfigError("Multiple targets are configured. Use --target NAME.")
    else:
        raise ConfigError("Configure a target under targets in qnx.yaml.")
    if target.architecture not in VARIANTS:
        raise ConfigError("Use target architecture aarch64le or x86_64.")
    if target.architecture != config.toolchain.architecture:
        raise ConfigError(
            f"Target architecture {target.architecture} does not match the project toolchain "
            f"({config.toolchain.architecture})."
        )
    return target


def ssh_endpoint(context: "StrategyContext", *, scp: bool = False) -> tuple[str, str]:
    target = context.target
    if target is None:
        raise StrategyError(f"{context.action}/{context.strategy} requires a configured target.")
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", target.user):
        raise StrategyError("Configure a valid SSH user.")
    host = target.host
    if ":" in host:
        try:
            IPv6Address(host)
        except ValueError:
            raise StrategyError("Configure a valid IPv6 address.") from None
        if "%" in host:
            raise StrategyError("Use an IPv6 address without a zone ID.")
        if scp:
            host = f"[{host}]"
    elif not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*", host):
        raise StrategyError("Configure an SSH hostname or IP address.")
    return f"{target.user}@{host}", str(target.port)


def remote_path(path: str) -> str:
    if not path.startswith("/") or path.endswith("/") or any(char in path for char in "\0\r\n"):
        raise StrategyError("Provide an absolute remote file path.")
    return path
