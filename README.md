# Ark

Ark builds and runs C projects with QNX SDP 8.0. It sets up the SDK, builds executables, and deploys them to a QNX target over SSH. Build on Apple Silicon through Lima or directly on x86-64 Linux, then run on a QNX device or in QEMU.

## Install

On Apple Silicon, Homebrew installs Ark with Python, Lima, and QEMU.

```sh
brew install ufe-pr/tap/ark
```

You can also install Ark from PyPI with Python 3.11 or later.

```sh
pipx install arkup
```

Both install the `ark` command. To install from a checkout, run `pipx install .` in the repository root.

## Run the demo on QNX 8.0

This walkthrough uses Apple Silicon and an x86-64 QNX guest. Enable Rosetta for Lima, then accept and deploy a QNX SDP 8.0 entitlement in myQNX. If you installed Ark with pipx, install Lima and QEMU with `brew install lima qemu`. Run `ark up` in a terminal so you can respond to the QNX installer prompts.

```sh
ark init hello-demo
cd hello-demo
ark up
ark build
ssh-keygen -t ed25519 -f build/qemu-key
ark do image
ark down
ark do boot
ssh-keyscan -T 10 -t ed25519 -p 2222 127.0.0.1 > build/qemu-known-hosts
ark deploy
ark run
ark do stop
```

`ark run` prints `Hello from QNX!`. Lima builds the executable and generates the disk image. Host QEMU runs the guest after the build VM stops. Use `ark do logs` for guest serial output. If port 2222 is in use, choose a free port in the project's `boot` action and use that port in `ssh-keyscan`.

## Work with a project

`arkcfg.yaml` declares the build environment, target architecture, connections, and actions. Run `ark target list` and `ark action list` to see what the project exposes. Use `ark do ACTION` to run a named action, or `--target NAME` to choose among configured targets.

Use `ark doctor` to check the build environment. To use an existing SDK, run `ark up --sdp-root` with its absolute path inside the build environment. The [Rover example](examples/rover/) shows how to build, deploy, and check two services on a QNX target.

## Contributing

See the [contributing guide](CONTRIBUTING.md) to set up a development checkout and run the tests. Ark is released under the [MIT License](LICENSE).
