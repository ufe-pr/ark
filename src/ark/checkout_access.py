"""Expose a checkout to a Lima guest for the duration of one SDK command."""

import fcntl
import os
import platform
import socket
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from threading import Thread
from time import monotonic, sleep
from typing import Iterator
from uuid import uuid4

from .environment import EnvironmentError, environment_path, lima_shell, run


_SFTP_PROFILE = """
(version 1)
(deny default)
(allow process-exec (literal "/usr/libexec/sftp-server"))
(allow sysctl-read)
(allow mach-lookup)
(allow file-read* (subpath "/System/Library") (subpath "/usr/lib")
  (literal "/") (literal "/usr/libexec/sftp-server") (literal "/private/etc/passwd")
  (literal "/private/etc/group") (literal "/dev/null"))
(allow file-read* file-write* (subpath (param "CHECKOUT")) (literal "/dev/null"))
"""

_PREPARE = """
set -eu
path=$1
test "$(realpath -m -- "$path")" = "$path"
if [ ! -e "$path" ]; then
    sudo -n install -d -m 700 -o "$(id -u)" -g "$(id -g)" -- "$path"
fi
test -d "$path" && test -O "$path" || exit 1
if mountpoint -q -- "$path"; then exit 1; fi
test -z "$(ls -A -- "$path")"
case "$(findmnt -nr -o FSTYPE --target "$path")" in
    virtiofs|9p|fuse.*) exit 1;;
esac
"""

_RELEASE = """
if [ "$(findmnt -nr -o SOURCE --mountpoint "$1")" = "$2" ]; then
    { fusermount3 -u -- "$1" || fusermount3 -uz -- "$1"; } || exit 1
fi
rmdir -- "$1" 2>/dev/null || ! mountpoint -q -- "$1"
"""


class CheckoutCleanupError(EnvironmentError):
    pass


@contextmanager
def checkout_access(instance: str, root: Path) -> Iterator[None]:
    if platform.system() != "Darwin":
        raise EnvironmentError("Temporary Lima checkout access requires a macOS host.")
    lock_directory = environment_path(instance).parent
    digest = sha256(os.fsencode(root)).hexdigest()
    lock = lock_directory / f"{instance}-{digest}.checkout.lock"
    # Commands sharing one guest path queue so their lifetimes cannot revoke each other's access.
    with lock.open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        _prepare_checkout(instance, root)
        identity = "qnx-checkout-" + uuid4().hex
        failed = False
        try:
            with _mount(instance, root, identity):
                yield
        except BaseException:
            failed = True
            raise
        finally:
            try:
                _release_checkout(instance, root, identity)
            except CheckoutCleanupError as exc:
                if not failed:
                    raise
                print(f"Warning: {exc}", file=sys.stderr)


def _release_checkout(instance: str, root: Path, identity: str) -> None:
    message = f"Could not release checkout access for {root} in {instance}."
    try:
        result = run(instance, ["bash", "-c", _RELEASE, "qnx-checkout", str(root), identity], capture=True)
    except EnvironmentError as exc:
        raise CheckoutCleanupError(f"{message} {exc}") from None
    if result.returncode:
        raise CheckoutCleanupError(message)


def _prepare_checkout(instance: str, root: Path) -> None:
    result = run(instance, ["bash", "-c", _PREPARE, "qnx-checkout", str(root)], capture=True)
    if result.returncode:
        raise EnvironmentError(f"Cannot use {root} as a temporary checkout in {instance}. Check that ark up succeeded.")


def _wait_for_mount(instance: str, root: Path, identity: str, processes: tuple[subprocess.Popen, ...]) -> bool:
    deadline = monotonic() + 15
    while monotonic() < deadline and all(process.poll() is None for process in processes):
        result = run(instance, ["findmnt", "-nr", "-o", "SOURCE", "--mountpoint", str(root)], capture=True)
        if not result.returncode and result.stdout.strip() == identity:
            return True
        sleep(0.1)
    return False


def _relay(source: socket.socket, target: socket.socket) -> None:
    try:
        while data := source.recv(128 * 1024):
            target.sendall(data)
        target.shutdown(socket.SHUT_WR)
    except OSError:
        # Closing the owner sockets ends both relays and disconnects the guest mount.
        pass


@contextmanager
def _mount(instance: str, root: Path, identity: str) -> Iterator[None]:
    sftp = ["/usr/bin/sandbox-exec", "-p", _SFTP_PROFILE, "-D", f"CHECKOUT={root}",
            "/usr/libexec/sftp-server", "-e", "-d", str(root)]
    sshfs = lima_shell(instance, ["sshfs", "-f", "-o", f"slave,auto_unmount,dir_cache=no,fsname={identity}",
                                  f":{root}", str(root)])
    host, sftp_peer = socket.socketpair()
    guest, sshfs_peer = socket.socketpair()
    processes = []
    relays = []
    # The bridge belongs to the CLI process. Its exit closes the transport even if
    # Python cannot run cleanup, and SSHFS automatically unmounts on disconnection.
    with host, guest, sftp_peer, sshfs_peer, tempfile.TemporaryFile() as diagnostics:
        try:
            with sftp_peer:
                processes.append(subprocess.Popen(
                    sftp, stdin=sftp_peer, stdout=sftp_peer, stderr=diagnostics, start_new_session=True,
                ))
            with sshfs_peer:
                processes.append(subprocess.Popen(
                    sshfs, stdin=sshfs_peer, stdout=sshfs_peer, stderr=diagnostics, start_new_session=True,
                ))
            for source, target in ((host, guest), (guest, host)):
                relay = Thread(target=_relay, args=(source, target), daemon=True)
                relay.start()
                relays.append(relay)
            if not _wait_for_mount(instance, root, identity, tuple(processes)):
                diagnostics.seek(0)
                detail = diagnostics.read().decode(errors="replace").strip()
                raise EnvironmentError(f"Could not mount checkout {root} in {instance}. {detail}".rstrip())
            yield
        finally:
            for connection in (host, guest):
                connection.shutdown(socket.SHUT_RDWR)
            for relay in relays:
                relay.join()
            for process in reversed(processes):
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    if process.poll() is None:
                        process.kill()
                    process.wait()
