#!/usr/bin/env python3
"""Shared authentication, credential persistence, and HTTP helpers for myQNX."""

from __future__ import annotations

import argparse
import getpass
import http.cookiejar
import json
import netrc
import os
import random
import re
import stat
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Optional

QNX_BASE_URL = "https://www.qnx.com"
LOGIN_URL = f"{QNX_BASE_URL}/account/login.html"
DEFAULT_USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) qnx-automation/1.0"
DEFAULT_CREDS_PATH = Path.home() / ".qnx" / "myqnx_credentials.json"


@dataclass(frozen=True)
class Credentials:
    """myQNX account credentials and their resolution source."""

    username: str
    password: str
    source: str  # e.g. "cli", "env", "file", "netrc", "prompt"


class LinkParser(HTMLParser):
    """Collect anchor (href, text) pairs from an HTML document."""

    def __init__(self) -> None:
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self._current_href: Optional[str] = None
        self._text_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        if tag.lower() == "a":
            href = dict(attrs).get("href")
            if href:
                self._current_href = href
                self._text_parts = []

    def handle_data(self, data: str) -> None:
        if self._current_href is not None:
            self._text_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self._current_href is not None:
            text = re.sub(r"\s+", " ", "".join(self._text_parts)).strip()
            self.links.append((self._current_href, text))
            self._current_href = None
            self._text_parts = []


class LoginFormParser(HTMLParser):
    """Extract forms and locate the myQNX login form (userlogin + password)."""

    def __init__(self) -> None:
        super().__init__()
        self.forms: list[dict[str, object]] = []
        self._current_form: Optional[dict[str, object]] = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        tag_l = tag.lower()
        attr_map = dict(attrs)
        if tag_l == "form":
            self._current_form = {
                "action": attr_map.get("action") or "",
                "method": (attr_map.get("method") or "get").lower(),
                "inputs": {},
            }
        elif tag_l == "input" and self._current_form is not None:
            name = attr_map.get("name")
            if name:
                inputs = self._current_form["inputs"]
                assert isinstance(inputs, dict)
                inputs[name] = attr_map.get("value") or ""

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "form" and self._current_form is not None:
            self.forms.append(self._current_form)
            self._current_form = None

    def find_login_form(self) -> Optional[dict[str, object]]:
        for form in self.forms:
            inputs = form["inputs"]
            assert isinstance(inputs, dict)
            if "userlogin" in inputs and "password" in inputs:
                return form
        return None


def decode_response(response: urllib.response.addinfourl, raw: bytes) -> str:
    """Decode an HTTP response body using its declared charset or cp1252 fallback."""
    charset = response.headers.get_content_charset() or "cp1252"
    return raw.decode(charset, errors="replace")


def create_cookie_jar(cookie_jar_path: Optional[Path] = None) -> http.cookiejar.CookieJar:
    """Create an in-memory CookieJar or load a MozillaCookieJar from disk."""
    if cookie_jar_path is None:
        return http.cookiejar.CookieJar()
    jar = http.cookiejar.MozillaCookieJar(cookie_jar_path)
    if cookie_jar_path.exists():
        jar.load(ignore_discard=True, ignore_expires=True)
    return jar


def save_cookie_jar(cookie_jar: http.cookiejar.CookieJar) -> None:
    """Persist a MozillaCookieJar if file-backed."""
    if isinstance(cookie_jar, http.cookiejar.MozillaCookieJar):
        path = Path(cookie_jar.filename)
        path.parent.mkdir(parents=True, exist_ok=True)
        cookie_jar.save(ignore_discard=True, ignore_expires=True)


DEFAULT_MIN_DELAY = 1.5
DEFAULT_MAX_DELAY = 3.5


class PoliteOpener:
    """Opener wrapper that inserts a random delay between consecutive HTTP requests."""

    def __init__(
        self,
        delegate: urllib.request.OpenerDirector,
        min_delay: float = DEFAULT_MIN_DELAY,
        max_delay: float = DEFAULT_MAX_DELAY,
    ) -> None:
        self.delegate = delegate
        self.min_delay = max(0.0, min_delay)
        self.max_delay = max(self.min_delay, max_delay)
        self._has_requested = False

    @property
    def handlers(self):
        return self.delegate.handlers

    @property
    def addheaders(self):
        return self.delegate.addheaders

    @addheaders.setter
    def addheaders(self, value):
        self.delegate.addheaders = value

    def sleep_before_request(self) -> None:
        if self._has_requested and self.max_delay > 0:
            time.sleep(random.uniform(self.min_delay, self.max_delay))
        self._has_requested = True

    def open(self, fullurl, data=None, timeout=30):
        self.sleep_before_request()
        return self.delegate.open(fullurl, data=data, timeout=timeout)


def build_opener(
    cookie_jar: http.cookiejar.CookieJar,
    min_delay: float = DEFAULT_MIN_DELAY,
    max_delay: float = DEFAULT_MAX_DELAY,
) -> PoliteOpener:
    """Build a polite urllib opener with cookie support and random inter-request delays."""
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookie_jar))
    opener.addheaders = [("User-Agent", DEFAULT_USER_AGENT)]
    return PoliteOpener(opener, min_delay=min_delay, max_delay=max_delay)


def build_opener_from_args(
    cookie_jar: http.cookiejar.CookieJar,
    args: argparse.Namespace,
) -> PoliteOpener:
    """Build a PoliteOpener honoring --min-delay / --max-delay CLI options."""
    return build_opener(
        cookie_jar,
        min_delay=getattr(args, "min_delay", DEFAULT_MIN_DELAY),
        max_delay=getattr(args, "max_delay", DEFAULT_MAX_DELAY),
    )


def default_creds_path(cli_path: Optional[Path] = None) -> Path:
    """Return the configured credentials file path."""
    if cli_path is not None:
        return cli_path
    env_path = os.environ.get("QNX_CREDS_FILE")
    if env_path:
        return Path(env_path).expanduser()
    return DEFAULT_CREDS_PATH


def load_saved_credentials(creds_path: Path) -> Optional[tuple[str, str]]:
    """Load persisted raw myQNX credentials from a JSON file if present."""
    try:
        fd = os.open(creds_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, encoding="utf-8") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise RuntimeError("The credentials file must be private and owned by this user.")
            data = json.load(handle)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        raise RuntimeError(f"Failed to read credentials file {creds_path}.") from None
    if not isinstance(data, dict):
        raise RuntimeError(f"Invalid credentials file {creds_path}.")

    username = data.get("username")
    password = data.get("password")
    if isinstance(username, str) and isinstance(password, str) and username and password:
        return username, password
    return None


def save_credentials(creds_path: Path, username: str, password: str) -> None:
    """Persist raw myQNX credentials atomically with 0600 permissions."""
    creds_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    payload = json.dumps({"username": username, "password": password}, indent=2) + "\n"

    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=creds_path.parent, prefix=".myqnx-", delete=False
    ) as handle:
        temp_path = Path(handle.name)
        try:
            os.fchmod(handle.fileno(), 0o600)
            handle.write(payload)
            handle.close()
            temp_path.replace(creds_path)
        finally:
            temp_path.unlink(missing_ok=True)


def resolve_credentials(
    cli_user: Optional[str] = None,
    cli_password: Optional[str] = None,
    password_stdin: bool = False,
    creds_path: Optional[Path] = None,
) -> Credentials:
    """Resolve myQNX credentials from CLI, env, saved file, ~/.netrc, or prompt."""
    resolved_path = default_creds_path(creds_path)

    username = cli_user or os.environ.get("MYQNX_USER") or os.environ.get("QNX_USERNAME")
    password = (
        cli_password
        or os.environ.get("MYQNX_PASSWORD")
        or os.environ.get("QNX_PASSWORD")
    )
    source = "cli" if (cli_user or cli_password) else ("env" if (username or password) else "")

    if password_stdin:
        password = sys.stdin.readline().rstrip("\r\n")
        source = source or "stdin"

    if not username or not password:
        saved = load_saved_credentials(resolved_path)
        if saved:
            saved_user, saved_pass = saved
            if not username:
                username = saved_user
                source = source or "file"
            if not password and username == saved_user:
                password = saved_pass
                source = source or "file"

    if not username or not password:
        try:
            nrc = netrc.netrc()
            for host in ("www.qnx.com", "qnx.com"):
                auth = nrc.authenticators(host)
                if auth:
                    if not username:
                        username = auth[0]
                        source = source or "netrc"
                    if not password and auth[2]:
                        password = auth[2]
                        source = source or "netrc"
                    break
        except (FileNotFoundError, netrc.NetrcParseError):
            pass

    if not username:
        if not sys.stdin.isatty():
            raise RuntimeError(
                "Missing myQNX username. Pass --username or set MYQNX_USER / QNX_USERNAME."
            )
        username = input("myQNX Email: ").strip()
        source = "prompt"

    if not password:
        if not sys.stdin.isatty():
            raise RuntimeError(
                "Missing myQNX password. Pass --password-stdin or set MYQNX_PASSWORD / QNX_PASSWORD."
            )
        password = getpass.getpass("myQNX Password: ")
        source = "prompt"

    if not username or not password:
        raise RuntimeError("Both myQNX username and password are required.")

    return Credentials(username=username, password=password, source=source or "unknown")


class _StopAfterLoginRedirect(urllib.request.HTTPRedirectHandler):
    """Stop following redirects once login succeeds and leaves login.html."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if "login.html" not in newurl:
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open_login_post(
    opener: object,
    req: urllib.request.Request,
    skip_landing_redirect: bool,
) -> tuple[str, str]:
    """Submit login POST, optionally skipping the slow /account/index.html redirect."""
    base_opener = opener.delegate if isinstance(opener, PoliteOpener) else opener
    if skip_landing_redirect and isinstance(base_opener, urllib.request.OpenerDirector):
        cookie_proc = next(
            (h for h in base_opener.handlers if isinstance(h, urllib.request.HTTPCookieProcessor)),
            None,
        )
        if cookie_proc is not None:
            if isinstance(opener, PoliteOpener):
                opener.sleep_before_request()
            post_opener = urllib.request.build_opener(cookie_proc, _StopAfterLoginRedirect())
            post_opener.addheaders = list(base_opener.addheaders)
            try:
                with post_opener.open(req, timeout=60) as resp:
                    return resp.geturl(), decode_response(resp, resp.read())
            except urllib.error.HTTPError as exc:
                location = exc.headers.get("Location") if exc.headers else None
                if exc.code in (301, 302, 303, 307, 308) and location and "login.html" not in location:
                    return urllib.parse.urljoin(req.full_url, location), ""
                raise

    with opener.open(req, timeout=60) as resp:  # type: ignore[attr-defined]
        return resp.geturl(), decode_response(resp, resp.read())


def authenticate(
    opener: urllib.request.OpenerDirector,
    username: str,
    password: str,
    login_url: str = LOGIN_URL,
    returnaddress: str = "",
) -> tuple[str, str]:
    """Authenticate against the myQNX login form.

    Returns (final_url, html_body) after login submission.
    """
    with opener.open(login_url, timeout=60) as resp:
        login_html = decode_response(resp, resp.read())
        current_url = resp.geturl()

    form_parser = LoginFormParser()
    form_parser.feed(login_html)
    form = form_parser.find_login_form()
    if form is None:
        raise RuntimeError(f"Could not locate myQNX login form at {current_url}")

    action = str(form["action"] or login_url)
    post_url = urllib.parse.urljoin(current_url, action)

    inputs = dict(form["inputs"])  # type: ignore[arg-type]
    payload: dict[str, str] = {}
    for key, val in inputs.items():
        if key not in ("userlogin", "password"):
            payload[key] = str(val)
    payload["userlogin"] = username
    payload["password"] = password
    payload["returnaddress"] = returnaddress

    encoded = urllib.parse.urlencode(payload).encode("utf-8")
    req = urllib.request.Request(
        post_url,
        data=encoded,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Referer": current_url,
        },
        method="POST",
    )

    final_url, post_html = _open_login_post(
        opener, req, skip_landing_redirect=(returnaddress == "")
    )

    post_parser = LoginFormParser()
    post_parser.feed(post_html)
    if post_parser.find_login_form() is not None and "login.html" in final_url:
        raise RuntimeError(
            "myQNX authentication failed (login form re-displayed). "
            "Check your email address and password."
        )

    return final_url, post_html


def authenticate_and_persist(
    opener: urllib.request.OpenerDirector,
    args: argparse.Namespace,
    cookie_jar: Optional[http.cookiejar.CookieJar] = None,
    returnaddress: str = "",
) -> Credentials:
    """Resolve credentials, authenticate with myQNX, and persist raw credentials."""
    creds_path = default_creds_path(args.creds_file)
    creds = resolve_credentials(
        cli_user=args.username,
        cli_password=args.password,
        password_stdin=args.password_stdin,
        creds_path=creds_path,
    )

    authenticate(opener, creds.username, creds.password, returnaddress=returnaddress)

    if cookie_jar is not None:
        save_cookie_jar(cookie_jar)

    if not args.no_save_credentials:
        existing = load_saved_credentials(creds_path)
        if existing != (creds.username, creds.password):
            save_credentials(creds_path, creds.username, creds.password)
            print(f"Saved myQNX credentials to {creds_path} (mode 600)", file=sys.stderr)

    return creds


def add_auth_args(parser: argparse.ArgumentParser) -> None:
    """Attach standard myQNX authentication and credential-persistence flags."""
    parser.add_argument(
        "-u", "--username",
        help="myQNX account email (or set MYQNX_USER / QNX_USERNAME)",
    )
    parser.add_argument(
        "-p", "--password",
        help="myQNX account password (or set MYQNX_PASSWORD / QNX_PASSWORD)",
    )
    parser.add_argument(
        "--password-stdin",
        action="store_true",
        help="Read myQNX password from stdin",
    )
    parser.add_argument(
        "--creds-file",
        type=Path,
        help=f"Path to raw credentials JSON file (default: {DEFAULT_CREDS_PATH})",
    )
    parser.add_argument(
        "--no-save-credentials",
        action="store_true",
        help="Do not persist raw credentials to disk after successful login",
    )
    parser.add_argument(
        "--cookie-jar",
        type=Path,
        help="Optional Mozilla-format cookie file to load/save session cookies",
    )
    parser.add_argument(
        "--min-delay",
        type=float,
        default=DEFAULT_MIN_DELAY,
        help=f"Minimum random delay in seconds between requests (default: {DEFAULT_MIN_DELAY})",
    )
    parser.add_argument(
        "--max-delay",
        type=float,
        default=DEFAULT_MAX_DELAY,
        help=f"Maximum random delay in seconds between requests (default: {DEFAULT_MAX_DELAY})",
    )
