"""Resolve declared actions into an ordered workflow using local data."""

import os
import re
from dataclasses import dataclass, field
from math import isfinite
from pathlib import Path
from typing import Any

from .compiler import VARIANTS
from .config import ArtifactOutput, ConfigError, Declaration, Key, ProjectSnapshot, Step
from .contracts import StrategyError
from .project_build import project_output
from .selection import known_target
from .targets import remote_path


@dataclass(frozen=True)
class Builtin:
    family: str
    name: str
    effect: str
    defaults: dict[str, Any] = field(default_factory=dict)
    arguments: dict[str, type] = field(default_factory=dict)
    input_path: str | None = None
    output_path: str | None = None
    remote_file: str | None = None


BUILTINS = {
    "qcc": Builtin("build", "qcc", "Compile a QNX executable",
                   {"source": "main.c", "output": "build/hello"},
                   {"source": str, "output": str}, "source", "output"),
    "make": Builtin("build", "make", "Build a QNX executable with GNU Make",
                    {"makefile": "Makefile"},
                    {"makefile": str, "output": str, "make_rule": str, "architecture": str},
                    "makefile", "output"),
    "cmake": Builtin("build", "cmake", "Configure and build a QNX executable with CMake",
                     {"build_dir": "build/cmake", "artifact": "hello", "build_type": "Debug"},
                     {"build_dir": str, "artifact": str, "build_type": str, "target": str}),
    "scp.copy": Builtin("deploy", "scp", "Copy a QNX executable over SCP",
                        {"source": "build/hello"},
                        {"connection": str, "source": str, "destination": str}, "source",
                        remote_file="destination"),
    "ssh.exec": Builtin("run", "ssh", "Launch a remote executable over SSH",
                        {}, {"connection": str, "executable": str, "argv": list}, remote_file="executable"),
    "qemu.boot": Builtin("boot", "qemu", "Boot an x86-64 QNX disk under QEMU",
                         {"session": "default", "memory_mib": 512, "ssh_timeout": 60},
                         {"disk": str, "format": str, "machine": str, "port": int,
                          "session": str, "memory_mib": int, "ssh_timeout": int}, "disk"),
    "qemu.stop": Builtin("stop", "qemu", "Stop a managed QEMU session", {"session": "default"}, {"session": str}),
    "qemu.logs": Builtin("logs", "qemu", "Read QEMU serial output", {"session": "default"}, {"session": str}),
    "files.clean": Builtin("clean", "files", "Remove named build outputs", {}, {"paths": list}),
    "gdb.qconn": Builtin("debug", "gdb", "Collect QNX process backtraces through qconn",
                         {}, {"connection": str, "symbols": str, "pid": int}, "symbols"),
}
_REFERENCE = re.compile(r"\{(component\.root|target\.arch)\}")


def _recipe_key(reference: str) -> Key:
    if "." in reference:
        component, name = reference.split(".")
        return "components", component, "recipes", name
    return "recipes", reference


def _recipe(snapshot: ProjectSnapshot, key: Key) -> Declaration | None:
    if len(key) == 2:
        return snapshot.config.recipes.get(key[-1])
    component = snapshot.config.components.get(key[1])
    return component.recipes.get(key[-1]) if component else None


def describe_actions(snapshot: ProjectSnapshot, target: str | None) -> list[dict[str, Any]]:
    planner = Planner(snapshot, target)
    result = []
    for name, action in planner.actions.items():
        summary = action.summary
        effects = list(action.effects)
        resources = list(action.resources)
        seen: set[str] = set()
        while action.use is not None and action.use not in seen:
            seen.add(action.use)
            recipe = _recipe(snapshot, _recipe_key(action.use))
            if recipe is None:
                break
            action = recipe
            summary = summary or action.summary
            effects.extend(action.effects)
            resources.extend(action.resources)
        builtin = BUILTINS.get(action.strategy)
        if builtin:
            effects.append(builtin.effect)
        result.append({
            "action": name, "summary": summary, "effects": list(dict.fromkeys(effects)),
            "strategy": action.strategy,
            "steps": [step if isinstance(step, str) else step.action for step in action.steps or []],
            "resources": list(dict.fromkeys(resources)),
        })
    return result


def resource_status(snapshot: ProjectSnapshot, names: list[str]) -> dict[str, dict[str, Any]]:
    result = {}
    for name in dict.fromkeys(names):
        resource = snapshot.config.resources.get(name)
        if resource is None:
            result[name] = {"status": "needs configuration"}
            continue
        location = resource.model_dump(exclude_none=True)
        for field, value in location.items():
            origin = snapshot.origins["resources", name, field]
            location[field] = str((origin.file.parent / value).absolute()) if not Path(value).is_absolute() else value
        unavailable = [path for field, path in location.items()
                       if not (Path(path).is_dir() if field == "mount" else Path(path).exists())]
        status = "configured" if location and not unavailable else "needs configuration"
        result[name] = {"status": status, **location}
    return result


@dataclass(frozen=True)
class Pending:
    reason: str
    reference: str
    expected: dict[str, Any] | None = None


def _display(value: Any) -> Any:
    if isinstance(value, Pending):
        return {
            "status": "pending", "reference": value.reference, "reason": value.reason,
            **({"expected": _display(value.expected)} if value.expected is not None else {}),
        }
    if isinstance(value, dict):
        return {key: _display(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_display(item) for item in value]
    return value


def _validate_override(value: Any, active: set[int]) -> None:
    if type(value) in (str, int, bool, type(None)) or type(value) is float and isfinite(value):
        return
    if type(value) in (list, dict) and id(value) not in active:
        if not isinstance(value, dict) or all(isinstance(key, str) for key in value):
            active.add(id(value))
            for item in value.values() if isinstance(value, dict) else value:
                _validate_override(item, active)
            active.remove(id(value))
            return
    raise ConfigError("Argument values must use plain YAML data with string keys.")


class Planner:
    def __init__(self, snapshot: ProjectSnapshot, target: str | None):
        self.snapshot = snapshot
        self.config = snapshot.config
        self.target_name = target
        self.target = None
        self.prefix: Key = ("actions",)
        self.actions = self.config.actions
        if target is not None:
            known_target(snapshot, target)
            self.target = self.config.targets[target]
            self.prefix = ("targets", target, "actions")
            self.actions = self.target.actions
        self.produced: set[str] = set()
        self.used: set[Key] = set()

    def plan(
        self, name: str, overrides: dict[str, Any], forwarded: list[str] | None = None,
    ) -> dict[str, Any]:
        _validate_override(overrides, set())
        self.forwarded = forwarded
        action = self._action(name, (), overrides, {}, cli=True)
        self._validate_clean(action)
        return {
            "action": name,
            "scope": "target" if self.target else "project",
            "target": self.target_name,
            "plan": action,
            "replacements": [
                {"definition": list(item.key), "inherited": str(item.before), "replacement": str(item.after)}
                for item in self.snapshot.replacements if item.key in self.used
            ],
        }

    def _validate_clean(self, action: dict) -> None:
        if "steps" in action:
            for step in action["steps"]:
                self._validate_clean(step)
            return
        if action["strategy"] != "files.clean":
            return
        paths = action["inputs"].get("paths")
        if paths is None:
            return
        known: set[str] = set()
        sources: set[str] = set()
        for candidate in describe_actions(self.snapshot, self.target_name):
            builtin = BUILTINS.get(candidate["strategy"])
            if builtin is None or builtin.family != "build":
                continue
            try:
                planner = Planner(self.snapshot, self.target_name)
                planned = planner._action(candidate["action"], (), {}, {})
            except ConfigError:
                continue
            if "destination" in planned:
                known.add(planned["destination"])
            source = planned["inputs"].get(builtin.input_path)
            if isinstance(source, str):
                sources.add(source)
        protected = sources | {str(origin.file) for origin in self.snapshot.origins.values()}
        for path in paths:
            if path not in known or path in protected:
                raise ConfigError(f"Clean path {path} must be a declared build output in this scope.")

    def _action(self, name: str, chain: tuple[str, ...], overrides: dict, previous: dict, *, cli: bool = False) -> dict:
        if name not in self.actions:
            raise ConfigError(f"Action '{name}' is not declared. Use qnx action list to see the exact names.")
        if name in chain:
            raise ConfigError("Action cycle: " + " -> ".join((*chain, name)))
        key = (*self.prefix, name)
        self.used.add(key)
        definition = self.actions[name]
        summary = definition.summary
        effects = list(definition.effects)
        bindings = []
        recipes: list[str] = []
        recipe_source = None
        while definition.use is not None:
            reference = definition.use
            if reference in recipes:
                raise ConfigError(f"Action '{name}' has a recipe cycle: " + " -> ".join([*recipes, reference]))
            recipes.append(reference)
            bindings.append(definition.args)
            key = _recipe_key(reference)
            self.used.add(key)
            recipe = _recipe(self.snapshot, key)
            if recipe is None:
                raise ConfigError(f"Action '{name}' uses unknown recipe '{reference}'.")
            definition = recipe
            recipe_source = str(self.snapshot.origins[key])
            summary = summary or definition.summary
            effects.extend(definition.effects)
        description = {
            "action": name, "summary": summary, "effects": list(dict.fromkeys(effects)),
            "origin": str(self.snapshot.origins[(*self.prefix, name)]),
        }
        if recipes:
            description.update(recipes=recipes, recipe_origin=recipe_source)
        if definition.steps is not None:
            if overrides or any(bindings) or cli and self.forwarded is not None:
                raise ConfigError(f"Workflow '{name}' takes arguments through its step mappings.")
            steps = []
            earlier: dict[str, dict] = {}
            for entry in definition.steps:
                step = Step(action=entry) if isinstance(entry, str) else entry
                if step.id is not None and step.id in earlier:
                    raise ConfigError(f"Workflow '{name}' repeats step ID '{step.id}'.")
                child = self._action(step.action, (*chain, name), step.args, earlier)
                if step.id is not None:
                    child["id"] = step.id
                    earlier[step.id] = child.get("outputs", {})
                steps.append(child)
            return {**description, "steps": steps}
        return {
            **description,
            **self._leaf(name, key, definition, bindings, overrides, previous, description["effects"], cli=cli),
        }

    def _component_root(self, name: str) -> Path:
        component = self.config.components[name]
        origin = self.snapshot.origins.get(("components", name, "root"))
        if origin is None:
            component_key = ("components", name)
            sources = self.snapshot.history.get(component_key, [])
            origin = sources[0] if sources else self.snapshot.origins[component_key]
        return (origin.file.parent / component.root).resolve()

    def _substitute(self, value: str, component: str | None) -> str | Pending:
        def replacement(match: re.Match) -> str:
            if match[1] == "component.root":
                if component is None:
                    raise ConfigError("{component.root} requires a component recipe.")
                return str(self._component_root(component))
            return self.target.arch if self.target and self.target.arch else match[0]

        resolved = _REFERENCE.sub(replacement, value)
        if "{target.arch}" in resolved and (self.target is None or self.target.arch is None):
            return Pending("configure target architecture", resolved)
        return resolved

    def _artifact(self, reference: Any) -> dict[str, Any]:
        if isinstance(reference, str) and "." in reference:
            component, name = reference.split(".", 1)
            if component in self.config.components:
                artifact = self.config.components[component].artifacts.get(name)
                if artifact is not None:
                    path = self._substitute(artifact.path, component)
                    if isinstance(path, str):
                        path = str((self._component_root(component) / path).resolve())
                    return {"artifact": reference, "path": path, "format": artifact.format}
        raise ConfigError(f"Unknown artifact reference '{reference}'.")

    def _resolve(self, value: Any, component: str | None, previous: dict, artifacts: set[str]) -> Any:
        if isinstance(value, str):
            return self._substitute(value, component)
        if isinstance(value, list):
            return [self._resolve(item, component, previous, artifacts) for item in value]
        if isinstance(value, dict):
            if value.keys() in ({"artifact"}, {"artifact", "as"}):
                if "as" in value and type(value["as"]) is not str:
                    raise ConfigError("An artifact reference takes an artifact ID and an optional 'as' path.")
                artifact = self._artifact(value["artifact"])
                if isinstance(artifact["path"], str):
                    artifacts.add(artifact["path"])
                return {**artifact, "as": value["as"]} if "as" in value else artifact["path"]
            if value.keys() == {"from"}:
                reference = value["from"]
                if not isinstance(reference, str) or reference.count(".") != 1:
                    raise ConfigError("An output reference must be {from: step.output}.")
                step, output = reference.split(".")
                if output not in previous.get(step, {}):
                    raise ConfigError(f"Unknown or later workflow output '{reference}'.")
                return Pending("available after the earlier step succeeds", reference, previous[step][output])
            return {key: self._resolve(item, component, previous, artifacts) for key, item in value.items()}
        return value

    def _leaf(
        self, name: str, key: Key, definition: Declaration, bindings: list, overrides: dict,
        previous: dict, effects: list[str], *, cli: bool,
    ) -> dict[str, Any]:
        strategy = definition.strategy
        builtin = BUILTINS.get(strategy)
        if builtin is None and not strategy.startswith("project:"):
            raise ConfigError(f"Action '{name}' uses unknown strategy '{strategy}'.")
        component = key[1] if key[0] == "components" else None
        origin = self.snapshot.origins[key]
        base = self._component_root(component) if component else self.snapshot.root
        arguments = dict(builtin.defaults) if builtin else {}
        if strategy == "make":
            arguments["architecture"] = self.config.toolchain.architecture
        arguments.update(definition.args)
        for values in reversed(bindings):
            arguments.update(values)
        arguments.update(overrides)
        if cli and self.forwarded is not None:
            receiving = definition.forward_args
            if receiving is None:
                raise ConfigError(f"Action '{name}' does not accept arguments after --.")
            if receiving in overrides:
                raise ConfigError(f"Supply '{receiving}' with either --arg or --.")
            arguments[receiving] = self.forwarded

        try:
            artifact_inputs: set[str] = set()
            arguments = {
                arg: value if cli and (arg in overrides or self.forwarded is not None
                                      and arg == definition.forward_args)
                else self._resolve(value, component, previous, artifact_inputs)
                for arg, value in arguments.items()
            }
            outputs = {
                label: self._artifact(output.artifact) if isinstance(output, ArtifactOutput) else {
                    **output.model_dump(), "status": "pending"
                }
                for label, output in definition.outputs.items()
            }
            details = self._builtin(builtin, arguments, base, effects) if builtin else {
                "prerequisites": ["project trust and strategy validation at execution"],
                "module": str(self.snapshot.root / ".qnx" / "strategies" / f"{strategy.split(':', 1)[1]}.py"),
            }
            if "connection" in arguments:
                connection = self._connection(arguments["connection"])
                if connection and builtin and builtin.remote_file and connection["kind"] != "ssh":
                    raise ConfigError(f"Connection '{connection['name']}' must be SSH.")
                if connection:
                    details["connection"] = connection
            expected_paths = {output["path"] for output in outputs.values() if isinstance(output.get("path"), str)}
            if builtin is None:
                missing = []
                for path in sorted(artifact_inputs - expected_paths):
                    if path in self.produced:
                        details["prerequisites"].append(f"earlier step must produce {path}")
                    elif not Path(path).is_file():
                        missing.append(f"missing local artifact {path}")
                details["unresolved"] = missing
            self.produced.update(expected_paths)
        except (ConfigError, OSError, RuntimeError, ValueError) as exc:
            raise ConfigError(f"Action '{name}' ({origin}): {exc}") from None

        issues = list(details.pop("unresolved", []))
        unresolved = []
        if "module" in details and not Path(details["module"]).is_file():
            issues.append(f"missing strategy module {details['module']}")
        for arg in definition.requires_args:
            if arg not in arguments:
                issues.append(f"required argument '{arg}'")
        for arg, value in arguments.items():
            def collect(item: Any) -> None:
                if isinstance(item, Pending):
                    unresolved.append(f"{arg}: {item.reference} ({item.reason})")
                elif isinstance(item, dict):
                    for member in item.values():
                        collect(member)
                elif isinstance(item, list):
                    for member in item:
                        collect(member)

            collect(value)
        connection = details.get("connection", {})
        if builtin and (builtin.remote_file or builtin.family == "debug"):
            issues.extend(self._connection_pending(connection))
        if builtin and builtin.family == "debug" and connection:
            if connection["kind"] != "qconn":
                raise ConfigError(f"Connection '{connection['name']}' must be qconn.")
            if "host" in connection:
                details["destination"] = f"{connection['host']}:{connection['port']}"
        resources = [*(self.target.resources if self.target else []), *definition.resources]
        if "resource" in connection:
            resources.append(connection["resource"])
        local = resource_status(self.snapshot, resources)
        issues.extend(f"local resource '{resource}'" for resource, state in local.items()
                      if state["status"] != "configured")
        for label, output in outputs.items():
            if isinstance(output.get("path"), Pending):
                issues.append(f"output '{label}' requires a target architecture")
        return {
            "strategy": strategy, "implementation_origin": str(origin), "inputs": arguments,
            "outputs": outputs, "resources": local, "unresolved": list(dict.fromkeys([*issues, *unresolved])),
            "_issues": issues, "_base": base,
            "forward_args": definition.forward_args, **details,
        }

    def _connection(self, name: Any) -> dict[str, Any]:
        if isinstance(name, Pending):
            return {}
        if not isinstance(name, str) or self.target is None or name not in self.target.connections:
            raise ConfigError(f"Unknown connection '{name}' for {self.target_name or 'project scope'}.")
        connection = self.target.connections[name]
        data = connection.model_dump(exclude_none=True)
        if connection.kind == "ssh" and connection.session is None:
            data.setdefault("port", 22)
        if connection.session is not None:
            data["endpoint"] = {
                "status": "pending", "host": "127.0.0.1",
                "reason": "the saved QEMU session supplies its port and is checked at execution",
            }
        if connection.kind == "qconn":
            data.setdefault("port", 8000)
        return {"name": name, **data}

    @staticmethod
    def _connection_pending(connection: dict) -> list[str]:
        if connection.get("kind") == "ssh":
            fields = ("user",) if "session" in connection else ("host", "user")
            return [f"connection '{connection['name']}' needs {field}" for field in fields
                    if field not in connection]
        if connection.get("kind") == "qconn" and "host" not in connection:
            return [f"connection '{connection['name']}' needs host"]
        return []

    def _builtin(self, builtin: Builtin, args: dict, base: Path, effects: list) -> dict:
        effects.append(builtin.effect)
        if args.keys() - builtin.arguments.keys():
            raise ConfigError("Unknown strategy arguments: " + ", ".join(sorted(args.keys() - builtin.arguments.keys())))
        for arg, value in args.items():
            expected = builtin.arguments[arg]
            if isinstance(value, Pending):
                datatype = value.expected.get("type", "string") if value.expected else None
                if datatype and datatype != {str: "string", list: "array", int: "integer"}[expected]:
                    raise ConfigError(f"Output '{value.reference}' cannot supply '{arg}' ({expected.__name__}).")
            elif type(value) is not expected:
                raise ConfigError(f"Argument '{arg}' must be {expected.__name__}.")
        if "argv" in args and isinstance(args["argv"], list) and any(not isinstance(arg, str) for arg in args["argv"]):
            raise ConfigError("Argument 'argv' must contain strings.")
        unresolved = []
        prerequisites = []
        details: dict[str, Any] = {"prerequisites": prerequisites, "unresolved": unresolved}
        if builtin.family == "clean":
            if "paths" not in args:
                unresolved.append("required argument 'paths'")
            elif not isinstance(args["paths"], list) or not all(type(path) is str for path in args["paths"]):
                raise ConfigError("Clean paths must be a static list of build output paths.")
            else:
                paths = [Path(os.path.abspath(base / path)) for path in args["paths"]]
                for path in paths:
                    if path != project_output(self.snapshot.root, path):
                        raise ConfigError(f"Use a clean path inside the project without symlinks: {path}.")
                args["paths"] = [str(path) for path in paths]
        if builtin.name == "qemu":
            if self.target_name is None:
                raise ConfigError("QEMU actions require a selected target.")
            if builtin.family == "boot":
                if self.target.arch != "x86_64":
                    unresolved.append("configure the QEMU target arch as x86_64")
                for arg in ("disk", "format", "machine", "port"):
                    if arg not in args:
                        unresolved.append(f"required argument '{arg}'")
                if isinstance(args.get("port"), int):
                    if not 1024 <= args["port"] <= 65535:
                        raise ConfigError("QEMU port must be in 1024–65535.")
                    details["destination"] = f"127.0.0.1:{args['port']}"
                if isinstance(args.get("format"), str) and args["format"] not in {"raw", "qcow2", "vmdk"}:
                    raise ConfigError("Use a raw, qcow2, or vmdk QEMU disk.")
                if isinstance(args.get("machine"), str) and args["machine"] not in {"pc", "q35"}:
                    raise ConfigError("Use the QEMU pc or q35 machine profile.")
                prerequisites.append("Host QEMU, disk format and SSH readiness checked at execution")
            if builtin.family == "stop":
                prerequisites.append("running QEMU process identity checked at execution")
        if builtin.family == "build":
            prerequisites.append(f"QNX SDP {self.config.build_environment.sdp} and a usable build environment (checked at execution)")
            architecture = args.get("architecture", self.config.toolchain.architecture)
            if isinstance(architecture, str) and architecture not in VARIANTS:
                raise ConfigError(f"Unsupported build architecture '{architecture}'.")
            details["architecture"] = _display(architecture)
        if builtin.family == "debug":
            prerequisites.append("QNX SDK GDB and a reachable qconn service checked at execution")
            if self.target is None or self.target.arch not in VARIANTS:
                unresolved.append("configure target architecture for GDB")
            unresolved.extend(f"required argument '{arg}'" for arg in ("connection", "symbols", "pid") if arg not in args)
            if type(args.get("pid")) is int and args["pid"] <= 1:
                raise ConfigError("GDB requires a process ID greater than 1.")
        if builtin.remote_file:
            prerequisites.append("remote endpoint, authentication and host key checks at execution")
            for arg in ("connection", builtin.remote_file):
                if arg not in args:
                    unresolved.append(f"required argument '{arg}'")
            remote = args.get(builtin.remote_file)
            if isinstance(remote, str):
                try:
                    details["destination"] = remote_path(remote)
                except StrategyError as exc:
                    raise ConfigError(f"Argument '{builtin.remote_file}': {exc}") from None

        if builtin.name == "make" and "output" not in args and isinstance(details["architecture"], str):
            args["output"] = str(self.snapshot.root / "build" / "make" / details["architecture"] / "hello")
        for arg in (builtin.input_path, builtin.output_path, "build_dir" if builtin.name == "cmake" else None):
            if arg and isinstance(args.get(arg), str):
                args[arg] = str((base / args[arg]).resolve())

        input_path = args.get(builtin.input_path)
        if builtin.name == "cmake":
            input_path = str(self.snapshot.root / "CMakeLists.txt")
        if isinstance(input_path, str):
            if input_path in self.produced:
                prerequisites.append(f"earlier step must produce {input_path}")
            elif not Path(input_path).is_file():
                unresolved.append(f"missing local input {input_path}")
        if builtin.name == "scp":
            prerequisites.append("verify executable mode, QNX ELF format and target architecture at execution")
            if self.target is not None and self.target.arch is None:
                unresolved.append("configure target architecture for SCP executable validation")
            if self.target is not None and self.target.arch is not None and self.target.arch not in VARIANTS:
                raise ConfigError(f"Unsupported SCP target architecture '{self.target.arch}'.")
        output = args.get(builtin.output_path)
        if builtin.name == "cmake" and isinstance(args.get("build_dir"), str) and isinstance(args.get("artifact"), str):
            output = str((Path(args["build_dir"]) / details["architecture"] / args["artifact"]).resolve())
        if isinstance(output, str):
            self.produced.add(output)
            details["destination"] = output
        return details
