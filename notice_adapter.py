"""Notification contract shared by the core and the independent watchdog."""

import json
import math
import subprocess


KINDS = ("complete", "warning", "failure", "decision")
BURST_KINDS = ("warning", "failure")


def _number(value, label, positive=False):
    try:
        valid = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        valid = False
    if not valid or value < 0 or (positive and value == 0):
        raise ValueError(f"invalid {label}")
    return value


def _command(argv, cwd, timeout, output):
    result = subprocess.run(
        argv, cwd=cwd, timeout=timeout, stdin=subprocess.DEVNULL, stdout=output,
        stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return result.returncode, ""


class Notifier:
    def __init__(self, config, root, sent, runner=None, burst=None, source="core"):
        if not isinstance(config, dict):
            raise ValueError("notifier must be an object")
        self.sent = sent
        self.kind = config.get("type", "noop")
        self.window = 60 * _number(config.get("cooldown_minutes", 10), "cooldown_minutes")
        self.limit = config.get("burst_limit", 3)
        if type(self.limit) is not int or self.limit < 0:
            raise ValueError("burst_limit must be a nonnegative integer")
        self.span = _number(config.get("burst_window_seconds", 600), "burst_window_seconds", True)
        self.burst = {} if burst is None else burst
        self.source = source
        self.root = root
        self.runner = runner
        self.timeout = 0
        if self.kind == "file":
            path = config.get("path")
            if not isinstance(path, str) or not path.strip() or "\0" in path:
                raise ValueError("notification file must be a nonempty path")
            self.path = root / path
        elif self.kind == "command":
            self.argv = config.get("argv")
            if (not isinstance(self.argv, list) or not self.argv or not self.argv[0]
                    or any(not isinstance(arg, str) or "\0" in arg for arg in self.argv)):
                raise ValueError("notification argv must be an array beginning with a program name")
            self.timeout = _number(config.get("timeout_seconds", 10), "notification timeout", True)
        elif self.kind != "noop":
            raise ValueError("unknown notification adapter")

    def _send(self, event):
        if self.kind == "file":
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("ab") as stream:
                stream.write((json.dumps(event, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8"))
        elif self.kind == "command":
            args = (self.argv + [json.dumps(event, ensure_ascii=True)], self.root,
                    self.timeout, subprocess.DEVNULL)
            if self.runner is None:
                code, detail = _command(*args)
            else:
                result = self.runner(*args)
                code, detail = result.code, result.detail
            if code != 0:
                raise OSError(detail or f"notification exit code {code}")

    def flush(self, now):
        for key, when in list(self.sent.items()):
            if not 0 <= now - when < self.window:
                del self.sent[key]
        start = self.burst.get("start")
        if start is None or 0 <= now - start < self.span:
            return
        count = self.burst["suppressed"]
        if count:
            self._send({
                "at": now, "module": self.source, "kind": "warning", "key": "burst-summary",
                "message": f"{count} additional warnings or failures were grouped",
                "suppressed": count,
            })
        self.burst.clear()

    def deliver(self, event, now=None):
        stamp = event["at"] if now is None else now
        grouped = self.limit and event["kind"] in BURST_KINDS
        if grouped:
            self.flush(stamp)
        key = json.dumps([event["module"], event["kind"], event["key"]])
        last = self.sent.get(key)
        if last is not None and 0 <= stamp - last < self.window:
            return False
        if grouped and self.burst.get("shown", 0) >= self.limit:
            self.burst["suppressed"] += 1
        else:
            self._send(event)
            if grouped:
                if "start" not in self.burst:
                    self.burst.update(start=stamp, shown=0, suppressed=0)
                self.burst["shown"] += 1
        self.sent[key] = stamp
        return True
