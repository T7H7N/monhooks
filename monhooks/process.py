"""Bounded child execution with no shell and no output pipes."""

import os
import signal
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


WINDOW_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
CLEANUP_SECONDS = 5


@dataclass
class Outcome:
    code: object
    detail: str = ""
    expired: bool = False
    isolation: object = None
    isolation_error: str = ""


def lower_priority():
    if os.name == "nt":
        from .winjob import lower_priority as lower_windows_priority

        lower_windows_priority()
    else:
        os.nice(max(0, 5 - os.nice(0)))


def _stop(child):
    if os.name == "nt":
        try:
            result = subprocess.run(
                ["taskkill", "/PID", str(child.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=2, creationflags=WINDOW_FLAGS,
            )
            if result.returncode == 0:
                return ""
        except (OSError, subprocess.TimeoutExpired):
            pass
        if child.poll() is None:
            child.kill()
        return "process tree cleanup could not be confirmed"
    try:
        os.killpg(child.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    return ""


def _cleanup(child):
    try:
        detail = _stop(child) if child.poll() is None or os.name != "nt" else ""
        child.wait(timeout=2)
        return detail
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"child cleanup incomplete: {exc}"


def run_child(argv, cwd, timeout, output, env=None, popen=None, priority=None):
    if popen is None:
        return _contained(argv, cwd, timeout, output, env, priority)
    try:
        child = popen(
            argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=output,
            stderr=subprocess.STDOUT, creationflags=WINDOW_FLAGS,
            start_new_session=os.name != "nt",
        )
    except OSError as exc:
        return Outcome(None, f"could not launch: {exc}")
    try:
        return Outcome(child.wait(timeout=timeout))
    except subprocess.TimeoutExpired:
        detail = _cleanup(child)
        message = f"exceeded {timeout:g} seconds"
        return Outcome(None, f"{message}. {detail}" if detail else message, True)
    except BaseException:
        _cleanup(child)
        raise


def _contained(argv, cwd, timeout, output, env, priority):
    windows = os.name == "nt"
    job = None
    error = ""
    mode = "job_object" if windows else "process_group"
    flags = WINDOW_FLAGS
    if priority == "below_normal":
        flags |= getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
    guard = str(Path(__file__).with_name("childguard.py"))
    command = [sys.executable, "-B", guard, priority or "normal", *argv]
    options = dict(cwd=cwd, env=env, stdout=output, stderr=subprocess.STDOUT, creationflags=flags)
    try:
        child = subprocess.Popen(command, stdin=subprocess.PIPE, start_new_session=not windows,
                                 **options)
    except OSError as exc:
        if windows:
            return Outcome(None, f"could not launch: {exc}", isolation="none", isolation_error=str(exc))
        # A host may deny session creation. Continue with direct-child cleanup.
        mode, error = "none", str(exc)
        try:
            child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, **options)
        except OSError as launch_error:
            return Outcome(None, f"could not launch: {launch_error}",
                           isolation=mode, isolation_error=error)
    try:
        if windows:
            from .winjob import Job

            try:
                job = Job(child.pid)
            except OSError as exc:
                mode, error = "none", str(exc)
        if child.stdin is not None:
            child.stdin.write(b"+")
            child.stdin.flush()
        return Outcome(child.wait(timeout=timeout), isolation=mode, isolation_error=error)
    except subprocess.TimeoutExpired:
        return Outcome(None, f"exceeded {timeout:g} seconds", True, mode, error)
    except OSError as exc:
        return Outcome(None, f"could not launch: {exc}", isolation=mode, isolation_error=error)
    finally:
        try:
            if child.stdin is not None:
                try:
                    child.stdin.close()
                except BrokenPipeError:
                    pass
            if job is not None:
                job.close()
                child.wait(timeout=CLEANUP_SECONDS)
            elif mode == "process_group":
                try:
                    child.wait(timeout=CLEANUP_SECONDS)
                except subprocess.TimeoutExpired:
                    _cleanup(child)
            elif windows:
                _cleanup(child)
            elif child.poll() is None:
                child.kill()
                child.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            # The outcome still reports the original execution result.
            pass
