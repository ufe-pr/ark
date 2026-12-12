"""Load version 2 project data with source locations and explicit merge rules."""

from dataclasses import dataclass
from difflib import unified_diff
from math import isfinite
from pathlib import Path
from stat import S_ISREG
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator
from ruamel.yaml import YAML, YAMLError
from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.scalarfloat import ScalarFloat
from ruamel.yaml.scalarint import ScalarInt

from .inspection_data import yaml_text


PROJECT_FILE = "qnx.yaml"
LOCAL_FILE = Path(".qnx/config/local.yaml")
NonEmptyString = Annotated[str, Field(min_length=1)]


class ConfigError(ValueError):
    """A project configuration could not be found or used."""


class ConfigModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ProjectMetadata(ConfigModel):
    name: NonEmptyString


class ToolchainConfig(ConfigModel):
    architecture: NonEmptyString


LimaInstanceName = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]*$")]
PackageId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")]
PackageVersion = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")]


class LimaConfig(ConfigModel):
    instance: LimaInstanceName


class BackendConfig(ConfigModel):
    lima: LimaConfig | None = None


class BuildRequirements(ConfigModel):
    sdp: Literal["8.0"]
    packages: dict[PackageId, PackageVersion] = Field(default_factory=dict)
    backend: BackendConfig = Field(default_factory=BackendConfig)

    @property
    def lima_instance(self) -> str | None:
        return self.backend.lima.instance if self.backend.lima else None


def find_project_root(start: Path | None = None) -> Path:
    directory = (start if start is not None else Path.cwd()).resolve()
    for ancestor in (directory, *directory.parents):
        if (ancestor / PROJECT_FILE).is_file():
            return ancestor
    raise ConfigError(f"No {PROJECT_FILE} found in {directory} or its ancestors")


Name = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_][A-Za-z0-9_-]*$")]
ArgumentName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")]
ActionId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_][A-Za-z0-9_-]*(?::[A-Za-z0-9_][A-Za-z0-9_-]*)?$")]
Reference = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_][A-Za-z0-9_-]*\.[A-Za-z0-9_][A-Za-z0-9_-]*$")]
RecipeId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_][A-Za-z0-9_-]*(?:\.[A-Za-z0-9_][A-Za-z0-9_-]*)?$")]
StrategyId = Annotated[str, StringConstraints(pattern=r"^(?:[a-z][a-z0-9_-]*(?:\.[a-z][a-z0-9_-]*)?|project:[A-Za-z0-9][A-Za-z0-9_-]*)$")]
Port = Annotated[int, Field(ge=1, le=65535)]


class ArtifactOutput(ConfigModel):
    artifact: Reference


class ResultOutput(ConfigModel):
    result: NonEmptyString
    type: Literal["string", "integer", "number", "boolean", "array", "object"]


class Step(ConfigModel):
    action: ActionId
    id: Name | None = None
    args: dict[ArgumentName, Any] = Field(default_factory=dict)


class Declaration(ConfigModel):
    summary: NonEmptyString | None = None
    effects: list[NonEmptyString] = Field(default_factory=list)
    strategy: StrategyId | None = None
    use: RecipeId | None = None
    steps: Annotated[list[ActionId | Step], Field(min_length=1)] | None = None
    args: dict[ArgumentName, Any] = Field(default_factory=dict)
    requires_args: list[ArgumentName] = Field(default_factory=list)
    forward_args: ArgumentName | None = None
    outputs: dict[Name, ArtifactOutput | ResultOutput] = Field(default_factory=dict)
    resources: list[Name] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def check_form(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        forms = data.keys() & {"strategy", "use", "steps"}
        if len(forms) != 1 or data[next(iter(forms))] is None:
            raise ValueError("declare exactly one of strategy, use, or steps")
        form = next(iter(forms))
        allowed = {
            "strategy": {"args", "requires_args", "forward_args", "outputs", "resources"},
            "use": {"args"},
            "steps": set(),
        }
        incompatible = data.keys() & (set(cls.model_fields) - {"summary", "effects", form} - allowed[form])
        if incompatible:
            raise ValueError(f"{form} does not accept {', '.join(sorted(incompatible))}")
        return data


class Artifact(ConfigModel):
    path: NonEmptyString
    format: NonEmptyString | None = None


class Component(ConfigModel):
    root: NonEmptyString = "."
    artifacts: dict[Name, Artifact] = Field(default_factory=dict)
    recipes: dict[Name, Declaration] = Field(default_factory=dict)


class Connection(ConfigModel):
    kind: Name
    host: NonEmptyString | None = None
    port: Port | None = None
    user: NonEmptyString | None = None
    identity_file: NonEmptyString | None = None
    known_hosts_file: NonEmptyString | None = None
    resource: Name | None = None
    session: Name | None = None

    @model_validator(mode="after")
    def check_session(self) -> "Connection":
        if self.session is not None and (self.kind != "ssh" or self.host is not None or self.port is not None):
            raise ValueError("a QEMU session supplies the host and port for an SSH connection")
        return self


class Resource(ConfigModel):
    mount: NonEmptyString | None = None
    device: NonEmptyString | None = None


class Target(ConfigModel):
    arch: NonEmptyString | None = None
    board: NonEmptyString | None = None
    platform: NonEmptyString | None = None
    bsp: NonEmptyString | None = None
    connections: dict[Name, Connection] = Field(default_factory=dict)
    actions: dict[ActionId, Declaration] = Field(default_factory=dict)
    resources: list[Name] = Field(default_factory=list)


class ProjectConfig(ConfigModel):
    version: Literal[2]
    project: ProjectMetadata
    build_environment: BuildRequirements
    toolchain: ToolchainConfig
    trust_project: bool = True
    selected_target: Name | None = None
    targets: dict[Name, Target] = Field(default_factory=dict)
    components: dict[Name, Component] = Field(default_factory=dict)
    resources: dict[Name, Resource] = Field(default_factory=dict)
    recipes: dict[Name, Declaration] = Field(default_factory=dict)
    actions: dict[ActionId, Declaration] = Field(default_factory=dict)


Key = tuple[str | int, ...]


@dataclass(frozen=True)
class Origin:
    file: Path
    line: int

    def __str__(self) -> str:
        return f"{self.file}:{self.line}"


@dataclass(frozen=True)
class Replacement:
    key: Key
    before: Origin
    after: Origin
    inherited: Any
    replacement: Any

    def describe(self) -> str:
        if self.key[0] == "targets":
            label = f"{self.key[1]} action '{self.key[-1]}'"
        elif self.key[-2] == "recipes":
            label = f"recipe '{'.'.join(map(str, self.key[1::2]))}'"
        else:
            label = f"project action '{self.key[-1]}'"
        diff = unified_diff(
            yaml_text(self.inherited).splitlines(),
            yaml_text(self.replacement).splitlines(),
            fromfile=str(self.before),
            tofile=str(self.after),
            lineterm="",
        )
        changes = "\n".join(diff)
        if not changes:
            changes = f"  Inherited {self.before}\n  Replacement {self.after}"
        return f"Warning: {label} is replaced\n{changes}"


@dataclass
class ProjectSnapshot:
    root: Path
    config: ProjectConfig
    effective: dict[str, Any]
    origins: dict[Key, Origin]
    history: dict[Key, list[Origin]]
    replacements: list[Replacement]


def read_yaml(path: Path, yaml: YAML) -> Any:
    try:
        if not S_ISREG(path.stat().st_mode):
            raise ConfigError(f"{path}: expected a regular YAML file")
        with path.open(encoding="utf-8") as stream:
            return yaml.load(stream)
    except ConfigError:
        raise
    except YAMLError as exc:
        mark = getattr(exc, "problem_mark", None) or getattr(exc, "context_mark", None)
        location = f":{mark.line + 1}:{mark.column + 1}" if mark else ""
        problem = "duplicate key" if "duplicate key" in str(getattr(exc, "problem", "")) else "invalid YAML"
        raise ConfigError(f"{path}{location}: {problem}") from None
    except (OSError, UnicodeError, ValueError, RecursionError) as exc:
        reason = exc.strerror if isinstance(exc, OSError) else "expected valid UTF-8 YAML"
        raise ConfigError(f"Cannot read {path} ({reason})") from None


def _document(path: Path, *, optional: bool = False) -> tuple[dict[str, Any], dict[Key, Origin]]:
    if optional:
        try:
            path.lstat()
        except FileNotFoundError:
            return {}, {}
    document = read_yaml(path, YAML())
    if document is None and optional:
        return {}, {}
    if not isinstance(document, CommentedMap):
        raise ConfigError(f"{path}:1: expected a mapping with string keys")
    origins: dict[Key, Origin] = {}
    active: set[int] = set()

    def convert(value: Any, key: Key, line: int) -> Any:
        origin = origins[key] = Origin(path, line + 1)
        if isinstance(value, (CommentedMap, CommentedSeq)):
            if id(value) in active:
                raise ConfigError(f"{origin}: recursive YAML alias")
            active.add(id(value))
            if isinstance(value, CommentedMap):
                if value.merge or getattr(value.tag, "value", None) or any(not isinstance(k, str) for k in value):
                    raise ConfigError(f"{origin}: expected string keys and explicit YAML mappings")
                result = {str(k): convert(v, (*key, str(k)), value.lc.key(k)[0]) for k, v in value.items()}
            else:
                if getattr(value.tag, "value", None):
                    raise ConfigError(f"{origin}: expected a plain YAML sequence")
                result = [convert(item, (*key, i), value.lc.item(i)[0]) for i, item in enumerate(value)]
            active.remove(id(value))
            return result
        if isinstance(value, str):
            return str(value)
        if isinstance(value, (ScalarInt, ScalarFloat)):
            value = int(value) if isinstance(value, ScalarInt) else float(value)
        if value is None or type(value) in (int, bool) or (type(value) is float and isfinite(value)):
            return value
        raise ConfigError(f"{origin}: expected a YAML string, number, boolean, or null")

    return convert(document, (), document.lc.line or 0), origins


_STRUCTURES = {
    (): {"project", "build_environment", "toolchain", "targets", "components", "actions", "recipes", "resources"},
    ("build_environment",): {"backend"},
    ("build_environment", "backend"): {"lima"},
    ("targets",): "*",
    ("components",): "*",
    ("targets", "*"): {"actions", "connections"},
    ("components", "*"): {"artifacts", "recipes"},
}


def _merges_children(key: Key, name: str) -> bool:
    pattern = tuple("*" if i == 1 and key[0] in {"targets", "components"} else field for i, field in enumerate(key))
    children = _STRUCTURES.get(pattern, ())
    return children == "*" or name in children


def _is_declaration(key: Key) -> bool:
    return (len(key) == 2 and key[0] in {"actions", "recipes"}) or (
        len(key) == 4 and (key[0], key[2]) in {("targets", "actions"), ("components", "recipes")}
    )


def _same_value(left: Any, right: Any) -> bool:
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(_same_value(left[k], right[k]) for k in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(_same_value(a, b) for a, b in zip(left, right))
    return left == right


def load_project_config(project_root: Path) -> ProjectSnapshot:
    root = project_root.resolve()
    root_file = (root / PROJECT_FILE).resolve()
    effective: dict[str, Any] = {}
    origins: dict[Key, Origin] = {}
    history: dict[Key, list[Origin]] = {}
    replacements: list[Replacement] = []
    seen: set[Path] = set()
    chain: list[Path] = []

    def replace_origins(key: Key, incoming: dict[Key, Origin]) -> None:
        for old in [item for item in origins if item[:len(key)] == key]:
            history.setdefault(old, []).append(origins.pop(old))
        origins.update((item, source) for item, source in incoming.items() if item[:len(key)] == key)

    def merge(lower: dict, upper: dict, incoming: dict[Key, Origin], prefix: Key = ()) -> None:
        if prefix in origins:
            history.setdefault(prefix, []).append(origins[prefix])
        origins[prefix] = incoming[prefix]
        for name, value in upper.items():
            key = (*prefix, name)
            if _merges_children(prefix, name) and isinstance(value, dict):
                if not isinstance(lower.get(name), dict):
                    if key in origins:
                        replace_origins(key, {})
                    lower[name] = {}
                merge(lower[name], value, incoming, key)
                continue
            if _is_declaration(key) and name in lower and not _same_value(lower[name], value):
                replacements.append(Replacement(key, origins[key], incoming[key], lower[name], value))
            replace_origins(key, incoming)
            lower[name] = value

    def include(path: Path, source: Origin | None = None) -> None:
        if path in chain:
            raise ConfigError(f"{source}: extends cycle: " + " -> ".join(map(str, [*chain, path])))
        if path in seen:
            return
        try:
            data, marks = _document(path)
        except ConfigError as exc:
            if source is None:
                raise
            raise ConfigError(f"{source}: {exc}") from None
        if path == root_file:
            version = data.get("version")
            if type(version) is not int or version != 2:
                raise ConfigError(f"{marks.get(('version',), marks[()])}: qnx.yaml requires version: 2")
        elif "version" in data:
            raise ConfigError(f"{marks['version',]}: only the root config can declare version")
        if "selected_target" in data:
            raise ConfigError(f"{marks['selected_target',]}: selected_target belongs in {LOCAL_FILE}")
        parents = data.pop("extends", [])
        if not isinstance(parents, list):
            raise ConfigError(f"{marks['extends',]}: extends must be a list of paths")
        chain.append(path)
        for i, parent in enumerate(parents):
            parent_origin = marks["extends", i]
            if not isinstance(parent, str) or not parent or Path(parent).is_absolute() or "\0" in parent:
                raise ConfigError(f"{parent_origin}: extends expects a relative file path")
            try:
                resolved = (path.parent / parent).resolve()
            except (OSError, RuntimeError) as exc:
                raise ConfigError(f"{parent_origin}: cannot resolve {parent} ({exc})") from None
            include(resolved, parent_origin)
        chain.pop()
        seen.add(path)
        merge(effective, data, marks)

    include(root_file)
    overlay, sources = _document(root / LOCAL_FILE, optional=True)
    for field in ("extends", "version"):
        if field in overlay:
            raise ConfigError(f"{sources[field,]}: {field} is owned by the shared configuration")
    if overlay:
        merge(effective, overlay, sources)
    try:
        config = ProjectConfig.model_validate(effective)
    except ValidationError as exc:
        messages = []
        for error in exc.errors(include_url=False, include_context=False, include_input=False):
            key = error["loc"]
            source = next(origins[key[:i]] for i in range(len(key), -1, -1) if key[:i] in origins)
            label = ".".join(map(str, key)) or "configuration"
            messages.append(f"{source}: {label} ({error['msg']})")
        raise ConfigError("\n".join(messages)) from None
    return ProjectSnapshot(root, config, effective, origins, history, replacements)
