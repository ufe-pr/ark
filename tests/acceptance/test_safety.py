"""User-visible protections around secrets, artifacts, and local files."""

import json
import shlex

import pytest


@pytest.mark.parametrize("command", [
    ("config", "show", "--origin", "--json"),
    ("config", "show", "--json"),
])
def test_sensitive_configuration_values_are_redacted(checkout, command):
    folder = checkout.root / ".qnx/strategies"
    folder.mkdir(parents=True)
    (folder / "private.py").write_text('raise AssertionError("inspection imported project")\n')
    secret = "acceptance-private-value"
    checkout.configure(actions={"private": {"strategy": "project:private", "args": {"password": secret}}})
    result = checkout.run(*command)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)
    assert secret not in result.stdout + result.stderr
    assert "redacted" in result.stdout.lower()


@pytest.mark.parametrize("kind", ["malformed", "public", "symlink"])
def test_unusable_saved_credentials_are_rejected_without_disclosure(checkout, tmp_path, kind):
    credentials = tmp_path / "credentials.json"
    secret = "acceptance-password"
    credentials.write_text(json.dumps({"email": "test@example.invalid", "password": secret}))
    credentials.chmod(0o600)
    if kind == "malformed":
        credentials.write_text('{"password":')
    elif kind == "public":
        credentials.chmod(0o644)
    else:
        link = tmp_path / "credentials-link.json"
        link.symlink_to(credentials)
        credentials = link
    checkout.env["QNX_CREDS_FILE"] = str(credentials)
    result = checkout.run("up", "--check-entitlement")
    assert result.returncode != 0
    assert secret not in result.stdout + result.stderr
    assert "sign-in" in result.stderr.lower() or "credentials" in result.stderr.lower()


def test_deploy_reports_a_missing_artifact_before_contacting_a_target(checkout):
    checkout.configure(targets={"lab": {
        "arch": "x86_64", "connections": {"runtime": {"kind": "ssh", "host": "example.invalid", "user": "qnx"}},
        "actions": {"deploy": {"strategy": "scp.copy", "args": {
            "connection": "runtime", "source": "build/missing", "destination": "/tmp/hello",
        }}},
    }})
    result = checkout.run("deploy", "--target", "lab")
    assert result.returncode != 0
    assert "build/missing" in result.stderr
    from pathlib import Path
    assert not Path(checkout.env["QNX_ACCEPTANCE_EXTERNAL_CALLS"]).exists()


def test_invalid_installer_is_never_executed(checkout):
    installer = checkout.root / "unverified.run"
    marker = checkout.root / "UNVERIFIED_INSTALLER_EXECUTED"
    installer.write_text("#!/bin/sh\ntouch " + shlex.quote(str(marker)) + "\n")
    installer.chmod(0o700)
    result = checkout.run("up", "--installer", str(installer))
    assert result.returncode != 0
    assert any(term in result.stderr.lower() for term in ("checksum", "integrity", "unverified", "does not match"))
    assert not (checkout.root / "UNVERIFIED_INSTALLER_EXECUTED").exists()
