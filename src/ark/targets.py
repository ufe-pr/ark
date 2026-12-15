"""Resolve a project target and validate arguments for OpenSSH."""

import re
from ipaddress import IPv6Address
from pathlib import Path
from typing import TYPE_CHECKING

from .contracts import StrategyError

if TYPE_CHECKING:
    from .contracts import StrategyContext


def ssh_endpoint(context: "StrategyContext", *, scp: bool = False) -> tuple[str, str]:
    target = context.connection
    if target is None or target.kind != 'ssh' or not target.host or not target.user:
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
    return f"{target.user}@{host}", str(target.port or 22)


def ssh_file_options(context: "StrategyContext") -> list[str]:
    connection = context.connection
    options = []
    if connection is not None:
        if connection.identity_file is not None:
            identity = (context.project_root / Path(connection.identity_file).expanduser()).resolve()
            options.extend(["-i", str(identity)])
        if connection.known_hosts_file is not None:
            hosts = (context.project_root / Path(connection.known_hosts_file).expanduser()).resolve()
            # OpenSSH parses this option as config syntax, including whitespace and quoting.
            quoted = str(hosts).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
            options.extend(["-o", f'UserKnownHostsFile="{quoted}"'])
    return options


def remote_path(path: str) -> str:
    if not path.startswith("/") or path.endswith("/") or any(char in path for char in "\0\r\n"):
        raise StrategyError("Provide an absolute remote file path.")
    return path
