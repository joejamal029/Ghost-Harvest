"""
GhostHarvest v2.1 — NTFS alternate data stream (ADS) detection and removal.

Robocopy copies alternate streams along with file data, so a payload hidden in
``notes.txt:payload.exe`` reaches the destination unless it is removed there.
(``/COPY:DATX`` would skip streams, but robocopy ignores ``X`` under ``/ZB``.)
"""

from __future__ import annotations

import ctypes
import os
import stat
import sys
from pathlib import Path

__all__ = ["list_alt_streams", "remove_alt_streams"]

# Mark-of-the-Web. Kept because it makes Windows warn before opening the file.
_KEEP = {"zone.identifier"}

_ERROR_INVALID_FUNCTION = 1
_ERROR_HANDLE_EOF = 38
_ERROR_NOT_SUPPORTED = 50
_ERROR_INVALID_PARAMETER = 87
# "No streams" or "this filesystem has no streams" (FAT32 / exFAT).
_NO_STREAMS = {
    _ERROR_INVALID_FUNCTION,
    _ERROR_HANDLE_EOF,
    _ERROR_NOT_SUPPORTED,
    _ERROR_INVALID_PARAMETER,
}


class _FindStreamData(ctypes.Structure):
    _fields_ = [("size", ctypes.c_longlong), ("name", ctypes.c_wchar * 296)]


def list_alt_streams(path: Path) -> list[str]:
    """
    Return the names of alternate streams on *path*, excluding Mark-of-the-Web.

    Raises OSError if the streams cannot be enumerated.
    """
    if sys.platform != "win32":
        return []

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.FindFirstStreamW.restype = ctypes.c_void_p
    k32.FindFirstStreamW.argtypes = [
        ctypes.c_wchar_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32,
    ]
    k32.FindNextStreamW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    k32.FindClose.argtypes = [ctypes.c_void_p]

    data = _FindStreamData()
    handle = k32.FindFirstStreamW(str(path), 0, ctypes.byref(data), 0)
    if handle is None or handle == ctypes.c_void_p(-1).value:
        err = ctypes.get_last_error()
        if err in _NO_STREAMS:
            return []
        raise ctypes.WinError(err)

    names: list[str] = []
    try:
        while True:
            # Reported as ":name:$DATA"; the main stream is "::$DATA".
            name = data.name.split(":")[1]
            if name and name.lower() not in _KEEP:
                names.append(name)
            if not k32.FindNextStreamW(handle, ctypes.byref(data)):
                err = ctypes.get_last_error()
                if err != _ERROR_HANDLE_EOF:
                    raise ctypes.WinError(err)
                return names
    finally:
        k32.FindClose(handle)


def remove_alt_streams(path: Path, names: list[str]) -> None:
    """Delete the named streams, leaving the main content and attributes intact."""
    mode = os.stat(path).st_mode
    read_only = not mode & stat.S_IWRITE
    if read_only:
        os.chmod(path, stat.S_IWRITE)
    try:
        for name in names:
            os.remove(f"{path}:{name}")
    finally:
        if read_only:
            os.chmod(path, stat.S_IREAD)
