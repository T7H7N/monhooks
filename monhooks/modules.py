"""Discover manifests and decide when their modules are due."""

import datetime as dt
import re
import stat
from dataclasses import dataclass
from pathlib import Path

from .settings import module_name, number, object_value, string, words
from .storage import read_json


# These field sets drive validation and the manifest reference in the README.
MANIFEST_FIELDS = {
    "manifest": {"name", "cadence", "execution", "timeout_seconds", "priority",
                 "enabled", "notify_failure", "health_max_age"},
    "cadence.cycle": {"type"},
    "cadence.interval": {"type", "seconds"},
    "cadence.daily": {"type", "at"},
    "execution.function": {"type", "file", "callable"},
    "execution.script": {"type", "argv", "success"},
    "execution.executable": {"type", "argv", "success"},
    "execution.file_mirror": {"type", "path"},
    "success.exit_code": {"type"},
    "success.marker": {"type", "path"},
    "success.output": {"type", "contains"},
}


def _fields(data, shape):
    extra = set(data) - MANIFEST_FIELDS[shape]
    if extra:
        raise ValueError(f"unknown {shape} field: {', '.join(sorted(extra))}")


@dataclass
class Module:
    name: str
    folder: Path
    cadence: dict
    mode: str
    entry: object
    callable_name: str
    argv: list
    timeout: float
    priority: int
    enabled: bool
    notify_failure: bool
    health_max_age: object
    mirror: object
    success: dict


def _read(folder):
    data = object_value(read_json(folder / "manifest.json"), "manifest")
    _fields(data, "manifest")
    name = module_name(data.get("name"))
    execution = object_value(data.get("execution"), "execution")
    mode = execution.get("type")
    if not isinstance(mode, str) or f"execution.{mode}" not in MANIFEST_FIELDS:
        raise ValueError("unknown execution type")
    _fields(execution, f"execution.{mode}")
    cadence = object_value(data.get("cadence", {"type": "cycle"} if mode == "file_mirror" else None),
                           "cadence")
    schedule = cadence.get("type")
    if not isinstance(schedule, str) or f"cadence.{schedule}" not in MANIFEST_FIELDS:
        raise ValueError("unknown cadence")
    _fields(cadence, f"cadence.{schedule}")
    if schedule == "interval":
        cadence = {"type": schedule, "seconds": number(cadence.get("seconds"), "seconds", strict=True)}
    elif schedule == "daily":
        at = cadence.get("at")
        if not isinstance(at, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", at):
            raise ValueError("daily time must have HH:MM format")
        cadence = {"type": schedule, "at": at}
    elif schedule == "cycle":
        cadence = {"type": schedule}
    entry = None
    mirror = None
    callable_name = "run"
    argv = []
    success = {"type": "exit_code"}
    health_max_age = data.get("health_max_age")
    if "health_max_age" in data or mode == "file_mirror":
        health_max_age = number(health_max_age, "health_max_age", strict=True)
    if mode == "function":
        entry = (folder / string(execution.get("file"), "function file")).resolve()
        if not entry.is_relative_to(folder.resolve()) or not entry.is_file():
            raise ValueError("function file must exist within its module folder")
        callable_name = string(execution.get("callable", "run"), "callable")
        if not callable_name.isidentifier():
            raise ValueError("invalid callable name")
    elif mode == "file_mirror":
        mirror = folder / string(execution.get("path"), "mirror path")
        if "timeout_seconds" in data:
            raise ValueError("timeout_seconds applies to launched modules")
    elif mode in ("script", "executable"):
        argv = words(execution.get("argv"), "argv")
        success = object_value(execution.get("success", success), "success").copy()
        method = success.get("type")
        if not isinstance(method, str) or f"success.{method}" not in MANIFEST_FIELDS:
            raise ValueError("unknown success type")
        _fields(success, f"success.{method}")
        if method == "marker":
            success["path"] = folder / string(success.get("path"), "success marker path")
        elif method == "output":
            success["contains"] = string(success.get("contains"), "success output").encode("utf-8")
    timeout = (0 if mode == "file_mirror" else
               number(data.get("timeout_seconds"), "timeout_seconds", strict=True))
    priority = data.get("priority", 100)
    enabled = data.get("enabled", True)
    notify_failure = data.get("notify_failure", True)
    if type(priority) is not int or type(enabled) is not bool or type(notify_failure) is not bool:
        raise ValueError("priority must be an integer and flags must be booleans")
    return Module(name, folder, cadence, mode, entry, callable_name, argv,
                  timeout, priority, enabled, notify_failure, health_max_age, mirror, success)


def discover(root):
    try:
        folders = sorted(root.iterdir())
    except OSError as exc:
        return [], {".": str(exc)}
    groups = {}
    problems = {}
    for folder in folders:
        try:
            if folder.name.startswith(".") or not stat.S_ISDIR(folder.stat().st_mode):
                continue
            module = _read(folder)
        except (OSError, ValueError, RuntimeError) as exc:
            problems[folder.name] = str(exc)
            continue
        groups.setdefault(module.name, []).append(module)
    valid = []
    for name, group in groups.items():
        if len(group) == 1:
            valid.append(group[0])
        else:
            for module in group:
                problems[module.folder.name] = f"duplicate module name: {name}"
    return sorted(valid, key=lambda m: (m.priority, m.name)), problems


def due(cadence, seen_at, last_start, now, wall=dt.datetime.fromtimestamp):
    kind = cadence["type"]
    if kind == "cycle":
        return True
    if kind == "interval":
        return last_start is None or now < last_start or now - last_start >= cadence["seconds"]
    local = wall(now)
    hour, minute = map(int, cadence["at"].split(":"))
    if (local.hour, local.minute) < (hour, minute):
        return False
    if last_start is not None and wall(last_start).date() >= local.date():
        return False
    seen = wall(seen_at)
    return seen.date() < local.date() or (
        seen.date() == local.date() and (seen.hour, seen.minute) <= (hour, minute)
    )
