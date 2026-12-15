"""Resolve v2 target choices and persist only the local selection."""

import fcntl
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap

from .config import LOCAL_FILE, ConfigError, ProjectSnapshot, load_project_config, read_yaml


def known_target(snapshot: ProjectSnapshot, name: str) -> None:
    if name not in snapshot.config.targets:
        choices = ", ".join(snapshot.config.targets) or "(none)"
        raise ConfigError(f"Unknown target '{name}'. Configured targets: {choices}.")


def stale_selection(snapshot: ProjectSnapshot) -> str | None:
    saved = snapshot.config.selected_target
    if saved is not None and saved not in snapshot.config.targets:
        return f"Saved target '{saved}' is no longer configured. Use --target NAME or ark target select NAME."
    return None


def resolve_scope(snapshot: ProjectSnapshot, name: str | None, scope: str | None) -> str | None:
    if scope is not None:
        if scope != "project":
            raise ConfigError("Use --scope project.")
        if name is not None:
            raise ConfigError("--target and --scope project are mutually exclusive.")
        return None
    saved = snapshot.config.selected_target
    if name is None and stale_selection(snapshot) is None:
        name = saved
        if name is None and len(snapshot.config.targets) == 1:
            name = next(iter(snapshot.config.targets))
    if name is None:
        choices = ", ".join(snapshot.config.targets) or "(none)"
        raise ConfigError(f"Choose a target with --target NAME or ark target select NAME. Configured targets: {choices}.")
    known_target(snapshot, name)
    return name


def save_selection(root: Path, name: str) -> None:
    root = root.resolve()
    local = root / LOCAL_FILE
    if local.parent.resolve() != local.parent:
        raise ConfigError(f"{local.parent} must be a directory inside the project.")
    local.parent.mkdir(parents=True, exist_ok=True)
    # Lock a stable directory inode so replacing the local file cannot split the lock.
    lock = os.open(local.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if local.is_symlink():
            raise ConfigError(f"{local} must be a regular local file.")
        known_target(load_project_config(root), name)
        yaml = YAML()
        yaml.preserve_quotes = True
        document = read_yaml(local, yaml) if local.exists() else None
        comments = []
        if document is None:
            document = CommentedMap()
            # Round-trip loading a comment-only file returns None.
            if local.exists():
                comments = [line for line in local.read_text(encoding="utf-8").splitlines(keepends=True)
                            if line.lstrip().startswith("#") or not line.strip()]
        if document.get("selected_target") == name:
            return
        document["selected_target"] = name
        temporary = None
        try:
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=local.parent, delete=False) as stream:
                temporary = Path(stream.name)
                for line in comments:
                    stream.write(line if line.endswith("\n") else line + "\n")
                yaml.dump(document, stream)
                stream.flush()
                os.fsync(stream.fileno())
            temporary.replace(local)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    finally:
        os.close(lock)
