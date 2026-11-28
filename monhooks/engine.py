"""Run due modules and keep separate attempt, success, and health records."""

import json
import os
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .modules import discover, due
from .notify import KINDS, Notifier
from .process import CLEANUP_SECONDS, lower_priority, run_child
from .settings import object_value, string
from .storage import append_log, append_output, exclusive, read_json, write_json


RUN_ERRORS = (OSError, ValueError, OverflowError, subprocess.SubprocessError)


def _marker(path):
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("expected a regular marker file")
    return info.st_mtime_ns


def _contains(output, expected):
    output.seek(0)
    tail = b""
    while True:
        chunk = output.read(64 * 1024)
        if not chunk:
            return False
        sample = tail + chunk
        if expected in sample:
            return True
        tail = sample[-(len(expected) - 1):] if len(expected) > 1 else b""


def _invoke(module, context, settings, runner):
    success = module.success
    marker = success.get("path")
    before = _marker(marker) if marker is not None else None
    with tempfile.TemporaryFile() as output:
        try:
            if module.mode == "function":
                with tempfile.TemporaryDirectory(dir=settings.state) as work:
                    request = Path(work) / "request.json"
                    reply = Path(work) / "reply.json"
                    write_json(request, context)
                    argv = [sys.executable, "-B", str(Path(__file__).with_name("worker.py")),
                            str(module.entry), module.callable_name, str(request), str(reply)]
                    outcome = runner(argv, module.folder, module.timeout, output)
                    result = read_json(reply) if outcome.code == 0 else {}
            else:
                argv = list(module.argv)
                if argv[0] == "{python}":
                    argv[0] = sys.executable
                if not Path(argv[0]).is_absolute() and ("/" in argv[0] or "\\" in argv[0]):
                    argv[0] = str(module.folder / argv[0])
                outcome = runner(argv, module.folder, module.timeout, output)
                result = {}
            if outcome.code != 0:
                detail = outcome.detail or f"exit code {outcome.code}"
                return ("timeout" if outcome.expired else "failure", detail,
                        "timeout" if outcome.expired else "execution", outcome.code)
            if marker is not None:
                after = _marker(marker)
                if after is None or (before is not None and after <= before):
                    return "failure", "success marker did not advance", "success-marker", outcome.code
            if success["type"] == "output" and not _contains(output, success["contains"]):
                return "failure", "success string was absent from this run", "success-output", outcome.code
        finally:
            append_output(settings.logs / f"{module.name}.log", output,
                          settings.log_max_bytes, settings.log_backups)
    result = object_value(result, "function result")
    kind = result.get("kind", "complete")
    if kind not in KINDS:
        raise ValueError("unknown function result kind")
    message = result.get("message", "")
    if not isinstance(message, str):
        raise ValueError("function message must be a string")
    key = string(result.get("key", kind), "event key")
    return kind, message, key, outcome.code


def _health(module, row, now):
    if module.mirror is None:
        stamp = row.get("last_success")
        if stamp is None:
            if now - row.get("health_since", row.get("seen_at", now)) <= module.health_max_age:
                return "pending", "waiting for initial success", None
            return "stale", "no success was recorded within the health window", None
    else:
        try:
            modified = _marker(module.mirror)
        except (OSError, ValueError) as exc:
            return "unknown", f"mirror could not be read: {exc}", None
        if modified is None:
            return "stale", "mirror file is missing", None
        stamp = modified / 1_000_000_000
    if stamp > now:
        return "unknown", "success time is in the future", None
    age = now - stamp
    if age > module.health_max_age:
        return "stale", f"last success is {age:g} seconds old", stamp
    return "healthy", f"last success is {age:g} seconds old", stamp


def status(settings, clock=time.time):
    state = read_json(settings.state / "runs.json", {"modules": {}})
    rows = state["modules"]
    now = clock()
    modules, _ = discover(settings.modules)
    for module in modules:
        row = rows.get(module.name, {})
        if module.enabled and module.health_max_age is not None:
            health, detail, stamp = _health(module, row, now)
            row.update(health=health, health_detail=detail)
            if module.mirror is not None and stamp is not None:
                row["last_success"] = stamp
            rows[module.name] = row
        else:
            row.pop("health", None)
            row.pop("health_detail", None)
    return {"heartbeat": read_json(settings.state / "heartbeat.json", {}),
            "modules": rows, "isolation": state.get("isolation", {"mode": "unobserved"})}


def _inventory_absence_is_known(root, problems):
    if "." not in problems:
        return True
    try:
        root.stat()
    except FileNotFoundError:
        return True
    except OSError:
        pass
    return False


class Engine:
    def __init__(self, settings, clock=time.time, runner=run_child, sleeper=time.sleep):
        self.settings = settings
        self.clock = clock
        self.runner = runner
        self.sleep = sleeper
        self.records = settings.state / "runs.json"
        self.events = settings.logs / "events.jsonl"
        self.instance = os.environ.get("MONHOOKS_INSTANCE", "")

    def _log(self, event):
        line = (json.dumps(event, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
        append_log(self.events, line, self.settings.log_max_bytes, self.settings.log_backups)

    def _save(self, path, data):
        try:
            write_json(path, data)
        except PermissionError as exc:
            if path not in self.write_errors:
                self.write_errors.add(path)
                self._log({"at": self.clock(), "kind": "state_write_error", "file": path.name,
                           "message": f"state update skipped after retries: {exc}"})

    def heartbeat(self, allowance=0):
        now = self.clock()
        self._save(self.settings.state / "heartbeat.json", {
            "instance": self.instance, "at": now, "busy_until": now + allowance,
        })

    def _launch(self, argv, folder, timeout, output):
        options = {"priority": self.settings.priority} if self.runner is run_child else {}
        outcome = self.runner(argv, folder, timeout, output, **options)
        if outcome.isolation == "none":
            if self.isolation is None or self.isolation["mode"] != "none":
                self._log({"at": self.clock(), "kind": "isolation_error",
                           "message": f"no isolation: {outcome.isolation_error}"})
            self.isolation = {"mode": "none", "detail": outcome.isolation_error}
        elif outcome.isolation and self.isolation is None:
            self.isolation = {"mode": outcome.isolation}
        return outcome

    def serve(self, repeat=False):
        with exclusive(self.settings.state / "runner.lock"):
            data = object_value(read_json(self.records, {"modules": {}, "sent": {}}), "run records")
            rows = object_value(data["modules"], "module records")
            sent = object_value(data["sent"], "notification history")
            burst = object_value(data.setdefault("burst", {}), "notification burst")
            notifier = Notifier(self.settings.notifier, self.settings.root, sent, self._launch, burst)
            self.settings.logs.mkdir(parents=True, exist_ok=True)
            if self.settings.priority == "below_normal":
                try:
                    lower_priority()
                except OSError as exc:
                    self._log({"at": self.clock(), "kind": "priority_error", "message": str(exc)})
            while True:
                report = self._cycle(data, rows, notifier)
                if not repeat:
                    return report
                self.sleep(self.settings.tick)

    def _module_run(self, module, row, started, data, mirror):
        row.update(last_start=started, kind="running", exit_code=None, message="")
        self._save(self.records, data)
        self.heartbeat(module.timeout + CLEANUP_SECONDS)
        if mirror is not None:
            health, message, stamp = mirror
            if stamp is not None:
                row["last_success"] = stamp
            kind = {"healthy": "complete", "stale": "stale", "unknown": "unknown"}[health]
            key, code = "mirror", None
        else:
            context = {"name": module.name, "started_at": started, "root": str(self.settings.root),
                       "module_dir": str(module.folder), "state_dir": str(self.settings.state)}
            try:
                kind, message, key, code = _invoke(module, context, self.settings, self._launch)
            except RUN_ERRORS as exc:
                kind, message, key, code = "failure", str(exc), "execution", None
        finished = self.clock()
        row.update(last_finish=finished, kind=kind, exit_code=code, message=message)
        if kind == "complete" and mirror is None:
            row["last_success"] = finished
        self._save(self.records, data)
        event = {"at": finished, "module": module.name, "kind": kind, "key": key,
                 "message": message, "exit_code": code}
        self._log(event)
        return event

    def _cycle(self, data, rows, notifier):
        self.write_errors = set()
        self.isolation = None
        self.heartbeat()
        stamp = self.clock()
        modules, problems = discover(self.settings.modules)
        for folder, problem in problems.items():
            self._log({"at": stamp, "kind": "discovery", "folder": folder, "message": problem})
        if not modules and not problems:
            self._log({"at": stamp, "kind": "warning", "message": "no module folders"})
        notification_errors, results, timeouts = [], [], []

        def send(event=None):
            self.heartbeat(notifier.timeout + CLEANUP_SECONDS)
            try:
                if event is None:
                    notifier.flush(self.clock())
                else:
                    notifier.deliver(event, now=self.clock())
                self._save(self.records, data)
                return True
            except RUN_ERRORS as exc:
                error = {"at": self.clock(), "module": event["module"] if event else "core",
                         "kind": "notification_error", "message": str(exc)}
                self._log(error)
                notification_errors.append(error)
                return False

        send()
        present = {module.name for module in modules}
        if _inventory_absence_is_known(self.settings.modules, problems):
            for name, row in rows.items():
                if name in present or not row.get("was_enabled", row.get("active", False)):
                    continue
                row.update(active=False, was_enabled=True,
                           missing_cycles=min(2, row.get("missing_cycles", 0) + 1))
                if row["missing_cycles"] == 2 and not row.get("missing_reported"):
                    row.update(health="missing", health_detail="module disappeared from discovery")
                    event = {"at": self.clock(), "module": name, "kind": "warning", "key": "missing",
                             "message": "module disappeared after one grace cycle"}
                    row["missing_reported"] = send(event)
                    self._log(event)
        for module in modules:
            if not module.enabled:
                if module.name in rows:
                    rows[module.name].update(active=False, was_enabled=False, missing_cycles=0,
                                             missing_reported=False)
                continue
            row = rows.setdefault(module.name, {})
            if not row.get("active") or row.get("cadence") != module.cadence:
                row.update(cadence=module.cadence, seen_at=stamp, last_start=None, active=True)
            evidence = str(module.mirror) if module.mirror is not None else "launch"
            if row.get("evidence_source", "launch") != evidence:
                row.pop("last_success", None)
            if not row.get("was_enabled", True) or "health_since" not in row:
                row["health_since"] = row["seen_at"]
            row.update(was_enabled=True, missing_cycles=0, missing_reported=False,
                       evidence_source=evidence)
            started = self.clock()
            mirror = _health(module, row, started) if module.mirror is not None else None
            if due(module.cadence, row["seen_at"], row["last_start"], started):
                event = self._module_run(module, row, started, data, mirror)
                results.append(event)
                kind = event["kind"]
                if kind == "timeout" and module.notify_failure:
                    timeouts.append({**event, "kind": "failure"})
                elif kind == "failure" and module.notify_failure:
                    send(event)
                elif module.mirror is None and (
                        kind in ("warning", "decision") or (kind == "complete" and event["message"])):
                    send(event)
            if module.health_max_age is not None:
                health, detail, observed = mirror or _health(module, row, self.clock())
                if module.mirror is not None and observed is not None:
                    row["last_success"] = observed
                row.update(health=health, health_detail=detail)
                if health == "stale" and module.notify_failure:
                    send({"at": self.clock(), "module": module.name, "kind": "warning",
                          "key": "stale", "message": f"stale: {detail}"})
            else:
                row.pop("health", None)
                row.pop("health_detail", None)
        if len(timeouts) > 1:
            combined = {"at": self.clock(), "module": "core", "kind": "warning", "key": "host-saturated",
                        "message": "host saturated? multiple modules timed out in one cycle",
                        "modules": [event["module"] for event in timeouts]}
            self._log(combined)
            send(combined)
        elif timeouts:
            send(timeouts[0])
        if self.isolation is not None:
            data["isolation"] = self.isolation
        self.heartbeat()
        self._save(self.records, data)
        return {"runs": results, "discovery_errors": problems, "notification_errors": notification_errors}
