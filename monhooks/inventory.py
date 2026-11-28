"""Read an inventory from a user-defined JSON document."""

import json
from dataclasses import dataclass

from .schedulers import Inventory
from .settings import object_value, string
from .storage import read_json


@dataclass
class InventoryAdapter:
    read: object
    reference: object


def hook_reference(value):
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError("expected [event, condition, target]")
    event, condition, target = value
    if not isinstance(condition, str) or "\0" in condition:
        raise ValueError("condition must be a string")
    return string(event, "event"), condition, string(target, "target")


def hook_inventory(root, config):
    try:
        path = root / string(config.get("path"), "inventory path")
        selector = config.get("list_path", [])
        if not isinstance(selector, list):
            raise ValueError("list_path must be an array of field names")
        fields = object_value(config.get("fields"), "inventory fields")
        fields = [string(fields.get(item), f"{item} field") for item in ("event", "condition", "target")]
        if len(set(fields)) != 3:
            raise ValueError("inventory fields must be distinct")
        rows = read_json(path)
        for key in selector:
            rows = object_value(rows, "inventory parent")[string(key, "list_path field")]
        if not isinstance(rows, list):
            raise ValueError("expected an inventory array")
        items = {}
        for raw in rows:
            row = object_value(raw, "inventory item")
            ref = hook_reference([row[key] for key in fields])
            items[ref] = json.dumps(ref, ensure_ascii=False)
        return Inventory(items)
    except (OSError, ValueError, KeyError) as exc:
        return Inventory(error=f"JSON inventory could not be verified: {exc}")


JSON_HOOKS = InventoryAdapter(hook_inventory, hook_reference)
