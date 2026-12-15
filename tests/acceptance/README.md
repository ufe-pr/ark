# Acceptance tests

Follow the [development setup](../../CONTRIBUTING.md#develop-and-test-locally), then run the suite from the repository root.

```sh
.venv/bin/python -m pytest -q
```

The suite uses the `ark` executable beside the test interpreter. Set `ARK_ACCEPTANCE_CLI` to the absolute path of another installed executable to test that build.

## Live QNX tests

The opt-in lifecycle tests require macOS, Lima, host QEMU, saved myQNX credentials with an active SDP 8.0 entitlement, and disk space for the test VMs. The harness answers the QNX installer prompts using the operator's standing acceptance of the license terms.

```sh
.venv/bin/python -m pytest -s tests/acceptance/test_live_lifecycle.py --run-live-acceptance
```

The tests use isolated Lima inventories and retain the build VM disks for inspection. Set `ARK_ACCEPTANCE_SSH_PORT` if port 32289 is already in use.
