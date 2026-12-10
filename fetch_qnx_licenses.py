#!/usr/bin/env python3
"""Log into myQNX, open the License Manager, and extract license keys."""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Optional

from qnx_auth import (
    QNX_BASE_URL,
    LinkParser,
    add_auth_args,
    authenticate_and_persist,
    build_opener_from_args,
    create_cookie_jar,
    decode_response,
)

LICENSE_MANAGER_URL = f"{QNX_BASE_URL}/account/dashboard/"
USER_PRODUCTS_URL = f"{QNX_BASE_URL}/account/get_user_products.php"
ACCOUNT_INDEX_URL = f"{QNX_BASE_URL}/account/index.html"

# Typical QNX license keys are uppercase alphanumeric groups separated by hyphens
# (e.g., XXXX-XXXX-XXXX-XXXX or XXXXXX-XXXXXX-XXXXXX).
QNX_KEY_RE = re.compile(r"\b[A-Z0-9]{4,8}(?:-[A-Z0-9]{4,8}){2,5}\b")
LABELED_KEY_RE = re.compile(
    r"(?:license[_\s-]*key|product[_\s-]*key|activation[_\s-]*key)\s*[:=]\s*[\"']?([A-Za-z0-9-]{10,64})[\"']?",
    re.IGNORECASE,
)
JSON_KEY_RE = re.compile(
    r'"(?:license[_-]?key|licenseKey|key|serial[_-]?number|serialNumber)"\s*:\s*"([A-Za-z0-9-]{8,64})"',
    re.IGNORECASE,
)


@dataclass(frozen=True)
class LicenseEntry:
    """Extracted license key and optional metadata from the License Manager."""

    license_key: str
    product: Optional[str] = None
    serial_number: Optional[str] = None
    status: Optional[str] = None
    source_url: Optional[str] = None


class _TableParser(HTMLParser):
    """Parse HTML tables into lists of rows (list of cell strings)."""

    def __init__(self) -> None:
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self._in_table = False
        self._current_table: list[list[str]] = []
        self._current_row: Optional[list[str]] = None
        self._in_cell = False
        self._cell_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        tag_l = tag.lower()
        if tag_l == "table":
            self._in_table = True
            self._current_table = []
        elif tag_l == "tr" and self._in_table:
            self._current_row = []
        elif tag_l in ("td", "th") and self._current_row is not None:
            self._in_cell = True
            self._cell_parts = []

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._cell_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l in ("td", "th") and self._in_cell:
            cell = re.sub(r"\s+", " ", "".join(self._cell_parts)).strip()
            assert self._current_row is not None
            self._current_row.append(cell)
            self._in_cell = False
            self._cell_parts = []
        elif tag_l == "tr" and self._current_row is not None:
            if any(self._current_row):
                self._current_table.append(self._current_row)
            self._current_row = None
        elif tag_l == "table" and self._in_table:
            if self._current_table:
                self.tables.append(self._current_table)
            self._in_table = False
            self._current_table = []


class _AutoFormParser(HTMLParser):
    """Detect SAML/SSO or auto-submitted intermediate forms."""

    def __init__(self) -> None:
        super().__init__()
        self.action: Optional[str] = None
        self.method: str = "post"
        self.inputs: dict[str, str] = {}
        self._in_form = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        tag_l = tag.lower()
        attr_map = dict(attrs)
        if tag_l == "form" and self.action is None:
            self._in_form = True
            self.action = attr_map.get("action") or ""
            self.method = (attr_map.get("method") or "post").lower()
        elif tag_l == "input" and self._in_form:
            name = attr_map.get("name")
            if name:
                self.inputs[name] = attr_map.get("value") or ""

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "form" and self._in_form:
            self._in_form = False


def _fetch_page_following_client_redirects(
    opener: urllib.request.OpenerDirector,
    url: str,
    max_hops: int = 5,
    timeout: int = 60,
) -> tuple[str, str, str]:
    """Fetch a URL, following HTTP redirects plus HTML meta-refresh and SAML auto-forms."""
    current_url = url
    method = "GET"
    data: Optional[bytes] = None
    headers: dict[str, str] = {}

    for _ in range(max_hops):
        req = urllib.request.Request(current_url, data=data, headers=headers, method=method)
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read()
            final_url = resp.geturl()
            content_type = (resp.headers.get("Content-Type") or "").lower()
            text = decode_response(resp, raw)

        if "application/json" in content_type:
            return final_url, content_type, text

        # Check for HTML meta refresh
        meta_match = re.search(
            r'<meta[^>]+http-equiv=["\']refresh["\'][^>]+content=["\'][^"\']*url=([^"\'>\s]+)',
            text,
            re.IGNORECASE,
        )
        if meta_match:
            current_url = urllib.parse.urljoin(final_url, meta_match.group(1))
            method = "GET"
            data = None
            headers = {"Referer": final_url}
            continue

        # Check for SAML / OIDC auto-submit form
        if any(tok in text for tok in ("SAMLRequest", "SAMLResponse", "RelayState")):
            form = _AutoFormParser()
            form.feed(text)
            if form.action and form.inputs:
                current_url = urllib.parse.urljoin(final_url, form.action)
                method = "POST" if form.method == "post" else "GET"
                encoded = urllib.parse.urlencode(form.inputs).encode("utf-8")
                if method == "POST":
                    data = encoded
                    headers = {
                        "Content-Type": "application/x-www-form-urlencoded",
                        "Referer": final_url,
                    }
                else:
                    sep = "&" if "?" in current_url else "?"
                    current_url = f"{current_url}{sep}{encoded.decode('utf-8')}"
                    data = None
                    headers = {"Referer": final_url}
                continue

        return final_url, content_type, text

    raise RuntimeError(f"Exceeded {max_hops} client redirect hops starting from {url}")


def _looks_like_date_or_non_key(candidate: str) -> bool:
    """Filter out obvious non-keys such as ISO dates or all-numeric strings."""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:-\d+)?", candidate):
        return True
    if candidate.replace("-", "").isdigit() and len(candidate) < 16:
        return True
    return False


def extract_licenses_from_content(
    content: str,
    content_type: str,
    source_url: str,
) -> list[LicenseEntry]:
    """Extract license keys and associated product fields from JSON or HTML."""
    entries_by_key: dict[str, LicenseEntry] = {}

    def record(
        key: str,
        product: Optional[str] = None,
        serial_number: Optional[str] = None,
        status: Optional[str] = None,
    ) -> None:
        clean_key = key.strip()
        if not clean_key or _looks_like_date_or_non_key(clean_key):
            return
        existing = entries_by_key.get(clean_key)
        if existing is None:
            entries_by_key[clean_key] = LicenseEntry(
                license_key=clean_key,
                product=product,
                serial_number=serial_number,
                status=status,
                source_url=source_url,
            )
        else:
            entries_by_key[clean_key] = LicenseEntry(
                license_key=clean_key,
                product=existing.product or product,
                serial_number=existing.serial_number or serial_number,
                status=existing.status or status,
                source_url=existing.source_url or source_url,
            )

    if "application/json" in content_type or content.lstrip().startswith(("{", "[")):
        try:
            parsed = json.loads(content)
            _extract_from_json_obj(parsed, record)
        except json.JSONDecodeError:
            pass

    # 1. Inspect HTML tables first for structured product / serial / status columns
    table_parser = _TableParser()
    table_parser.feed(content)
    for table in table_parser.tables:
        if len(table) < 2:
            continue
        headers = [h.lower() for h in table[0]]
        key_idx = next(
            (i for i, h in enumerate(headers) if "license" in h and "key" in h or h == "key"),
            None,
        )
        prod_idx = next(
            (i for i, h in enumerate(headers) if "product" in h or "description" in h or "name" in h),
            None,
        )
        serial_idx = next(
            (i for i, h in enumerate(headers) if "serial" in h),
            None,
        )
        status_idx = next(
            (i for i, h in enumerate(headers) if "status" in h or "state" in h),
            None,
        )
        if key_idx is not None:
            for row in table[1:]:
                if key_idx < len(row):
                    cell_val = row[key_idx]
                    matched = QNX_KEY_RE.findall(cell_val)
                    keys = matched if matched else ([cell_val] if len(cell_val) >= 10 else [])
                    product = row[prod_idx] if prod_idx is not None and prod_idx < len(row) else None
                    serial = row[serial_idx] if serial_idx is not None and serial_idx < len(row) else None
                    status = row[status_idx] if status_idx is not None and status_idx < len(row) else None
                    for k in keys:
                        record(k, product=product, serial_number=serial, status=status)

    # 1b. Inspect myQNX Registered Products cards (<div class='product-item ...'>)
    card_blocks = re.split(r"class=['\"]product-item(?:\s+[^'\"]*)?['\"]", content, flags=re.IGNORECASE)[1:]
    for block in card_blocks:
        block_plain = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", block))
        title_m = re.search(r"class=['\"][^'\"]*product-title[^'\"]*['\"][^>]*>(.*?)</div>", block, re.IGNORECASE | re.DOTALL)
        product = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", title_m.group(1))).strip() if title_m else None
        serial_m = re.search(r"Serial Number:\s*([A-Za-z0-9-]+)", block_plain, re.IGNORECASE)
        serial = serial_m.group(1).strip() if serial_m else None
        type_m = re.search(r"License Type:\s*(.*?)(?:End of Sale:|Serial Number:|$)", block_plain, re.IGNORECASE)
        status = type_m.group(1).strip() if type_m else None
        for km in LABELED_KEY_RE.finditer(block_plain):
            record(km.group(1), product=product, serial_number=serial, status=status)

    # 2. Scan JSON-like attributes/scripts and labeled fields
    for m in JSON_KEY_RE.finditer(content):
        if "serial" not in m.group(0).lower():
            record(m.group(1))

    plain = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", content))
    for m in LABELED_KEY_RE.finditer(plain):
        record(m.group(1))

    # 3. Scan plain text for QNX-style hyphenated license keys
    for m in QNX_KEY_RE.finditer(plain):
        record(m.group(0))

    return list(entries_by_key.values())


def _extract_from_json_obj(obj: object, record_fn) -> None:
    """Recursively walk a decoded JSON structure for license keys and metadata."""
    if isinstance(obj, list):
        for item in obj:
            _extract_from_json_obj(item, record_fn)
    elif isinstance(obj, dict):
        lower_map = {str(k).lower(): v for k, v in obj.items()}
        key_val = None
        for candidate_field in ("licensekey", "license_key", "key", "activationkey", "activation_key"):
            val = lower_map.get(candidate_field)
            if isinstance(val, str) and len(val.strip()) >= 8:
                key_val = val.strip()
                break
        if key_val:
            product = next(
                (
                    str(lower_map[f])
                    for f in (
                        "proddescription",
                        "prod_description",
                        "product",
                        "productname",
                        "product_name",
                        "name",
                        "description",
                    )
                    if isinstance(lower_map.get(f), str) and str(lower_map[f]).strip()
                ),
                None,
            )
            serial = next(
                (
                    str(lower_map[f])
                    for f in ("serial", "serialnumber", "serial_number")
                    if isinstance(lower_map.get(f), str) and str(lower_map[f]).strip()
                ),
                None,
            )
            status = next(
                (
                    str(lower_map[f])
                    for f in ("productstatus", "product_status", "status", "state")
                    if isinstance(lower_map.get(f), str) and str(lower_map[f]).strip()
                ),
                None,
            )
            record_fn(key_val, product=product, serial_number=serial, status=status)

        for v in obj.values():
            if isinstance(v, (dict, list)):
                _extract_from_json_obj(v, record_fn)


def discover_candidate_license_urls(html: str, base_url: str) -> list[str]:
    """Find candidate License Manager / Registered Products / API URLs in an HTML page."""
    candidates: list[str] = []
    seen: set[str] = set()

    parser = LinkParser()
    parser.feed(html)
    for href, text in parser.links:
        combined = f"{href} {text}".lower()
        if any(kw in combined for kw in ("license", "registered product", "dashboard", "entitlement")):
            if href.startswith(("javascript:", "#", "mailto:")):
                continue
            abs_url = urllib.parse.urljoin(base_url, href)
            parsed = urllib.parse.urlparse(abs_url)
            if (
                parsed.netloc.endswith("qnx.com")
                and parsed.path.startswith("/account/")
                and abs_url not in seen
                and "login.html" not in abs_url
                and "logout" not in abs_url
            ):
                seen.add(abs_url)
                candidates.append(abs_url)

    # Also inspect inline scripts for REST API endpoints mentioning license/product
    for m in re.finditer(r'["\']((?:https?://[^"\']+|/[^"\']+))["\']', html):
        path = m.group(1)
        if any(kw in path.lower() for kw in ("license", "product", "entitlement", "api/")) and not path.endswith(
            (".css", ".png", ".gif", ".jpg", ".svg", ".ico", ".js")
        ):
            abs_url = urllib.parse.urljoin(base_url, path)
            parsed = urllib.parse.urlparse(abs_url)
            if (
                parsed.netloc.endswith("qnx.com")
                and parsed.path.startswith("/account/")
                and abs_url not in seen
                and "login.html" not in abs_url
            ):
                seen.add(abs_url)
                candidates.append(abs_url)

    return candidates


def _extract_webreg_id(html: str) -> Optional[str]:
    """Extract WebRegID from the License Manager dashboard HTML."""
    match = re.search(r'id=["\']WebRegID["\'][^>]*>\s*([^<\s]+)\s*<', html, re.IGNORECASE)
    return match.group(1).strip() if match else None


def fetch_licenses(
    opener: urllib.request.OpenerDirector,
    dashboard_url: str = LICENSE_MANAGER_URL,
    dump_html: Optional[Path] = None,
) -> tuple[list[LicenseEntry], list[str]]:
    """Fetch the myQNX License Manager dashboard and extract license keys."""
    visited: list[str] = []
    all_entries: dict[str, LicenseEntry] = {}
    final_url = dashboard_url
    body = ""
    last_error: Optional[Exception] = None

    try:
        final_url, content_type, body = _fetch_page_following_client_redirects(
            opener, dashboard_url, timeout=30
        )
        visited.append(final_url)

        if "login.html" in final_url or 'name="userlogin"' in body:
            raise RuntimeError(
                f"Redirected to login page ({final_url}); session is not authenticated."
            )

        if dump_html is not None:
            dump_html.parent.mkdir(parents=True, exist_ok=True)
            dump_html.write_text(body, encoding="utf-8")

        for entry in extract_licenses_from_content(body, content_type, final_url):
            all_entries[entry.license_key] = entry

        # Primary License Manager backend endpoint: data.html?id=<WebRegID>
        webreg_id = _extract_webreg_id(body)
        if webreg_id:
            data_url = urllib.parse.urljoin(final_url, f"data.html?id={urllib.parse.quote(webreg_id)}")
            try:
                d_url, d_type, d_body = _fetch_page_following_client_redirects(
                    opener, data_url, timeout=30
                )
                visited.append(d_url)
                if "login.html" not in d_url:
                    for entry in extract_licenses_from_content(d_body, d_type, d_url):
                        all_entries[entry.license_key] = entry
                    if all_entries and dump_html is not None:
                        dump_html.write_text(d_body, encoding="utf-8")
            except (urllib.error.URLError, TimeoutError) as exc:
                last_error = exc
    except (urllib.error.URLError, TimeoutError) as exc:
        last_error = exc

    if not all_entries:
        candidate_urls = discover_candidate_license_urls(body, final_url) if body else []
        if USER_PRODUCTS_URL not in candidate_urls:
            candidate_urls.insert(0, USER_PRODUCTS_URL)
        for cand in candidate_urls[:4]:
            try:
                c_url, c_type, c_body = _fetch_page_following_client_redirects(opener, cand, timeout=30)
                visited.append(c_url)
                if "login.html" in c_url:
                    continue
                for entry in extract_licenses_from_content(c_body, c_type, c_url):
                    all_entries[entry.license_key] = entry
                if all_entries and dump_html is not None:
                    dump_html.write_text(c_body, encoding="utf-8")
                if all_entries:
                    break
            except (urllib.error.URLError, TimeoutError) as exc:
                last_error = exc
                continue

        if not all_entries and not visited and last_error is not None:
            raise last_error

        if not all_entries and final_url != ACCOUNT_INDEX_URL and ACCOUNT_INDEX_URL not in candidate_urls:
            try:
                a_url, a_type, a_body = _fetch_page_following_client_redirects(opener, ACCOUNT_INDEX_URL, timeout=30)
                visited.append(a_url)
                if "login.html" not in a_url:
                    for entry in extract_licenses_from_content(a_body, a_type, a_url):
                        all_entries[entry.license_key] = entry
            except (urllib.error.URLError, TimeoutError):
                pass

    return list(all_entries.values()), visited


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Log into myQNX and fetch license keys from the myQNX License Manager."
    )
    add_auth_args(parser)
    parser.add_argument(
        "--url",
        default=LICENSE_MANAGER_URL,
        help=f"License Manager URL (default: {LICENSE_MANAGER_URL})",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output extracted license entries as JSON",
    )
    parser.add_argument(
        "-o", "--output",
        type=Path,
        help="Optional path to write the extracted license key(s) or JSON",
    )
    parser.add_argument(
        "--dump-html",
        type=Path,
        help="Optional path to save the fetched License Manager response for debugging",
    )
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    cookie_jar = create_cookie_jar(args.cookie_jar)
    opener = build_opener_from_args(cookie_jar, args)

    try:
        print("Authenticating with myQNX...", file=sys.stderr)
        authenticate_and_persist(opener, args, cookie_jar=cookie_jar)

        print(f"Fetching License Manager ({args.url})...", file=sys.stderr)
        entries, visited = fetch_licenses(
            opener,
            dashboard_url=args.url,
            dump_html=args.dump_html,
        )
    except (urllib.error.URLError, TimeoutError, RuntimeError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if not entries:
        print(
            "No license keys matched on the License Manager page(s) visited:",
            file=sys.stderr,
        )
        for url in visited:
            print(f"  - {url}", file=sys.stderr)
        print(
            "Tip: re-run with --dump-html /tmp/qnx_dashboard.html to inspect the response structure.",
            file=sys.stderr,
        )
        return 2

    if args.json:
        output_text = json.dumps([asdict(e) for e in entries], indent=2) + "\n"
    else:
        lines: list[str] = []
        for e in entries:
            parts = [e.license_key]
            if e.product:
                parts.append(f"product={e.product}")
            if e.serial_number:
                parts.append(f"serial={e.serial_number}")
            if e.status:
                parts.append(f"status={e.status}")
            lines.append(" | ".join(parts))
        output_text = "\n".join(lines) + "\n"

    sys.stdout.write(output_text)

    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output_text, encoding="utf-8")
        print(f"Saved output to {args.output}", file=sys.stderr)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
