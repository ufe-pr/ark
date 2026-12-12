import json
import subprocess

from qnx_cli import StrategyContext, StrategyResult


def run(context: StrategyContext, *, connection: str) -> StrategyResult:
    endpoint = context.connection
    authentication = ["-i", endpoint.identity_file, "-o", f'UserKnownHostsFile="{endpoint.known_hosts_file}"',
                      "-o", "StrictHostKeyChecking=yes", "-o", "BatchMode=yes"]
    result = subprocess.run(
        ["ssh", *authentication, "-p", str(endpoint.port), f"{endpoint.user}@{endpoint.host}",
         'release=$(cat /tmp/qnx-acceptance/active) && folder=/tmp/qnx-acceptance/$release && '
         '"$folder/gateway" --check "$folder"'],
        capture_output=True, text=True,
    )
    if result.returncode:
        return StrategyResult(False, "The active gateway is unavailable.", data={"exit_code": result.returncode})
    revision, release, sample = result.stdout.split()
    print(json.dumps({"event": "serving", "revision": revision, "release": release, "sample": int(sample)}), flush=True)
    return StrategyResult(True)
