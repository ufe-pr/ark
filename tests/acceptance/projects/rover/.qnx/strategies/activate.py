import json
import re
import shlex
import subprocess

from qnx_cli import StrategyContext, StrategyResult
from qnx_cli.contracts import StrategyError


def run(context: StrategyContext, *, connection: str, release: str) -> StrategyResult:
    if not re.fullmatch(r"[a-f0-9]{12}", release):
        raise StrategyError("Invalid release.")
    endpoint = context.connection
    authentication = ["-i", endpoint.identity_file, "-o", f'UserKnownHostsFile="{endpoint.known_hosts_file}"',
                      "-o", "StrictHostKeyChecking=yes", "-o", "BatchMode=yes"]
    # Service commit, readiness and retirement belong to this project's explicit activation action.
    operation = r"""
set -e
base=/tmp/qnx-acceptance
current="$base/$1"
old=$(cat "$base/active" 2>/dev/null || true)
"$current/telemetry" "$current" >"$current/telemetry.log" 2>&1 </dev/null &
telemetry=$!
echo "$telemetry" >"$current/telemetry.pid"
"$current/gateway" --serve "$current" >"$current/gateway.log" 2>&1 </dev/null &
gateway=$!
echo "$gateway" >"$current/gateway.pid"
if ! waitfor "$current/telemetry.ready" 8 || ! waitfor "$current/gateway.ready" 8; then
    kill "$telemetry" "$gateway" || true
    exit 30
fi
if ! "$current/gateway" --check "$current" >/dev/null; then
    kill "$telemetry" "$gateway" || true
    exit 31
fi
printf '%s\n' "$1" >"$base/active.next"
mv "$base/active.next" "$base/active"
if test -n "$old" && test "$old" != "$1"; then
    kill "$(cat "$base/$old/telemetry.pid")" "$(cat "$base/$old/gateway.pid")"
fi
"""
    result = subprocess.run(
        ["ssh", *authentication, "-p", str(endpoint.port), f"{endpoint.user}@{endpoint.host}",
         shlex.join(["sh", "-c", operation, "qnx-activate", release])],
    )
    if result.returncode:
        return StrategyResult(False, "Service readiness or activation failed.", data={"exit_code": result.returncode})
    print(json.dumps({"event": "ready", "release": release}), flush=True)
    return StrategyResult(True)
