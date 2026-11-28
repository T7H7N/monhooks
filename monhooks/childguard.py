"""Start a command only after its launcher has set up containment."""

import os
import signal
import subprocess
import sys


def main():
    # The monitor keeps the pipe open while it owns this run.
    if sys.stdin.buffer.read(1) != b"+":
        return 125
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if sys.argv[1] == "below_normal":
        flags |= getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
    try:
        child = subprocess.Popen(sys.argv[2:], stdin=subprocess.DEVNULL, creationflags=flags,
                                 start_new_session=os.name != "nt")
    except OSError as exc:
        print(f"could not launch: {exc}", file=sys.stderr)
        return 127
    if os.name == "nt":
        return child.wait()

    import select

    try:
        while child.poll() is None:
            if select.select([sys.stdin], [], [], 0.05)[0]:
                # On abrupt monitor exit the pipe closes, even for a blocked child.
                return 125
    finally:
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        child.wait()
    if child.returncode < 0:
        # Preserve subprocess's ordinary negative signal return codes.
        signum = -child.returncode
        if signum not in (signal.SIGKILL, signal.SIGSTOP):
            signal.signal(signum, signal.SIG_DFL)
        os.kill(os.getpid(), signum)
    return child.returncode


if __name__ == "__main__":
    raise SystemExit(main())
