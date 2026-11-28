"""Read configured scheduler scopes without changing their contents."""

import csv
import io
import json
import os
import re
import subprocess
from dataclasses import dataclass, field

from .process import WINDOW_FLAGS
from .settings import module_name, string


@dataclass
class Inventory:
    items: dict = field(default_factory=dict)
    error: str = ""


def task_key(value):
    name = string(value, "task path").replace("/", "\\")
    if not name.startswith("\\") or any(item in ("", ".", "..") for item in name[1:].split("\\")):
        raise ValueError("expected a scheduler path with a folder or task name")
    return name.casefold()


def _output(data, windows=False):
    if isinstance(data, str):
        return data
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    if windows and b"\0" in data:
        return data.decode("utf-16-le")
    return data.decode("oem" if windows and os.name == "nt" else "utf-8-sig")


def _windows(config, runner):
    folder = config.get("folder", "")
    prefix = task_key(folder) + "\\"
    try:
        result = runner(["schtasks", "/Query", "/FO", "CSV", "/NH"], capture_output=True,
                        timeout=10, creationflags=WINDOW_FLAGS)
        if result.returncode != 0:
            raise ValueError(f"scheduler query exit code {result.returncode}")
        text = _output(result.stdout, windows=True)
        items = {}
        for row in csv.reader(io.StringIO(text, newline=""), strict=True):
            if not row:
                continue
            if len(row) != 3:
                raise ValueError("unexpected scheduler listing format")
            key = task_key(row[0])
            if key.startswith(prefix):
                items[key] = row[0]
        return Inventory(items)
    except (OSError, ValueError, csv.Error, subprocess.SubprocessError) as exc:
        try:
            return _scoped_windows(folder.replace("/", "\\"), prefix, runner)
        except (OSError, ValueError, subprocess.SubprocessError) as fallback:
            return Inventory(error=f"both Windows inventory queries failed: {exc}; {fallback}")


def _scoped_windows(folder, prefix, runner):
    # A failure anywhere in a full listing can hide an otherwise readable folder.
    command = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$service = New-Object -ComObject Schedule.Service
$service.Connect()
function Read-Paths($directory) {
    foreach ($task in $directory.GetTasks(1)) { [string] $task.Path }
    foreach ($child in $directory.GetFolders(0)) { Read-Paths $child }
}
$paths = @(Read-Paths ($service.GetFolder($env:MONHOOKS_TASK_FOLDER)))
ConvertTo-Json -InputObject $paths -Compress
"""
    result = runner(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
        env={**os.environ, "MONHOOKS_TASK_FOLDER": folder}, capture_output=True,
        timeout=10, creationflags=WINDOW_FLAGS,
    )
    if result.returncode != 0:
        raise ValueError(f"scoped query exit code {result.returncode}")
    data = json.loads(_output(result.stdout))
    if not isinstance(data, list):
        raise ValueError("unexpected scoped listing format")
    items = {}
    for name in data:
        key = task_key(name)
        if not key.startswith(prefix):
            raise ValueError("scoped listing returned a task outside the folder")
        items[key] = name
    return Inventory(items)


def _cron(runner):
    result = runner(["crontab", "-l"], capture_output=True, timeout=10,
                    env={**os.environ, "LC_ALL": "C"})
    if result.returncode != 0:
        error = _output(result.stderr).strip()
        if result.returncode == 1 and re.fullmatch(r"no crontab for [^\n]+", error):
            return Inventory()
        return Inventory(error=f"crontab query exit code {result.returncode}")
    pending = None
    items = {}
    for line in _output(result.stdout).splitlines():
        line = line.strip()
        if line.startswith("# monhooks:"):
            if pending is not None:
                raise ValueError("cron tag has no following job")
            pending = module_name(line.split(":", 1)[1].strip())
        elif line and not line.startswith("#") and pending is not None:
            if (re.match(r"\w+\s*=", line)
                    or len(line.split()) < (2 if line.startswith("@") else 6)):
                raise ValueError("expected a cron job after its tag")
            if pending in items:
                raise ValueError("duplicate cron tag")
            items[pending] = pending
            pending = None
    if pending is not None:
        raise ValueError("cron tag has no following job")
    return Inventory(items)


def scheduler_inventory(config, runner=subprocess.run):
    try:
        kind = config.get("type")
        if kind == "windows":
            return _windows(config, runner)
        if kind == "cron":
            return _cron(runner)
        return Inventory(error="scheduler inventory is unconfigured")
    except (OSError, ValueError, csv.Error, subprocess.SubprocessError) as exc:
        return Inventory(error=f"scheduler query could not be verified: {exc}")
