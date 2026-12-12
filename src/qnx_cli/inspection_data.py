"""Render configuration and plans as data, with sensitive fields masked."""

from io import StringIO
from typing import Any

from ruamel.yaml import YAML


_SENSITIVE = {
    "access_key", "access_token", "api_key", "authorization", "client_secret", "credentials",
    "license_key", "passphrase", "password", "private_key", "refresh_token", "secret", "token",
}


def redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: "<redacted>" if key.casefold().replace("-", "_") in _SENSITIVE else redact(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value


def yaml_text(value: Any) -> str:
    yaml = YAML(typ="safe")
    yaml.default_flow_style = False
    yaml.sort_base_mapping_type_on_output = False
    output = StringIO()
    yaml.dump(redact(value), output)
    return output.getvalue()
