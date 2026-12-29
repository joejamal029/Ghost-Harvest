"""
GhostHarvest v2.1 — Utility functions.

Admin elevation, hashing, size formatting.
"""

from __future__ import annotations

import ctypes
import fnmatch
import hashlib
import os
import re
import stat
import sys
from ctypes import wintypes
from pathlib import Path
from typing import BinaryIO, Iterable

__all__ = [
    "is_admin", "elevate", "sha256", "format_size", "strip_ansi", "is_file_path",
    "enable_backup_privilege", "force_delete", "is_link", "matches_dir_pattern",
]


def is_admin() -> bool:
    """Return True if the current process has Administrator privileges."""
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except AttributeError:
        # Not on Windows — assume no admin required
        return True
    except OSError:
        return False


def elevate() -> None:
    """
    Re-launch the current script with UAC elevation ('Run as Administrator').

    Security: Only the script path is passed — no additional arguments.
    This prevents argument-injection attacks via crafted sys.argv values
    that could execute arbitrary commands as Administrator.
    """
    if sys.platform != "win32":
        print("Elevation requested but not on Windows. Run as administrator manually.")
        sys.exit(1)

    script = str(Path(sys.argv[0]).resolve())
    result = ctypes.windll.shell32.ShellExecuteW(
        None,                    # parent window handle
        "runas",                 # verb — request elevation
        sys.executable,          # program — python.exe / pythonw.exe
        f'"{script}"',           # parameters — properly quoted script path
        None,                    # working directory
        1,                       # show-window flag (SW_SHOWNORMAL)
    )
    if result <= 32:
        ctypes.windll.user32.MessageBoxW(
            None,
            "Administrator privileges are required to run this application.\n\nThe operation was cancelled or failed to elevate.",
            "Elevation Required",
            0x10 | 0x0  # MB_ICONERROR | MB_OK
        )
        sys.exit(1)
    sys.exit(0)


class _TokenPrivileges(ctypes.Structure):
    _pack_ = 4
    _fields_ = [("count", wintypes.DWORD), ("luid", ctypes.c_longlong), ("attributes", wintypes.DWORD)]


def enable_backup_privilege() -> bool:
    """
    Let this process read files and folders whose permissions forbid it.

    Robocopy does the same for itself under /ZB. Without it, protected source
    files could be copied but not verified. Returns False if not elevated.
    """
    if sys.platform != "win32":
        return False
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p]
    adv.AdjustTokenPrivileges.argtypes = [
        wintypes.HANDLE, wintypes.BOOL, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p,
    ]
    token = wintypes.HANDLE()
    if not adv.OpenProcessToken(k32.GetCurrentProcess(), 0x0020 | 0x0008, ctypes.byref(token)):  # ADJUST | QUERY
        return False
    try:
        luid = ctypes.c_longlong()
        if not adv.LookupPrivilegeValueW(None, "SeBackupPrivilege", ctypes.byref(luid)):
            return False
        wanted = _TokenPrivileges(1, luid.value, 0x0002)  # SE_PRIVILEGE_ENABLED
        adv.AdjustTokenPrivileges(token, False, ctypes.byref(wanted), 0, None, None)
        return ctypes.get_last_error() == 0  # the call itself succeeds even if nothing was granted
    finally:
        k32.CloseHandle(token)


def _open_protected(path: Path) -> BinaryIO:
    """Open a file for reading through the backup privilege. Raises OSError if that fails too."""
    import msvcrt

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = ctypes.c_void_p
    handle = k32.CreateFileW(
        str(path), 0x80000000, 0x7, None, 3, 0x02000000, None,  # GENERIC_READ, OPEN_EXISTING, BACKUP_SEMANTICS
    )
    if handle is None or handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    return os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY), "rb")


def _open_source(path: Path) -> BinaryIO:
    try:
        return open(path, "rb")
    except PermissionError:
        if sys.platform != "win32":
            raise
        return _open_protected(path)


def sha256(path: Path, chunk: int = 1 << 20) -> str:
    """
    Compute SHA-256 hex digest of a file.

    Returns empty string on any I/O error (logged by the caller).
    Uses 1 MiB chunks to keep memory pressure low on large files.
    """
    h = hashlib.sha256()
    try:
        with _open_source(path) as f:
            while True:
                block = f.read(chunk)
                if not block:
                    break
                h.update(block)
        return h.hexdigest()
    except (OSError, PermissionError):
        # Caller decides how to surface this
        return ""


def force_delete(path: Path) -> None:
    """
    Delete a file even if it is marked read-only.

    Robocopy preserves the read-only attribute, and Windows refuses to delete
    such files, so a plain unlink() would leave flagged files in place. A file
    that is already gone (antivirus often gets there first) counts as deleted.
    """
    try:
        os.chmod(path, stat.S_IWRITE)
        path.unlink()
    except FileNotFoundError:
        pass


def is_link(path: Path) -> bool:
    """True for symlinks and NTFS junctions, which robocopy skips under /XJ."""
    try:
        tag = getattr(os.lstat(path), "st_reparse_tag", 0)
    except OSError:
        return False
    return tag in (stat.IO_REPARSE_TAG_SYMLINK, stat.IO_REPARSE_TAG_MOUNT_POINT)


def matches_dir_pattern(path: Path, patterns: Iterable[str]) -> bool:
    """Mirror robocopy /XD: match on folder name (wildcards allowed) or full path."""
    name, full = path.name.casefold(), os.path.normcase(path)
    return any(
        fnmatch.fnmatchcase(name, p.casefold()) or full == os.path.normcase(os.path.normpath(p))
        for p in patterns
    )


def format_size(b: int) -> str:
    """Human-readable file size string."""
    if b >= 1024 ** 3:
        return f"{b / 1024 ** 3:.2f} GB"
    if b >= 1024 ** 2:
        return f"{b / 1024 ** 2:.1f} MB"
    if b >= 1024:
        return f"{b / 1024:.1f} KB"
    return f"{b:,} B"


_ANSI_RE = re.compile(r'\x1b\[[0-9;]*[mK]')


def strip_ansi(text: str) -> str:
    """Strip ANSI escape sequences from a string."""
    return _ANSI_RE.sub('', text)


def is_file_path(path: str | Path) -> bool:
    """
    Determine if a path represents an individual file rather than a directory.

    Checks filesystem if the path exists; otherwise infers based on extension
    and trailing slashes.
    """
    p = Path(path)
    try:
        if p.is_file():
            return True
        if p.is_dir():
            return False
    except (OSError, PermissionError):
        pass

    s = str(path).strip()
    if s.endswith(("\\", "/")):
        return False
    return bool(p.suffix)
