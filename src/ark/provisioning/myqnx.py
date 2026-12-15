"""Use the existing myQNX scripts with an in-memory, origin-checked session."""

import hashlib
import http.cookiejar
import os
import re
import tempfile
import urllib.parse
import urllib.request
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path

from ..environment import EnvironmentError
from .fetch_qnx_licenses import LicenseEntry, fetch_licenses
from .fetch_qsc_linux import InstallerInfo, discover_linux_installer, download_installer
from .qnx_auth import (
    DEFAULT_USER_AGENT,
    PoliteOpener,
    authenticate,
    default_creds_path,
    load_saved_credentials,
    save_credentials,
)


_ACCOUNT_HOSTS = {"qnx.com", "www.qnx.com"}
_DOWNLOAD_HOST = "support7.qnx.com"


class MyQnxError(EnvironmentError):
    """A user-facing myQNX error that omits request and response contents."""


def _require_origin(url: str, *, download_redirect: bool = False) -> None:
    try:
        origin = urllib.parse.urlsplit(url)
        trusted = (
            origin.scheme == "https"
            and origin.port in (None, 443)
            and origin.username is None
            and origin.password is None
            and (origin.hostname in _ACCOUNT_HOSTS or (download_redirect and origin.hostname == _DOWNLOAD_HOST))
        )
    except ValueError:
        trusted = False
    if not trusted:
        raise MyQnxError("myQNX returned an unexpected URL. Use the official QNX Download Center or License Manager.")


class _QnxRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, *, download: bool) -> None:
        self.download = download

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _require_origin(newurl, download_redirect=self.download and req.get_method() == "GET")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _QnxOpener(PoliteOpener):
    def open(self, fullurl, data=None, timeout=30):
        url = fullurl if isinstance(fullurl, str) else fullurl.full_url
        _require_origin(url)
        return super().open(fullurl, data=data, timeout=timeout)


def _opener(jar: http.cookiejar.CookieJar, *, download: bool = False) -> _QnxOpener:
    delegate = urllib.request.build_opener(
        _QnxRedirect(download=download), urllib.request.HTTPCookieProcessor(jar)
    )
    delegate.addheaders = [("User-Agent", DEFAULT_USER_AGENT)]
    return _QnxOpener(delegate)


def saved_credentials() -> tuple[str, str] | None:
    try:
        return load_saved_credentials(default_creds_path())
    except RuntimeError:
        raise MyQnxError("Could not read the saved myQNX credentials. Use --sign-in to replace them.") from None


def persist_credentials(credentials: tuple[str, str]) -> None:
    try:
        save_credentials(default_creds_path(), *credentials)
    except OSError:
        raise MyQnxError("myQNX succeeded, but the credentials could not be saved.") from None


@contextmanager
def _session(credentials: tuple[str, str]):
    jar = http.cookiejar.CookieJar()
    try:
        opener = _opener(jar)
        try:
            # A return address keeps the legacy login helper on our redirect-checked opener.
            authenticate(opener, *credentials, returnaddress="https://www.qnx.com/account/index.html")
        except MyQnxError:
            raise
        except (OSError, RuntimeError, ValueError):
            raise MyQnxError(
                "myQNX sign-in failed. Check your credentials or complete interactive sign-in in your browser."
            ) from None
        yield opener, jar
    finally:
        jar.clear()


def deployed_entitlements(credentials: tuple[str, str]) -> list[LicenseEntry]:
    with _session(credentials) as (opener, _):
        try:
            entries, _ = fetch_licenses(opener)
        except MyQnxError:
            raise
        except (OSError, RuntimeError, ValueError):
            raise MyQnxError("Could not read the myQNX dashboard. Check the License Manager in your browser.") from None

    return [
        entry for entry in entries
        if (entry.status or "").strip().casefold() == "deployed"
        and re.search(r"(?:\bSDP\b|development platform).*?\b8(?:\.0)?\b", entry.product or "", re.I)
    ]


def entitlement_name(entry: LicenseEntry) -> str:
    product = entry.product or ""
    for identifier in (entry.license_key, entry.serial_number):
        if identifier:
            product = re.sub(re.escape(identifier), "", product, flags=re.IGNORECASE)
    product = " ".join("".join(char if char.isprintable() else " " for char in product).split())
    return product[:160] or "QNX SDP 8"


def check_entitlements(credentials: tuple[str, str]) -> tuple[int, int]:
    deployed = deployed_entitlements(credentials)
    noncommercial = sum(
        bool(re.search(r"non[ -]?commercial", entry.product or "", re.I)) for entry in deployed
    )
    return len(deployed), noncommercial


def _metadata() -> InstallerInfo:
    try:
        installer = discover_linux_installer(_opener(http.cookiejar.CookieJar()))
    except MyQnxError:
        raise
    except (OSError, RuntimeError, ValueError):
        raise MyQnxError("Could not retrieve installer metadata from the QNX Download Center.") from None
    if not installer.expected_size or not installer.expected_md5:
        raise MyQnxError("Published installer size or checksum is missing. Verify the installer through QNX manually.")
    return installer


def prepare_installer(
    local_copy: Path | None, credentials: Callable[[], tuple[str, str]]
) -> Path:
    if local_copy is not None and not local_copy.is_file():
        raise MyQnxError(f"Cannot find the installer at {local_copy}.")
    try:
        installer = _metadata()
    except MyQnxError:
        if local_copy is None:
            raise
        raise MyQnxError(
            f"Could not verify the installer at {local_copy} against QNX's published checksum. "
            "Install Software Center inside the build environment using the vendor instructions, then rerun ark up."
        ) from None
    if local_copy is None:
        filename = installer.filename
        if Path(filename).name != filename or not filename.endswith(".run"):
            raise MyQnxError("The QNX Download Center returned an invalid installer filename.")
        destination = Path.home() / "Downloads" / filename
    else:
        destination = local_copy.resolve()
    if destination.exists() or destination.is_symlink():
        try:
            if destination.is_file() and destination.stat().st_size == installer.expected_size:
                with destination.open("rb") as stream:
                    if hashlib.file_digest(stream, "md5").hexdigest() == installer.expected_md5:
                        return destination
        except OSError:
            raise MyQnxError(f"Could not read the installer at {destination}.") from None
        raise MyQnxError(f"Installer at {destination} does not match QNX's published size and checksum.")
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".qsc-download-", dir=destination.parent) as directory:
            staged = Path(directory, "installer.run")
            with _session(credentials()) as (_, jar):
                download_installer(
                    _opener(jar, download=True), installer, staged, make_executable=False, show_progress=False
                )
            staged.chmod(0o700)
            os.link(staged, destination)
    except MyQnxError:
        raise
    except FileExistsError:
        raise MyQnxError(f"Installer destination already exists at {destination}. Choose a new file.") from None
    except (OSError, RuntimeError, ValueError):
        raise MyQnxError(
            "Could not save the verified QNX installer. Check destination access or use the official Download Center."
        ) from None
    return destination
