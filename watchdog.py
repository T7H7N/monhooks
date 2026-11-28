"""Supervise one owned core process using only the standard library."""

import argparse
import json
import math
import os
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path


class Watchdog:
    def __init__(self, heartbeat, spawn, record, stale, grace, delay,
                 clock=time.monotonic, wall=time.time):
        self.heartbeat = heartbeat
        self.spawn = spawn
        self.record = record
        self.stale = stale
        self.grace = grace
        self.delay = delay
        self.clock = clock
        self.wall = wall
        self.child = None
        self.last_heartbeat = None
        self.next_start = float("-inf")

    def _fresh(self):
        try:
            data = json.loads(self.heartbeat.read_text(encoding="utf-8"))
            at, lease = data["at"], data["busy_until"]
            if (data["instance"] == self.instance and
                    all(type(stamp) in (int, float) and math.isfinite(stamp) for stamp in (at, lease)) and
                    at <= lease):
                self.last_heartbeat = (at, lease)
        except (OSError, ValueError, TypeError, KeyError, OverflowError):
            pass
        if self.last_heartbeat is None:
            return False
        at, lease = self.last_heartbeat
        now = self.wall()
        return at <= now and now - lease <= self.stale

    def _stop(self):
        if self.child is None:
            return True
        try:
            if self.child.poll() is None:
                if os.name == "nt":
                    self.child.kill()
                else:
                    self.child.terminate()
                try:
                    self.child.wait(timeout=6)
                except subprocess.TimeoutExpired:
                    self.child.kill()
                    self.child.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired) as exc:
            if self.child.poll() is None:
                self.record(f"could not stop core: {exc}")
                return False
        self.child = None
        return True

    def step(self):
        now = self.clock()
        if self.child is not None:
            code = self.child.poll()
            if code is not None:
                self.record(f"core exited with code {code}")
                self.child = None
                self.next_start = now + self.delay
            elif now - self.started >= self.grace and not self._fresh():
                if self._stop():
                    self.record("restarting after absent or stale heartbeat")
                    self.next_start = self.clock() + self.delay
        if self.child is None and now >= self.next_start:
            self.instance = uuid.uuid4().hex
            self.last_heartbeat = None
            try:
                self.child = self.spawn(self.instance)
                self.started = self.clock()
                self.record("core started")
            except OSError as exc:
                self.next_start = self.clock() + self.delay
                self.record(f"could not start core: {exc}")

    def close(self):
        return self._stop()


def _positive(text):
    value = float(text)
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError("expected positive seconds")
    return value


def _interrupt(signum, frame):
    raise KeyboardInterrupt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, default=Path.cwd(), help="directory containing the package")
    parser.add_argument("--root", type=Path, default=Path("."), help="workspace, relative to checkout")
    parser.add_argument("--interval", type=_positive, default=5)
    parser.add_argument("--stale", type=_positive, default=45)
    parser.add_argument("--startup-grace", type=_positive, default=20)
    parser.add_argument("--restart-delay", type=_positive, default=10)
    args = parser.parse_args(argv)
    checkout = args.checkout.resolve()
    root = (checkout / args.root).resolve()
    logs = root / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    notifier = None

    def spawn(instance):
        command = [sys.executable, "-B", "-m", "monhooks", "--root", str(root), "daemon"]
        with (logs / "supervised-core.log").open("ab") as output:
            return subprocess.Popen(
                command, cwd=checkout, env={**os.environ, "MONHOOKS_INSTANCE": instance},
                stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )

    def journal(message):
        try:
            with (logs / "watchdog.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps({"at": time.time(), "message": message}) + "\n")
        except OSError as exc:
            if sys.stderr is not None:
                print(f"watchdog: {message}. Could not write the log: {exc}", file=sys.stderr)

    def notices(message=None):
        nonlocal notifier
        try:
            if notifier is None:
                # Alerting can fail independently of the restart loop.
                from notice_adapter import Notifier

                config_path = root / "monhooks.json"
                try:
                    config = json.loads(config_path.read_text(encoding="utf-8-sig"))
                except FileNotFoundError:
                    config = {}
                notifier = Notifier(config.get("notifier", {}), root, {}, source="watchdog")
            now = time.time()
            if message is None:
                notifier.flush(now)
            else:
                notifier.deliver({"at": now, "module": "watchdog", "kind": "failure",
                                  "key": message.split(":", 1)[0], "message": message})
        except Exception as exc:
            journal(f"watchdog notification unavailable: {exc}")

    def record(message):
        journal(message)
        if message != "core started":
            notices(message)

    monitor = Watchdog(root / "state" / "heartbeat.json", spawn, record,
                       args.stale, args.startup_grace, args.restart_delay)
    previous = signal.signal(signal.SIGTERM, _interrupt) if os.name != "nt" else None
    try:
        while True:
            monitor.step()
            if notifier is not None:
                notices()
            time.sleep(args.interval)
    except KeyboardInterrupt:
        return 130 if monitor.close() else 1
    finally:
        if previous is not None:
            signal.signal(signal.SIGTERM, previous)


if __name__ == "__main__":
    raise SystemExit(main())
