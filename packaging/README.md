# Ark release checklist

The project repository is `ufe-pr/ark`. Publish Python distributions under `arkup`. The Homebrew tap will live at `ufe-pr/homebrew-tap` with the formula at `Formula/ark.rb`. Both channels expose `ark`.

1. Confirm the release version, project license, and PyPI project ownership. Build the wheel and source distribution with `python -m build` from the release commit and run the acceptance suite against the installed wheel.
2. On Apple Silicon with Homebrew Python 3.13, render the candidate from the exact source distribution. With a local tap checked out at `../homebrew-tap`, run the following from the project root.

   ```sh
   python3.13 packaging/render_homebrew_formula.py dist/arkup-0.1.0.tar.gz > ../homebrew-tap/Formula/ark.rb
   ```

   The formula uses the local archive for this test and verifies its checksum. It pins the compatible Python wheels so the Homebrew build can install from a local wheel directory. Run `brew install --build-from-source` and `brew test` with the local tap’s qualified formula name. The formula test scaffolds a project without requiring a QNX license.
3. Follow the [demo walkthrough](../README.md#run-the-demo-on-qnx-80) on a fresh Apple Silicon setup with the candidate installed. Verify the Python install on native x86-64 Linux separately. Attach the tested wheel and source archive to the corresponding GitHub release.
4. Generate the public formula with `--url` set to the GitHub release URL for that exact source archive. Verify its checksum, install and test it, then update the tap.
5. Register the PyPI Trusted Publisher for `arkup` with owner `ufe-pr`, repository `ark`, workflow `publish-pypi.yml`, and environment `pypi`. Run [Publish to PyPI](../.github/workflows/publish-pypi.yml) with the release tag. It uploads the wheel and source archive from the GitHub release. Check `brew install ufe-pr/tap/ark` and `pipx install arkup` from clean environments.

## QNX Global Hackathon

Submit Ark under **Developer Tooling & Host Tools**. Publish the source repository with the root `LICENSE` visible on GitHub, link the [QNX 8.0 walkthrough](../README.md#run-the-demo-on-qnx-80), and include the project description and a public YouTube demonstration under three minutes. Show the generated x86-64 application building, deploying to QNX 8.0 in QEMU, and printing `Hello from QNX!`. The checkout install gives judges a reproducible path while the tap and PyPI release are prepared. [Official rules](https://qnx.devpost.com/rules)
