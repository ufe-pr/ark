import json
import shlex
import subprocess
from uuid import uuid4

from qnx_cli import StrategyContext, StrategyResult


def run(context: StrategyContext, *, connection: str, files: list[dict]) -> StrategyResult:
    endpoint = context.connection
    authentication = ["-i", endpoint.identity_file, "-o", f'UserKnownHostsFile="{endpoint.known_hosts_file}"',
                      "-o", "StrictHostKeyChecking=yes", "-o", "BatchMode=yes"]
    remote = f"{endpoint.user}@{endpoint.host}"
    release = uuid4().hex[:12]
    folder = f"/tmp/qnx-acceptance/{release}"
    subprocess.run(["ssh", *authentication, "-p", str(endpoint.port), remote, shlex.join(["mkdir", "-p", folder])], check=True)
    for artifact in files:
        subprocess.run(["scp", *authentication, "-p", "-P", str(endpoint.port), artifact["path"],
                        f"{remote}:{folder}/{artifact['as']}"], check=True)
    print(json.dumps({"event": "staged", "release": release}), flush=True)
    return StrategyResult(True, data={"release": release})
