from __future__ import annotations

import inspect
import re
import sys
from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from importlib.resources import files
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import Any, get_type_hints
from uuid import uuid4

from pydantic import TypeAdapter
from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from .contracts import StrategyContext, StrategyError, StrategyResult

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
_ARGUMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _validate_name(value: str, kind: str) -> None:
    if not _NAME.fullmatch(value):
        raise StrategyError(f"Invalid {kind} name. Use letters, digits, underscores and hyphens.")


@dataclass(frozen=True)
class StrategyRef:
    action: str
    name: str
    path: Path
    is_project: bool
    _root: Path = field(repr=False)

    @property
    def label(self) -> str:
        return f"{self.action}/{self.name}"


@dataclass(frozen=True)
class StrategyParameter:
    name: str
    annotation: Any
    required: bool
    default: Any
    _adapter: TypeAdapter[Any] = field(repr=False)


@dataclass(frozen=True)
class LoadedStrategy:
    ref: StrategyRef
    description: str
    parameters: list[StrategyParameter]
    _run: Callable[..., StrategyResult] = field(repr=False)

    def invoke(self, context: StrategyContext, args: Mapping[str, Any]) -> StrategyResult:
        known = {parameter.name for parameter in self.parameters}
        for key in args:
            if key not in known:
                name = key if isinstance(key, str) and _ARGUMENT.fullmatch(key) else "<invalid name>"
                raise StrategyError(f"{self.ref.label} has no argument named '{name}'.")

        validated: dict[str, Any] = {}
        for parameter in self.parameters:
            name = parameter.name
            if parameter.required and name not in args:
                raise StrategyError(f"{self.ref.label} requires argument '{name}'.")
            try:
                value = args[name] if name in args else deepcopy(parameter.default)
                validated[name] = parameter._adapter.validate_python(value)
            except Exception:
                raise StrategyError(f"{self.ref.label} has an invalid value for argument '{name}'.") from None

        try:
            result = self._run(context, **validated)
        except StrategyError:
            # Strategies can use StrategyError to explicitly surface a safe setup diagnostic.
            raise
        except (Exception, SystemExit):
            raise StrategyError(f"{self.ref.label} raised an error during execution.") from None

        if (
            not isinstance(result, StrategyResult)
            or type(result.success) is not bool
            or not isinstance(result.message, str)
            or not isinstance(result.artifacts, list)
            or not all(isinstance(path, Path) for path in result.artifacts)
            or not isinstance(result.data, dict)
            or not all(isinstance(key, str) for key in result.data)
        ):
            raise StrategyError(f"{self.ref.label} returned an invalid StrategyResult.")

        if result.success and self.ref.action == "build":
            if not result.artifacts:
                raise StrategyError(f"{self.ref.label} reported success without a build artifact.")
            for path in result.artifacts:
                try:
                    exists = (context.project_root / path).exists()
                except (OSError, ValueError):
                    exists = False
                if not exists:
                    raise StrategyError(f"{self.ref.label} reported a missing build artifact.")
        return result


def _contained(path: Path, root: Path) -> Path:
    try:
        resolved = path.resolve()
    except (OSError, RuntimeError, ValueError):
        raise StrategyError("Could not resolve a strategy path.") from None
    if not resolved.is_relative_to(root):
        raise StrategyError("A strategy path escapes its trusted root.")
    return resolved


def _roots(project_root: Path | None) -> list[tuple[Path, bool]]:
    builtin_root = Path(str(files("qnx_cli").joinpath("strategies", "builtins"))).resolve()
    roots = [(builtin_root, False)]
    if project_root is not None:
        project = project_root.resolve()
        roots.append((_contained(project / ".qnx" / "strategies", project), True))
    return roots


def _directories(root: Path) -> list[Path]:
    # Listing examines names and file metadata only. No candidate modules are loaded.
    return sorted(path for path in root.iterdir() if _NAME.fullmatch(path.name)) if root.is_dir() else []


def list_strategies(project_root: Path | None, action: str | None = None) -> list[StrategyRef]:
    if action is not None:
        _validate_name(action, "action")
    entries: dict[tuple[str, str], StrategyRef] = {}
    for root, is_project in _roots(project_root):
        directories = [root / action] if action is not None else _directories(root)
        for directory in directories:
            if not _contained(directory, root).is_dir():
                continue
            for path in sorted(directory.iterdir()):
                if path.suffix != ".py" or not _NAME.fullmatch(path.stem):
                    continue
                if _contained(path, root).is_file():
                    entries[directory.name, path.stem] = StrategyRef(
                        directory.name, path.stem, path, is_project, root
                    )
    return [entries[key] for key in sorted(entries)]


def resolve_strategy(project_root: Path | None, action: str, name: str) -> StrategyRef:
    _validate_name(action, "action")
    _validate_name(name, "strategy")
    for root, is_project in reversed(_roots(project_root)):
        path = root / action / f"{name}.py"
        _contained(path.parent, root)
        if _contained(path, root).is_file():
            return StrategyRef(action, name, path, is_project, root)
    raise StrategyError(f"Unknown strategy {action}/{name}.")


def load_strategy(ref: StrategyRef, *, trust_project: bool = False) -> LoadedStrategy:
    if ref.is_project and not trust_project:
        raise StrategyError(
            f"{ref.label} is project code and executes with your user permissions. "
            "Approve it for this invocation or use --trust-project."
        )
    path = _contained(ref.path, ref._root)
    module_name = f"_qnx_strategy_{uuid4().hex}"
    spec = spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise StrategyError(f"Could not load {ref.label}.")

    module = module_from_spec(spec)
    sys.modules[module_name] = module
    loaded = False
    try:
        try:
            # Read the selected source directly so edits cannot be masked by stale bytecode.
            exec(compile(path.read_bytes(), str(path), "exec"), module.__dict__)
        except (Exception, SystemExit):
            raise StrategyError(f"Could not import {ref.label}.") from None
        run, parameters = _signature(ref, module.__dict__.get("run"))
        strategy = LoadedStrategy(ref, inspect.getdoc(run) or "", parameters, run)
        loaded = True
        return strategy
    finally:
        if not loaded:
            sys.modules.pop(module_name, None)


def _signature(ref: StrategyRef, run: Any) -> tuple[Callable[..., StrategyResult], list[StrategyParameter]]:
    if (
        not inspect.isfunction(run)
        or inspect.iscoroutinefunction(run)
        or inspect.isasyncgenfunction(run)
        or inspect.isgeneratorfunction(run)
    ):
        raise StrategyError(f"{ref.label} must define a synchronous run function.")
    try:
        signature = inspect.signature(run, follow_wrapped=False)
        hints = get_type_hints(run, include_extras=True)
    except (Exception, SystemExit):
        raise StrategyError(f"Could not read the run signature for {ref.label}.") from None

    parameters = list(signature.parameters.values())
    first = parameters[0] if parameters else None
    if (
        first is None
        or first.name != "context"
        or first.kind not in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.POSITIONAL_ONLY)
        or first.default is not inspect.Parameter.empty
        or hints.get("context") is not StrategyContext
    ):
        raise StrategyError(f"{ref.label} must take context: StrategyContext as its first argument.")
    if hints.get("return") is not StrategyResult:
        raise StrategyError(f"{ref.label} must declare StrategyResult as its return type.")

    validated_parameters = []
    for parameter in parameters[1:]:
        name = parameter.name
        if parameter.kind != inspect.Parameter.KEYWORD_ONLY or name not in hints:
            raise StrategyError(f"{ref.label} argument '{name}' must be typed and keyword-only.")
        annotation = hints[name]
        required = parameter.default is inspect.Parameter.empty
        try:
            adapter = TypeAdapter(annotation)
        except Exception:
            raise StrategyError(f"{ref.label} argument '{name}' has an unsupported type.") from None
        validated_parameters.append(StrategyParameter(name, annotation, required, parameter.default, adapter))
    return run, validated_parameters


def parse_cli_args(values: list[str]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for entry in values:
        name, separator, value = entry.partition("=")
        if not separator or not _ARGUMENT.fullmatch(name):
            raise StrategyError("Expected --arg name=value with a valid argument name.")
        if name in result:
            raise StrategyError(f"Duplicate --arg for '{name}'.")
        try:
            result[name] = YAML(typ="safe", pure=True).load(value)
        except (YAMLError, ValueError, TypeError, OverflowError, RecursionError):
            raise StrategyError(f"Invalid YAML for --arg '{name}'.") from None
    return result
