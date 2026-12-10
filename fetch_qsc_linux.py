#!/usr/bin/env python3
"""Crawl qnx.com and download the latest QNX Software Center Linux installer."""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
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

QSC_GROUP_URL = f"{QNX_BASE_URL}/download/group.html?programid=29178"


@dataclass(frozen=True)
class InstallerInfo:
    """Metadata discovered from the QNX Download Center for a Linux installer."""

    program_id: str
    title: str
    filename: str
    download_url: str
    feature_url: str
    expected_size: Optional[int] = None
    expected_md5: Optional[str] = None


def discover_linux_installer(
    opener: urllib.request.OpenerDirector,
    group_url: str = QSC_GROUP_URL,
) -> InstallerInfo:
    """Crawl the QNX Software Center group page and feature page for Linux binary metadata."""
    with opener.open(group_url, timeout=30) as resp:
        html = decode_response(resp, resp.read())

    parser = LinkParser()
    parser.feed(html)

    feature_titles: dict[str, str] = {}
    linux_downloads: list[tuple[str, str, str]] = []

    for href, text in parser.links:
        feat_match = re.search(r"/download/feature\.html\?programid=(\d+)", href)
        if feat_match and text and "release notes" not in text.lower():
            feature_titles[feat_match.group(1)] = text

        dl_match = re.search(r"(/download/download/(\d+)/([^/?#\"']+))", href)
        if dl_match:
            rel_path, prog_id, filename = dl_match.groups()
            if "linux" in filename.lower() and filename.lower().endswith(".run"):
                linux_downloads.append((prog_id, filename, urllib.parse.urljoin(group_url, rel_path)))

    if not linux_downloads:
        raise RuntimeError(
            f"Could not find a QNX Software Center Linux .run link on {group_url}"
        )

    program_id, filename, download_url = linux_downloads[0]
    feature_url = urllib.parse.urljoin(
        group_url, f"/download/feature.html?programid={program_id}"
    )
    title = feature_titles.get(program_id, filename)

    expected_size, expected_md5 = _fetch_feature_metadata(opener, feature_url)
    return InstallerInfo(
        program_id=program_id,
        title=title,
        filename=filename,
        download_url=download_url,
        feature_url=feature_url,
        expected_size=expected_size,
        expected_md5=expected_md5,
    )


def _fetch_feature_metadata(
    opener: urllib.request.OpenerDirector,
    feature_url: str,
) -> tuple[Optional[int], Optional[str]]:
    with opener.open(feature_url, timeout=30) as resp:
        html = decode_response(resp, resp.read())

    plain = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))

    size_match = re.search(r"Check Sum:\s*\d+\s+(\d+)", plain)
    expected_size = int(size_match.group(1)) if size_match else None

    md5_match = re.search(r"MD5 Sum:\s*([0-9a-fA-F]{32})", plain)
    expected_md5 = md5_match.group(1).lower() if md5_match else None

    return expected_size, expected_md5


def download_installer(
    opener: urllib.request.OpenerDirector,
    installer: InstallerInfo,
    output_path: Path,
    make_executable: bool = True,
    *,
    show_progress: bool = True,
) -> Path:
    """Download the installer binary using the authenticated session and verify it."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    part_path = output_path.with_name(f"{output_path.name}.part")

    req = urllib.request.Request(
        installer.download_url,
        headers={"Referer": installer.feature_url},
    )

    with opener.open(req, timeout=60) as resp:
        content_type = (resp.headers.get("Content-Type") or "").lower()
        final_url = resp.geturl()

        if "text/html" in content_type:
            snippet = decode_response(resp, resp.read(65536))
            if "login.html" in final_url or 'name="userlogin"' in snippet:
                raise RuntimeError(
                    "Download redirected to login page; session is not authenticated."
                )
            title_match = re.search(r"<title>([\s\S]*?)</title>", snippet, re.I)
            title = title_match.group(1).strip() if title_match else "HTML response"
            raise RuntimeError(
                f"Expected binary installer but received HTML ({title}) from {final_url}"
            )

        content_length_hdr = resp.headers.get("Content-Length")
        total_bytes = (
            int(content_length_hdr)
            if content_length_hdr and content_length_hdr.isdigit()
            else installer.expected_size
        )

        md5_hasher = hashlib.md5()
        downloaded = 0
        chunk_size = 1024 * 128

        try:
            with open(part_path, "wb") as out_file:
                while True:
                    chunk = resp.read(chunk_size)
                    if not chunk:
                        break
                    out_file.write(chunk)
                    md5_hasher.update(chunk)
                    downloaded += len(chunk)
                    if show_progress:
                        _print_progress(downloaded, total_bytes)
        except Exception:
            if part_path.exists():
                part_path.unlink()
            raise

        if show_progress and sys.stderr.isatty():
            sys.stderr.write("\n")

    if downloaded == 0:
        part_path.unlink(missing_ok=True)
        raise RuntimeError("Downloaded 0 bytes from server.")

    if installer.expected_size is not None and downloaded != installer.expected_size:
        part_path.unlink(missing_ok=True)
        raise RuntimeError(
            f"Size mismatch: downloaded {downloaded} bytes, expected {installer.expected_size} bytes."
        )

    actual_md5 = md5_hasher.hexdigest().lower()
    if installer.expected_md5 is not None and actual_md5 != installer.expected_md5:
        part_path.unlink(missing_ok=True)
        raise RuntimeError(
            f"MD5 mismatch: got {actual_md5}, expected {installer.expected_md5}."
        )

    os.replace(part_path, output_path)
    if make_executable:
        output_path.chmod(0o755)
    return output_path


def _print_progress(downloaded: int, total: Optional[int]) -> None:
    if not sys.stderr.isatty():
        return
    mb = downloaded / (1024 * 1024)
    if total and total > 0:
        pct = min(100.0, downloaded * 100.0 / total)
        total_mb = total / (1024 * 1024)
        sys.stderr.write(f"\rDownloading: {mb:6.2f} / {total_mb:6.2f} MB ({pct:5.1f}%)")
    else:
        sys.stderr.write(f"\rDownloading: {mb:6.2f} MB")
    sys.stderr.flush()


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Crawl qnx.com and download the latest QNX Software Center Linux installer."
    )
    add_auth_args(parser)
    parser.add_argument(
        "-o", "--output",
        type=Path,
        help="Output file path or directory (defaults to current directory + discovered filename)",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="Crawl and print the discovered Linux installer metadata without downloading",
    )
    parser.add_argument(
        "--no-chmod",
        action="store_true",
        help="Do not mark the downloaded .run file executable",
    )
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    cookie_jar = create_cookie_jar(args.cookie_jar)
    opener = build_opener_from_args(cookie_jar, args)

    try:
        installer = discover_linux_installer(opener)
    except (urllib.error.URLError, RuntimeError) as exc:
        print(f"Error discovering QSC Linux installer: {exc}", file=sys.stderr)
        return 1

    print(f"Discovered: {installer.title}")
    print(f"  Filename: {installer.filename}")
    print(f"  URL:      {installer.download_url}")
    if installer.expected_size is not None:
        print(f"  Size:     {installer.expected_size} bytes")
    if installer.expected_md5 is not None:
        print(f"  MD5:      {installer.expected_md5}")

    if args.list:
        return 0

    try:
        print("Authenticating with myQNX...")
        authenticate_and_persist(opener, args, cookie_jar=cookie_jar)

        if args.output is None:
            output_path = Path.cwd() / installer.filename
        elif args.output.is_dir():
            output_path = args.output / installer.filename
        else:
            output_path = args.output

        print(f"Downloading to {output_path}...")
        saved = download_installer(
            opener,
            installer,
            output_path,
            make_executable=not args.no_chmod,
        )
    except (urllib.error.URLError, RuntimeError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(f"Saved verified installer to {saved}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
