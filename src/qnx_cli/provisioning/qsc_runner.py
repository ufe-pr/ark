"""Run one QSC operation as the build user. The wizard sends the request on stdin."""

import fcntl
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
from pathlib import Path


def logs(home: Path):
    return [
        path for path in (home / "swupdate").rglob("*")
        if path.is_file() and not path.is_symlink()
        and (path.name == ".log" or path.suffix == ".log")
    ]


def main() -> int:
    os.umask(0o077)
    request = json.load(sys.stdin)
    args = request["arguments"]
    secrets = [value.encode() for value in request["secrets"] if value]
    key = request["key"]
    if any("\r" in arg or "\n" in arg for arg in args):
        return 2

    home = Path.home() / ".qnx"
    home.mkdir(exist_ok=True)
    with (home / "qnx-cli.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with tempfile.TemporaryDirectory(prefix="qnx-qsc-") as private:
            options = Path(private, "options")
            options.write_text("\n".join(args) + "\n", encoding="utf-8")
            for path in logs(home):
                path.chmod(0o600)
            try:
                qsc = Path(sys.argv[1])
                result = subprocess.run(
                    [str(qsc), f"@{options}"], cwd=qsc.parent, capture_output=True, check=False,
                )
            finally:
                for path in logs(home):
                    original = data = path.read_bytes()
                    for secret in secrets:
                        data = data.replace(secret, b"[REDACTED]")
                    if data != original:
                        with tempfile.TemporaryDirectory(prefix=".qnx-log-", dir=path.parent) as private_log:
                            cleaned = Path(private_log, path.name)
                            cleaned.write_bytes(data)
                            cleaned.replace(path)
                    path.chmod(0o600)

    output = (result.stdout + b"\n" + result.stderr).decode(errors="replace")
    if request["probe"] == "license":
        rows = [line for line in output.splitlines() if key.casefold() in line.casefold()]
        inactive = r"not activated|unactivated|inactive|activated\s*[:=]\s*(?:no|false)"
        active = any(re.search(r"\bactive\b|\bactivated\b", row, re.I) for row in rows)
        if active and not any(re.search(inactive, row, re.I) for row in rows):
            print("active")
        elif rows:
            print("present")
        else:
            print("absent")
    if request["probe"] == "baseline":
        if re.search(r"(?<![\w.-])com\.qnx\.qnx800(?![\w.-])", output):
            print("com.qnx.qnx800")
    if request["probe"] == "packages":
        # The accessible catalog emits id=version. Installed inventory uses id/version.
        rows = re.findall(r"(?m)^([A-Za-z0-9_.-]+)[=/]([A-Za-z0-9_.-]+)[ \t]*\r?$", output)
        for name, version in rows:
            print(f"{name}/{version}")
    return result.returncode


def interrupt(_number, _frame):
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, interrupt)
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130) from None
    except Exception:
        # The agent's caller gets a stage error. Exceptions may contain vendor diagnostics.
        raise SystemExit(125) from None
