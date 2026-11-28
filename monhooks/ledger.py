"""Compare declared routines with inventory and evidence."""

import json
import math
import stat
import time
from fnmatch import fnmatchcase

from . import host
from .inventory import JSON_HOOKS
from .modules import discover
from .schedulers import Inventory, scheduler_inventory, task_key
from .settings import module_name, number, object_value, string
from .storage import read_json


def _rows(path, scheduler, adapters):
    data = object_value(read_json(path), "ledger")
    rows = data.get("routines")
    if not isinstance(rows, list):
        raise ValueError("routines must be an array")
    names = set()
    identities = set()
    result = []
    for raw in rows:
        row = object_value(raw, "routine").copy()
        name = string(row.get("name"), "routine name")
        purpose = string(row.get("purpose"), "purpose")
        if len(purpose.splitlines()) != 1:
            raise ValueError(f"{name}: purpose must fit on one line")
        string(row.get("owner"), "owner")
        kind = row.get("kind")
        if not isinstance(kind, str) or kind not in {"module", "schedule", "service", *adapters}:
            raise ValueError(f"{name}: unknown routine kind")
        ref = row.get("ref", name)
        if kind in adapters:
            ref = adapters[kind][0].reference(ref)
        elif kind == "schedule" and scheduler.get("type") == "windows":
            ref = task_key(ref)
        elif kind == "schedule" and scheduler.get("type") != "cron":
            ref = string(ref, "reference")
        else:
            ref = module_name(ref)
        if name in names or (kind, ref) in identities:
            raise ValueError(f"{name}: duplicate name or reference")
        names.add(name)
        identities.add((kind, ref))
        enabled = row.get("enabled", True)
        if type(enabled) is not bool:
            raise ValueError(f"{name}: enabled must be a boolean")
        if not enabled:
            string(row.get("reason"), "disabled reason")
        number(row.get("expected_seconds"), "expected_seconds", strict=True)
        number(row.get("grace_seconds", 0), "grace_seconds")
        if "active_since" in row:
            number(row["active_since"], "active_since")
        evidence = object_value(row.get("evidence"), "evidence")
        source = evidence.get("type")
        if source == "file":
            string(evidence.get("path"), "evidence path")
        elif source != "module_success" or kind != "module":
            raise ValueError(f"{name}: incompatible evidence type")
        row.update(ref=ref, enabled=enabled)
        result.append(row)
    rules = data.get("exclusions", [])
    if not isinstance(rules, list):
        raise ValueError("exclusions must be an array")
    exclusions = []
    for raw in rules:
        rule = object_value(raw, "exclusion")
        kind = string(rule.get("kind"), "exclusion kind")
        if kind not in {"module", "schedule", "service", *adapters}:
            raise ValueError(f"unknown exclusion kind: {kind}")
        pattern = string(rule.get("pattern"), "exclusion pattern")
        if kind == "schedule" and scheduler.get("type") == "windows":
            pattern = pattern.replace("/", "\\").casefold()
        exclusions.append((kind, pattern, string(rule.get("reason"), "exclusion reason")))
    return result, identities, exclusions


def _excluded(exclusions, kind, ref):
    key = ref if isinstance(ref, str) else json.dumps(ref, ensure_ascii=False, separators=(",", ":"))
    return next((reason for space, pattern, reason in exclusions
                 if space == kind and fnmatchcase(key, pattern)), None)


def _services(path):
    if path is None:
        return Inventory()
    items = {}
    try:
        for marker in path.iterdir():
            if marker.suffix == ".alive" and stat.S_ISREG(marker.stat().st_mode):
                items[module_name(marker.stem)] = marker.stem
    except (OSError, ValueError) as exc:
        return Inventory(items, f"service inventory could not be verified: {exc}")
    return Inventory(items)


def _stamp(row, settings):
    rule = row["evidence"]
    try:
        if rule["type"] == "file":
            info = (settings.root / rule["path"]).stat()
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("expected a regular evidence file")
            return info.st_mtime
        state = object_value(read_json(settings.state / "runs.json", {"modules": {}}), "run records")
        records = object_value(state.get("modules"), "module records")
        record = object_value(records.get(row["ref"], {}), "module record")
        return record.get("last_success")
    except FileNotFoundError:
        return None


def _judge(row, settings, sources, modules, now):
    if not row["enabled"]:
        return "disabled", row["reason"]
    kind, ref = row["kind"], row["ref"]
    source = sources[kind]
    if kind == "schedule" and settings.scheduler.get("type") == "windows" and not source.error:
        if not ref.startswith(task_key(settings.scheduler["folder"]) + "\\"):
            return "unknown", "reference is outside the configured scheduler folder"
    if ref not in source.items and (kind != "service" or settings.service_inventory is not None):
        if source.error:
            return "unknown", source.error
        return "missing", "reference absent from inventory"
    if kind == "module" and not modules[ref].enabled:
        return "inactive", "module is disabled"
    try:
        stamp = _stamp(row, settings)
        if stamp is not None and (type(stamp) not in (int, float) or not math.isfinite(stamp) or stamp > now):
            return "unknown", "invalid or future evidence time"
    except (OSError, ValueError, OverflowError) as exc:
        return "unknown", f"evidence could not be verified: {exc}"
    since = row.get("active_since")
    window = row["expected_seconds"] + row.get("grace_seconds", 0)
    if since is not None and since > now:
        return "unknown", "activation time is in the future"
    if stamp is not None and (since is None or stamp >= since) and now - stamp <= window:
        return "healthy", f"evidence age {now - stamp:g} seconds"
    if since is not None and now - since <= window:
        return "pending", "within activation window"
    return "overdue", "no timely success evidence"


def _startup_delay(settings, boot_age, login_age):
    window = settings.boot_grace_seconds
    if not window:
        return None
    boot = boot_age()
    if type(boot) not in (int, float) or not math.isfinite(boot) or boot < 0:
        return "unknown", "host boot time could not be verified"
    if boot < window:
        return "pending", "within host boot grace"
    login = login_age()
    if type(login) in (int, float) and 0 <= login < window:
        return "pending", "within interactive logon grace"
    return None


def check(settings, clock=time.time, query=scheduler_inventory, adapters=None,
          boot_age=host.boot_age, login_age=host.login_age):
    now = clock()
    registry = {"json_hooks": JSON_HOOKS, **(adapters or {})}
    configured = {}
    for kind, raw in (settings.inventory_adapters or {}).items():
        module_name(kind)
        if kind in ("module", "schedule", "service"):
            raise ValueError(f"reserved inventory kind: {kind}")
        config = object_value(raw, "inventory adapter")
        adapter_type = string(config.get("type"), "inventory adapter type")
        if adapter_type not in registry:
            raise ValueError(f"unknown inventory adapter type: {adapter_type}")
        configured[kind] = (registry[adapter_type], config)
    rows, registered, exclusions = _rows(settings.ledger, settings.scheduler, configured)
    discovered, problems = discover(settings.modules)
    modules = {module.name: module for module in discovered}
    sources = {
        "module": Inventory({name: name for name in modules}, "; ".join(
            f"{folder}: {error}" for folder, error in problems.items()
        )),
        "schedule": query(settings.scheduler) if settings.scheduler.get("type") or any(
            row["kind"] == "schedule" and row["enabled"] for row in rows
        ) else Inventory(),
        "service": _services(settings.service_inventory),
    }
    for kind, (adapter, config) in configured.items():
        try:
            sources[kind] = adapter.read(settings.root, config)
        except (OSError, ValueError) as exc:
            sources[kind] = Inventory(error=f"inventory could not be verified: {exc}")
    findings = []
    delay_checked, delay = False, None
    for row in rows:
        reason = _excluded(exclusions, row["kind"], row["ref"])
        if reason and row["enabled"]:
            status, detail = "excluded", reason
        else:
            status, detail = _judge(row, settings, sources, modules, now)
        if status == "overdue":
            if not delay_checked:
                delay = _startup_delay(settings, boot_age, login_age)
                delay_checked = True
            if delay:
                status, detail = delay
        findings.append({"name": row["name"], "kind": row["kind"], "ref": row["ref"],
                         "owner": row["owner"], "purpose": row["purpose"],
                         "status": status, "detail": detail})
    for kind, source in sources.items():
        for ref, label in sorted(source.items.items()):
            if (kind, ref) not in registered:
                reason = _excluded(exclusions, kind, ref)
                findings.append({"name": label, "kind": kind, "ref": ref,
                                 "status": "excluded" if reason else "unregistered",
                                 "detail": reason or "inventory entry has no ledger row"})
    return {"routines": findings,
            "inventory_errors": {kind: source.error for kind, source in sources.items() if source.error}}
