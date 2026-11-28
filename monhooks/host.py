"""Read elapsed time since host startup and, where available, interactive logon."""

import os
import time


def boot_age():
    try:
        if os.name == "nt":
            import ctypes

            ticks = ctypes.WinDLL("kernel32").GetTickCount64
            ticks.restype = ctypes.c_ulonglong
            return ticks() / 1000
        if hasattr(time, "CLOCK_BOOTTIME"):
            return time.clock_gettime(time.CLOCK_BOOTTIME)
    except (OSError, AttributeError):
        pass
    return None


def login_age():
    if os.name != "nt":
        return None
    try:
        return _windows_logon_age()
    except (OSError, AttributeError, ValueError):
        return None


def _windows_logon_age():
    import ctypes as c
    from ctypes import wintypes as w

    class Luid(c.Structure):
        _fields_ = [("low", w.DWORD), ("high", w.LONG)]

    class UnicodeString(c.Structure):
        _fields_ = [("length", w.USHORT), ("max_length", w.USHORT), ("buffer", w.LPWSTR)]

    class Session(c.Structure):
        _fields_ = [
            ("size", w.ULONG), ("id", Luid), ("user", UnicodeString), ("domain", UnicodeString),
            ("authentication", UnicodeString), ("type", w.ULONG), ("session", w.ULONG),
            ("sid", c.c_void_p), ("logon_time", c.c_longlong),
        ]

    kernel = c.WinDLL("kernel32")
    security = c.WinDLL("advapi32")
    lsa = c.WinDLL("secur32")
    kernel.GetCurrentProcess.restype = w.HANDLE
    kernel.CloseHandle.argtypes = [w.HANDLE]
    security.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, c.POINTER(w.HANDLE)]
    security.GetTokenInformation.argtypes = [w.HANDLE, c.c_int, c.c_void_p, w.DWORD, c.POINTER(w.DWORD)]
    lsa.LsaGetLogonSessionData.argtypes = [c.POINTER(Luid), c.POINTER(c.POINTER(Session))]
    lsa.LsaFreeReturnBuffer.argtypes = [c.c_void_p]
    token = w.HANDLE()
    if not security.OpenProcessToken(kernel.GetCurrentProcess(), 0x0008, c.byref(token)):
        return None
    try:
        length = w.DWORD()
        security.GetTokenInformation(token, 10, None, 0, c.byref(length))  # TokenStatistics
        if length.value < 2 * c.sizeof(Luid):
            return None
        data = c.create_string_buffer(length.value)
        if not security.GetTokenInformation(token, 10, data, length, c.byref(length)):
            return None
        auth_id = Luid.from_buffer_copy(data, c.sizeof(Luid))
    finally:
        kernel.CloseHandle(token)
    session = c.POINTER(Session)()
    if lsa.LsaGetLogonSessionData(c.byref(auth_id), c.byref(session)) != 0 or not session:
        return None
    try:
        info = session.contents
        if info.size < c.sizeof(Session) or info.type not in (2, 7, 10, 11, 12, 13):
            return None
        if info.logon_time <= 0:
            return None
        # The system reports 100-nanosecond units since January 1601.
        age = time.time() - (info.logon_time / 10_000_000 - 11_644_473_600)
        return age if age >= 0 else None
    finally:
        lsa.LsaFreeReturnBuffer(session)
