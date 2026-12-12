"""Execute a resolved v2 plan with a fixed target and per-workflow outputs."""

from collections.abc import Callable, Iterator
from copy import deepcopy
from math import isfinite
from pathlib import Path
from typing import Any

from .action_plan import BUILTINS, Pending
from .compiler import VARIANTS, verify_executable
from .config import ProjectSnapshot
from .contracts import StrategyContext, StrategyError, StrategyResult
from .environment import EnvironmentError, read_environment, selected_instance
from .qemu import session_port
from .strategy import (
    StrategyRef,
    load_strategy,
    require_project_trust,
    resolve_builtin_strategy,
    resolve_project_strategy,
)


def _leaves(node: dict) -> Iterator[dict]:
    if "steps" in node:
        for child in node["steps"]:
            yield from _leaves(child)
    else:
        yield node


def _exit_status(code: Any) -> int:
    if type(code) is int and -127 <= code < 0:
        return 128 - code
    return code if type(code) is int and 1 <= code <= 255 else 1


def _bind(value: Any, previous: dict) -> Any:
    if isinstance(value, Pending):
        if value.expected is not None:
            step, output = value.reference.split(".")
            if output in previous.get(step, {}):
                return deepcopy(previous[step][output])
        raise StrategyError(f"Unresolved input {value.reference} ({value.reason}).")
    if isinstance(value, list):
        return [_bind(item, previous) for item in value]
    if isinstance(value, dict):
        return {key: _bind(item, previous) for key, item in value.items()}
    return value


_RESULT_TYPES = {
    "string": (str,), "integer": (int,), "number": (int, float),
    "boolean": (bool,), "array": (list,), "object": (dict,),
}


def _deferred(value: Any) -> bool:
    if isinstance(value, Pending):
        return True
    if isinstance(value, dict):
        return any(_deferred(item) for item in value.values())
    if isinstance(value, list):
        return any(_deferred(item) for item in value)
    return False


def _result_data(value: Any, active: set[int]) -> bool:
    if value is None or type(value) in (str, bool, int):
        return True
    if type(value) is float:
        return isfinite(value)
    if type(value) not in (dict, list) or id(value) in active:
        return False
    if type(value) is dict and any(type(key) is not str for key in value):
        return False
    active.add(id(value))
    valid = all(_result_data(item, active) for item in (value.values() if type(value) is dict else value))
    active.remove(id(value))
    return valid


def _outputs(step: dict, result: StrategyResult, context: StrategyContext) -> dict:
    published = {}
    for label, output in step["outputs"].items():
        if "artifact" in output:
            path = Path(output["path"])
            artifacts = {(context.project_root / artifact).resolve() for artifact in result.artifacts}
            if path not in artifacts or path != path.resolve() or not path.is_file():
                raise StrategyError(f"Expected output '{label}' as a reported regular artifact at {path}.")
            if output["format"] == "qnx-elf":
                if context.architecture not in VARIANTS:
                    raise StrategyError(f"Cannot verify QNX ELF architecture for output '{label}'.")
                verify_executable(path, context.architecture)
            published[label] = str(path)
        else:
            key = output["result"]
            expected = output["type"]
            if key not in result.data:
                raise StrategyError(f"Missing result '{key}' for output '{label}'.")
            value = result.data[key]
            if type(value) not in _RESULT_TYPES[expected] or not _result_data(value, set()):
                raise StrategyError(f"Result '{key}' for output '{label}' must be {expected}.")
            published[label] = value
    return published


def execute_plan(
    snapshot: ProjectSnapshot,
    plan: dict[str, Any],
    *,
    trust_project: bool = False,
    report: Callable[[str], None],
) -> None:
    """Run the exact prepared plan. The caller displays planning diagnostics first."""
    target_name = plan["target"]
    target = snapshot.config.targets.get(target_name)
    refs: dict[str, StrategyRef] = {}
    for leaf in _leaves(plan["plan"]):
        strategy = leaf["strategy"]
        if leaf["_issues"]:
            raise StrategyError(f"Action '{leaf['action']}': " + "; ".join(leaf["_issues"]))
        if strategy not in refs:
            builtin = BUILTINS.get(strategy)
            refs[strategy] = (
                resolve_builtin_strategy(builtin.family, builtin.name) if builtin
                else resolve_project_strategy(snapshot.root, strategy.split(":", 1)[1])
            )

    trusted = trust_project or snapshot.config.trust_project
    # Check every action's policy before loading any project module.
    for strategy, ref in refs.items():
        require_project_trust(ref, trusted, runs_build_scripts=strategy in {"make", "cmake"})
    loaded = {strategy: load_strategy(ref, trust_project=trusted) for strategy, ref in refs.items()}
    for leaf in _leaves(plan["plan"]):
        strategy = leaf["strategy"]
        args = dict(leaf["inputs"])
        builtin = BUILTINS.get(strategy)
        if builtin is not None and (builtin.remote_file or builtin.family == "debug"):
            args.pop("connection", None)
        if strategy == "make":
            args.pop("architecture", None)
        try:
            loaded[strategy].validate_arguments(args, deferred=_deferred)
        except StrategyError as exc:
            raise StrategyError(f"Action '{leaf['action']}': {exc}") from None

    needs_environment = any(ref.is_project or ref.action in {"build", "debug"} for ref in refs.values())
    requirements = snapshot.config.build_environment
    environment = read_environment(selected_instance(requirements.lima_instance)) if needs_environment else None
    if environment is not None:
        environment = environment.for_checkout(snapshot.root)
    completed: list[str] = []

    def run(node: dict, previous: dict, prefix: str = "") -> dict:
        name = node["action"]
        label = f"{prefix}{name}" + (f" ({node['id']})" if "id" in node else "")
        if "steps" in node:
            outputs: dict[str, dict] = {}
            for child in node["steps"]:
                published = run(child, outputs, f"{label} / ")
                if "id" in child:
                    outputs[child["id"]] = published
            return {}

        try:
            strategy = node["strategy"]
            builtin = BUILTINS.get(strategy)
            args = _bind(node["inputs"], previous)
            connection = None
            if "connection" in args:
                connection_name = args["connection"]
                if not isinstance(connection_name, str) or target is None or connection_name not in target.connections:
                    raise StrategyError(f"Unknown connection '{connection_name}' for {target_name or 'project scope'}.")
                connection = target.connections[connection_name]
                if connection.session is not None:
                    port = session_port(snapshot.root, target_name, connection.session)
                    connection = connection.model_copy(update={"host": "127.0.0.1", "port": port, "session": None})
            architecture = snapshot.config.toolchain.architecture
            if builtin:
                for key in (builtin.input_path, builtin.output_path, "build_dir" if builtin.name == "cmake" else None):
                    if key and key in args:
                        args[key] = str((node["_base"] / args[key]).resolve())
                if builtin.input_path and not Path(args[builtin.input_path]).is_file():
                    raise StrategyError(f"Missing local input {args[builtin.input_path]}.")
                if strategy == "make":
                    architecture = args.pop("architecture")
                    if architecture not in VARIANTS:
                        raise StrategyError(f"Unsupported build architecture '{architecture}'.")
                if builtin.family == "debug":
                    architecture = target.arch
                    del args["connection"]
                if builtin.remote_file:
                    del args["connection"]
                    if connection is None or connection.kind != "ssh" or not connection.user:
                        raise StrategyError("Configure a complete SSH connection with a host and user.")
                    if target and target.arch:
                        architecture = target.arch
                    if connection.host is None:
                        raise StrategyError("Configure the SSH host.")
            elif target and target.arch:
                architecture = target.arch
            context = StrategyContext(
                snapshot.root, snapshot.config, environment, name, strategy,
                target=target, target_name=target_name, connection=connection, resolved_architecture=architecture,
            )
            result = loaded[strategy].invoke(context, args)
            if not result.success:
                raise StrategyError(result.message or "Strategy failed.", exit_code=_exit_status(result.data.get("exit_code")))
            published = _outputs(node, result, context)
        except (StrategyError, EnvironmentError, OSError, ValueError) as exc:
            raise StrategyError(f"Action '{label}': {exc}", exit_code=_exit_status(getattr(exc, "exit_code", 1))) from None
        completed.append(label)
        report(f"Completed {label}." + (f" {result.message}" if result.message else ""))
        for path in result.artifacts:
            report(str(snapshot.root / path))
        return published

    try:
        run(plan["plan"], {})
    except (StrategyError, KeyboardInterrupt):
        if completed:
            report("Completed before stopping: " + ", ".join(completed))
        raise
