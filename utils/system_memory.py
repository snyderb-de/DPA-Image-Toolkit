"""How much physical memory this PC can give a job right now.

Read from the operating system directly, so the EXE needs no extra package.
An answer of None means "could not tell", and callers treat that as no
warning: a job is never refused or nagged on a guess.
"""

from __future__ import annotations

import ctypes
import os
import sys
from typing import Optional


class _MemoryStatusEx(ctypes.Structure):
    """MEMORYSTATUSEX, as GlobalMemoryStatusEx fills it in."""

    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def _windows_available_bytes() -> Optional[int]:
    status = _MemoryStatusEx()
    status.dwLength = ctypes.sizeof(_MemoryStatusEx)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    return int(status.ullAvailPhys)


def _posix_available_bytes() -> Optional[int]:
    # Linux reports free pages this way. macOS does not offer the name at all,
    # which os.sysconf answers with ValueError; the caller turns that into None.
    return int(os.sysconf("SC_AVPHYS_PAGES")) * int(os.sysconf("SC_PAGE_SIZE"))


def available_memory_bytes() -> Optional[int]:
    """Return free physical memory in bytes, or None when it cannot be read."""
    try:
        if sys.platform.startswith("win"):
            available = _windows_available_bytes()
        else:
            available = _posix_available_bytes()
    except Exception:
        return None
    if available is None or available <= 0:
        return None
    return available
