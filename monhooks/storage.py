"""Local JSON records and a lock held for the lifetime of an open file."""

import errno
import json
import os
import tempfile
import time
from contextlib import contextmanager


class Busy(Exception):
    """Another runner holds the workspace lock."""


def read_json(path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        if default is not None:
            return default
        raise


def write_json(path, data):
    for delay in (0.01, 0.03, 0.06, None):
        try:
            _write_json(path, data)
            return
        except PermissionError:
            if delay is None:
                raise
            time.sleep(delay)


def _write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, scratch = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(data, stream, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
        os.replace(scratch, path)
    finally:
        try:
            os.unlink(scratch)
        except FileNotFoundError:
            pass


def _rotate(path, backups):
    if not backups:
        path.unlink(missing_ok=True)
        return
    for index in range(backups - 1, 0, -1):
        source = path.with_name(f"{path.name}.{index}")
        if source.exists():
            source.replace(path.with_name(f"{path.name}.{index + 1}"))
    path.replace(path.with_name(f"{path.name}.1"))


def append_log(path, data, max_bytes, backups):
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        size = 0
    # Keep each record or chunk together when it fits in a fresh file.
    if size and size + len(data) > max_bytes:
        _rotate(path, backups)
    with path.open("ab") as stream:
        stream.write(data)


def append_output(path, source, max_bytes, backups):
    size = source.seek(0, os.SEEK_END)
    if size == 0:
        with path.open("ab"):
            return
    # Older bytes from this run would be rotated out before the append completes.
    source.seek(max(0, size - max_bytes * (backups + 1)))
    while True:
        chunk = source.read(min(64 * 1024, max_bytes))
        if not chunk:
            return
        append_log(path, chunk, max_bytes, backups)


@contextmanager
def exclusive(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        try:
            if os.name == "nt":
                import msvcrt

                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise Busy(f"runner lock is held: {path.name}") from exc
            raise
        try:
            yield
        finally:
            if os.name == "nt":
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
