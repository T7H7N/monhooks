"""Shared validation for manifests and workspace settings."""

import math
import re
from dataclasses import dataclass
from pathlib import Path

from .storage import read_json


def number(value, label, minimum=0, strict=False):
    try:
        valid = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        valid = False
    if not valid or value < minimum or (strict and value == minimum):
        raise ValueError(f"invalid {label}")
    return value


def words(value, label):
    if (not isinstance(value, list) or not value or not value[0]
            or any(not isinstance(item, str) or "\0" in item for item in value)):
        raise ValueError(f"{label} must be an array beginning with a program name")
    return value


def string(value, label):
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError(f"{label} must be a nonempty string")
    return value


def object_value(value, label):
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object")
    return value


def module_name(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", value):
        raise ValueError("invalid module name")
    if re.fullmatch(r"con|prn|aux|nul|(?:com|lpt)[1-9]", value):
        raise ValueError("module name is reserved on Windows")
    return value


@dataclass
class Settings:
    root: Path
    tick: float
    modules: Path
    ledger: Path
    notifier: dict
    scheduler: dict
    service_inventory: object
    priority: object = None
    log_max_bytes: int = 1024 * 1024
    log_backups: int = 3
    inventory_adapters: object = None
    boot_grace_seconds: float = 900

    @property
    def state(self):
        return self.root / "state"

    @property
    def logs(self):
        return self.root / "logs"


def load_settings(root):
    root = Path(root).resolve()
    raw = object_value(read_json(root / "monhooks.json", {}), "settings")
    notifier = object_value(raw.get("notifier", {}), "notifier")
    scheduler = object_value(raw.get("scheduler", {}), "scheduler")
    services = raw.get("service_inventory")
    priority = raw.get("priority")
    if priority not in (None, "below_normal"):
        raise ValueError("priority must be below_normal when set")
    logging = object_value(raw.get("logging", {}), "logging")
    max_bytes = logging.get("max_bytes", 1024 * 1024)
    backups = logging.get("backups", 3)
    if type(max_bytes) is not int or max_bytes < 1 or type(backups) is not int or backups < 0:
        raise ValueError("logging requires positive max_bytes and nonnegative backups")
    return Settings(
        root,
        number(raw.get("tick_seconds", 5), "tick_seconds", strict=True),
        root / string(raw.get("modules", "modules"), "modules"),
        root / string(raw.get("ledger", "ledger.json"), "ledger"),
        notifier,
        scheduler,
        None if services is None else root / string(services, "service_inventory"),
        priority, max_bytes, backups,
        object_value(raw.get("inventory_adapters", {}), "inventory_adapters"),
        number(raw.get("boot_grace_seconds", 900), "boot_grace_seconds"),
    )
