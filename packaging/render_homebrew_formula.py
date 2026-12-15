"""Render a Homebrew formula for a tested arkup source distribution."""

import argparse
import hashlib
import json
import platform
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from pathlib import Path


def render(sdist: Path, url: str) -> str:
    with tarfile.open(sdist) as archive:
        with archive.extractfile(f"{sdist.name.removesuffix('.tar.gz')}/pyproject.toml") as metadata:
            config = tomllib.loads(metadata.read().decode())
    with tempfile.TemporaryDirectory() as temporary:
        report = Path(temporary) / "resolution.json"
        subprocess.run([
            sys.executable, "-m", "pip", "--isolated", "install", "--index-url", "https://pypi.org/simple",
            "--dry-run", "--ignore-installed", "--only-binary=:all:",
            "--report", str(report), str(sdist), *config["build-system"]["requires"],
        ], check=True, stdout=sys.stderr)
        packages = json.loads(report.read_text())["install"]

    resources = []
    for package in sorted(packages, key=lambda package: package["metadata"]["name"].lower()):
        name = package["metadata"]["name"]
        if name == config["project"]["name"]:
            continue
        download = package["download_info"]
        resources.append(f'''  resource {json.dumps(name)} do
    url {json.dumps(download["url"])}
    sha256 "{download["archive_info"]["hashes"]["sha256"]}"
  end''')
    with sdist.open("rb") as stream:
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
    resource_blocks = "\n\n".join(resources)
    return f'''class Ark < Formula
  include Language::Python::Virtualenv

  desc "Build and run QNX projects"
  homepage "https://github.com/ufe-pr/ark"
  url {json.dumps(url)}
  sha256 "{checksum}"
  license {json.dumps(config["project"]["license"])}

  depends_on arch: :arm64
  depends_on :macos
  depends_on "lima"
  depends_on "python@3.13"
  depends_on "qemu"

{resource_blocks}

  def install
    wheelhouse = buildpath/"wheels"
    wheelhouse.mkpath
    resources.each do |wheel|
      archive = wheel.cached_download
      wheel.verify_download_integrity(archive)
      cp archive, wheelhouse/wheel.downloader.basename
    end
    python = Formula["python@3.13"].opt_bin/"python3.13"
    virtualenv_create(libexec, python, system_site_packages: false)
    system python, "-m", "pip", "--python=#{{libexec}}/bin/python", "install", "--no-index", "--find-links", wheelhouse, "."
    bin.install_symlink libexec/"bin/ark"
  end

  test do
    system bin/"ark", "init", "hello"
    assert_path_exists testpath/"hello/arkcfg.yaml"
    assert_path_exists testpath/"hello/main.c"
  end
end
'''


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sdist", type=Path, help="Path to the arkup .tar.gz source distribution")
    parser.add_argument("--url", help="Published URL for the exact archive. Defaults to a local file URL.")
    args = parser.parse_args()
    if (platform.system(), platform.machine(), sys.version_info[:2]) != ("Darwin", "arm64", (3, 13)):
        parser.error("Run with Homebrew Python 3.13 on Apple Silicon to resolve matching wheels.")
    sdist = args.sdist.resolve(strict=True)
    print(render(sdist, args.url or sdist.as_uri()), end="")


if __name__ == "__main__":
    main()
