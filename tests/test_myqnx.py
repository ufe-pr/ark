import hashlib
import http.cookiejar
import io
import stat
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
import typer
from typer.testing import CliRunner

from qnx_cli.cli import app
from qnx_cli.commands import up as setup_command
from qnx_cli.provisioning import fetch_qsc_linux, myqnx
from qnx_cli.provisioning.fetch_qsc_linux import InstallerInfo

runner = CliRunner()
CREDENTIALS = ("test@example.invalid", "test-secret")


@pytest.fixture
def credential_path(monkeypatch, tmp_path):
    path = tmp_path / "settings" / "myqnx_credentials.json"
    monkeypatch.setenv("QNX_CREDS_FILE", str(path))
    return path


def test_saved_credentials_use_private_atomic_storage(credential_path):
    assert myqnx.saved_credentials() is None
    myqnx.persist_credentials(CREDENTIALS)
    assert myqnx.saved_credentials() == CREDENTIALS
    assert stat.S_IMODE(credential_path.stat().st_mode) == 0o600
    myqnx.persist_credentials((CREDENTIALS[0], "updated"))
    assert myqnx.saved_credentials() == (CREDENTIALS[0], "updated")
    assert list(credential_path.parent.iterdir()) == [credential_path]


def test_reject_insecure_credentials_and_symlinks(credential_path, tmp_path):
    myqnx.persist_credentials(CREDENTIALS)
    credential_path.chmod(0o644)
    with pytest.raises(myqnx.MyQnxError, match="Use --sign-in"):
        myqnx.saved_credentials()

    other = tmp_path / "other.json"
    credential_path.rename(other)
    other.chmod(0o600)
    credential_path.symlink_to(other)
    with pytest.raises(myqnx.MyQnxError, match="Use --sign-in"):
        myqnx.saved_credentials()
    myqnx.persist_credentials((CREDENTIALS[0], "updated"))
    assert not credential_path.is_symlink()
    assert "updated" not in other.read_text()


@pytest.mark.parametrize("choice", [False, True])
def test_prompted_credentials_are_saved_only_on_success_and_unless_opted_out(
    monkeypatch, credential_path, choice
):
    class Terminal(io.StringIO):
        def isatty(self):
            return True

    monkeypatch.setattr(setup_command.sys, "stdin", Terminal())
    responses = iter(CREDENTIALS)
    monkeypatch.setattr(setup_command.typer, "prompt", lambda *args, **kwargs: next(responses))
    monkeypatch.setattr(myqnx, "check_entitlements", lambda credentials: (0, 0))
    with pytest.raises(typer.Exit):
        setup_command.up(check_entitlement=True, no_save_credentials=choice)
    assert not credential_path.exists()

    responses = iter(CREDENTIALS)
    monkeypatch.setattr(myqnx, "check_entitlements", lambda credentials: (1, 1))
    setup_command.up(check_entitlement=True, no_save_credentials=choice)
    assert myqnx.saved_credentials() == (None if choice else CREDENTIALS)


def test_entitlement_command_reuses_saved_login_without_printing_it(credential_path, monkeypatch):
    myqnx.persist_credentials(CREDENTIALS)

    def check(credentials):
        assert credentials == CREDENTIALS
        return 1, 1

    monkeypatch.setattr(myqnx, "check_entitlements", check)
    result = runner.invoke(app, ["up", "--check-entitlement"])
    assert result.exit_code == 0, result.output
    assert "1 deployed" in result.output
    assert all(secret not in result.output for secret in CREDENTIALS)


def test_session_discards_cookies_even_on_failure(monkeypatch):
    seen = []

    class CookieJar(http.cookiejar.CookieJar):
        def clear(self):
            seen.append("cleared")

    monkeypatch.setattr(myqnx.http.cookiejar, "CookieJar", CookieJar)

    def reject(*args, **kwargs):
        raise RuntimeError("private HTTP response")

    monkeypatch.setattr(myqnx, "authenticate", reject)
    with pytest.raises(myqnx.MyQnxError, match="sign-in failed") as error:
        with myqnx._session(CREDENTIALS):
            pytest.fail("Unexpected login success")
    assert "private HTTP response" not in str(error.value)
    assert seen == ["cleared"]


@pytest.mark.parametrize(
    "url",
    ["http://www.qnx.com/login", "https://www.qnx.com.evil.invalid", "https://secret@www.qnx.com", "https://qnx.com:8443"],
)
def test_opener_rejects_unofficial_origins_without_network(url):
    with pytest.raises(myqnx.MyQnxError, match="unexpected URL"):
        myqnx._opener(http.cookiejar.CookieJar()).open(url)


def test_only_download_get_redirects_can_reach_support_host():
    destination = "https://support7.qnx.com/download/installer.run"
    account = urllib.request.Request("https://www.qnx.com/account/login.html", data=b"")
    download = urllib.request.Request("https://www.qnx.com/download/installer.run")
    with pytest.raises(myqnx.MyQnxError):
        myqnx._QnxRedirect(download=True).redirect_request(account, None, 302, "", {}, destination)
    with pytest.raises(myqnx.MyQnxError):
        myqnx._QnxRedirect(download=False).redirect_request(download, None, 302, "", {}, destination)
    actual = myqnx._QnxRedirect(download=True).redirect_request(download, None, 302, "", {}, destination)
    assert actual.full_url == destination


@pytest.mark.parametrize("default", [False, True])
def test_installer_checksum_controls_publication(monkeypatch, tmp_path, default):
    binary = b"test installer" * 30_000
    monkeypatch.setattr(
        fetch_qsc_linux, "_print_progress", lambda *_: pytest.fail("wizard emitted per-chunk download progress")
    )
    expected = InstallerInfo(
        "123", "Test", "installer.run", "https://www.qnx.com/download/installer.run",
        "https://www.qnx.com/download/feature.html", len(binary), hashlib.md5(binary).hexdigest(),
    )
    monkeypatch.setattr(myqnx, "_metadata", lambda: expected)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    @contextmanager
    def session(credentials):
        assert credentials == CREDENTIALS
        yield None, None

    @contextmanager
    def response(content):
        payload = io.BytesIO(content)
        payload.headers = {"Content-Type": "application/octet-stream"}
        payload.geturl = lambda: expected.download_url
        yield payload

    monkeypatch.setattr(myqnx, "_session", session)
    monkeypatch.setattr(myqnx, "_opener", lambda *_args, **_kwargs: SimpleNamespace(open=lambda *a, **kw: response(b"bad")))
    output = tmp_path / "Downloads" / expected.filename
    if default:
        with pytest.raises(myqnx.MyQnxError, match="Could not save the verified"):
            myqnx.prepare_installer(None, lambda: CREDENTIALS)
        assert not any(tmp_path.rglob("*.run"))
        monkeypatch.setattr(myqnx, "_opener", lambda *_args, **_kwargs: SimpleNamespace(open=lambda *a, **kw: response(binary)))
        assert myqnx.prepare_installer(None, lambda: CREDENTIALS) == output
        assert stat.S_IMODE(output.stat().st_mode) == 0o700
        destination = None
    else:
        output = tmp_path / "renamed.run"
        output.write_bytes(binary)
        destination = output

    def unnecessary_credentials():
        pytest.fail("A verified cached installer requires no authentication")

    assert myqnx.prepare_installer(destination, unnecessary_credentials) == output
    assert output.read_bytes() == binary
    output.write_bytes(b"broken")
    with pytest.raises(myqnx.MyQnxError, match="does not match"):
        myqnx.prepare_installer(destination, unnecessary_credentials)
