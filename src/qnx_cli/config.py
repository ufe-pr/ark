"""Project discovery and layered configuration."""

from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from ruamel.yaml import YAML, YAMLError


PROJECT_FILE = "qnx.yaml"
LOCAL_FILE = Path(".qnx/config/local.yaml")
ACTIONS = ("build", "deploy", "run", "clean")

NonEmptyString = Annotated[str, Field(min_length=1)]


class ConfigError(ValueError):
    """A project configuration could not be found or used."""


class ConfigModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ProjectMetadata(ConfigModel):
    name: NonEmptyString


class ToolchainConfig(ConfigModel):
    sdp: NonEmptyString
    architecture: NonEmptyString


class ActionConfig(ConfigModel):
    strategy: NonEmptyString
    args: dict[str, Any] = Field(default_factory=dict)


class TargetConfig(ConfigModel):
    host: NonEmptyString
    user: NonEmptyString
    architecture: NonEmptyString
    port: Annotated[int, Field(ge=1, le=65535)] = 22


class ProjectConfig(ConfigModel):
    version: Annotated[int, Field(ge=1, le=1)]
    project: ProjectMetadata
    toolchain: ToolchainConfig
    build: ActionConfig | None = None
    deploy: ActionConfig | None = None
    run: ActionConfig | None = None
    clean: ActionConfig | None = None
    targets: dict[str, TargetConfig] = Field(default_factory=dict)


def find_project_root(start: Path | None = None) -> Path:
    directory = (start if start is not None else Path.cwd()).resolve()
    for ancestor in (directory, *directory.parents):
        if (ancestor / PROJECT_FILE).is_file():
            return ancestor
    raise ConfigError(f"No {PROJECT_FILE} found in {directory} or its ancestors")


def _read_mapping(path: Path) -> dict[str, Any]:
    try:
        with path.open(encoding="utf-8") as stream:
            data = YAML(typ="safe").load(stream)
    except YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        location = f" (line {mark.line + 1}, column {mark.column + 1})" if mark else ""
        raise ConfigError(f"Invalid YAML in {path}{location}") from None
    except (OSError, UnicodeError) as exc:
        reason = exc.strerror if isinstance(exc, OSError) else "expected UTF-8 text"
        raise ConfigError(f"Cannot read {path} ({reason})") from None
    if not isinstance(data, dict) or any(not isinstance(key, str) for key in data):
        raise ConfigError(f"Expected a mapping with string keys in {path}")
    return data


def _validation_message(exc: ValidationError) -> str:
    errors = exc.errors(include_url=False, include_context=False, include_input=False)
    return ", ".join(
        f"{'.'.join(map(str, error['loc'])) or 'configuration'} ({error['msg']})"
        for error in errors
    )


def _validate_project(data: dict[str, Any], path: Path) -> ProjectConfig:
    try:
        return ProjectConfig.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(f"Invalid configuration in {path}. {_validation_message(exc)}") from None


def _merge_action(lower: ActionConfig | None, upper: dict[str, Any]) -> dict[str, Any]:
    if lower is None:
        return upper
    strategy = upper.get("strategy", lower.strategy)
    args = upper.get("args", {})
    if strategy == lower.strategy and isinstance(args, dict):
        args = {**lower.args, **args}
    return {**upper, "strategy": strategy, "args": args}


def load_project_config(project_root: Path) -> ProjectConfig:
    shared_path = project_root / PROJECT_FILE
    shared = _validate_project(_read_mapping(shared_path), shared_path)
    local_path = project_root / LOCAL_FILE
    try:
        local_path.lstat()
    except FileNotFoundError:
        return shared
    except OSError as exc:
        raise ConfigError(f"Cannot access {local_path} ({exc.strerror})") from None

    local = _read_mapping(local_path)
    effective = dict(shared)
    for field, value in local.items():
        if field in ACTIONS and isinstance(value, dict):
            value = _merge_action(effective[field], value)
        elif field in ("project", "toolchain", "targets") and isinstance(value, dict):
            value = {**dict(effective[field]), **value}
        effective[field] = value
    return _validate_project(effective, local_path)


def resolve_action(
    config: ProjectConfig,
    action: str,
    *,
    strategy: str | None = None,
    overrides: Mapping[str, Any] | None = None,
) -> ActionConfig:
    if action not in ACTIONS:
        raise ConfigError(f"Unknown action {action}")
    configured = getattr(config, action)
    if configured is None and strategy is None:
        raise ConfigError(f"No strategy configured for {action}")
    cli: dict[str, Any] = {"args": dict(overrides or {})}
    if strategy is not None:
        cli["strategy"] = strategy
    try:
        return ActionConfig.model_validate(_merge_action(configured, cli))
    except ValidationError as exc:
        raise ConfigError(f"Invalid {action} configuration. {_validation_message(exc)}") from None
