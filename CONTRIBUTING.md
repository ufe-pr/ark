# Contributing to Ark

## Develop and test locally

Use Python 3.11 or later. From the repository root, create a virtual environment and install Ark in editable mode.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e . pytest
.venv/bin/python -m pytest -q
```

The default suite runs offline against the installed `ark` command. See the [acceptance test guide](tests/acceptance/README.md) for the opt-in QNX lifecycle tests.

## Report a bug or propose a change

Include the command you ran, what you expected, and what happened. For setup and runtime issues, include your host platform, target architecture, and QNX SDP version where known. Remove credentials and license keys from shared logs.

For a pull request, describe the change and include the tests you ran. Update affected examples and documentation alongside CLI changes.
