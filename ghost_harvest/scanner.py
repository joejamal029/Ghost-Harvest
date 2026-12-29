"""
GhostHarvest v2.1 — Post-copy security scanner.

Scans the DESTINATION directory after robocopy finishes.
This avoids walking the slow/damaged infected source drive twice.

Checks:
  • Magic-byte signatures — flags disguised executables
  • Double-extension tricks — e.g. photo.jpg.exe
  • Extension ↔ magic mismatch — e.g. a .jpg with MZ header
  • ZIP/OLE document allowlisting — warns but does not purge
  • Alternate data streams — flags payloads hidden behind a clean file

Fails closed: anything that cannot be read is reported as ``unscanned``,
never treated as clean.
"""

from __future__ import annotations

import os
import re
import threading
from collections import Counter
from pathlib import Path
from typing import Callable

from .constants import (
    ARCHIVE_DOC_EXTS,
    DANGEROUS_EXTS,
    EXEC_SIGS,
    MAGIC_READ_SIZE,
    PLAIN_TEXT_EXTS,
    ZIP_DOC_EXTS,
    OLE_DOC_EXTS,
    SAFE_SCRIPT_EXTS,
    NATIVE_EXEC_LABELS,
)
from .streams import list_alt_streams

__all__ = ["PostCopyScanner", "is_exec_by_magic", "has_double_extension"]


# Archive signatures, and the extension whose rule applies to numbered volumes
# of a split archive (backup.r00, backup.7z.001).
_ARCHIVE_LABELS = {
    "ZIP Archive (DOCX/JAR/APK)": ".zip",
    "RAR Archive": ".rar",
    "7-Zip Archive": ".7z",
}
_VOLUME_EXT = re.compile(r"\.(r\d\d|\d{3})")


# ── Low-level helpers ──────────────────────────────────────────────────────────

def is_exec_by_magic(path: Path) -> tuple[bool, str]:
    """
    Read the first MAGIC_READ_SIZE bytes of *path* and test against EXEC_SIGS.

    Returns (True, label) on match, (False, "") otherwise.
    Raises OSError if the file cannot be read; the caller must not assume it is clean.
    """
    with open(path, "rb") as f:
        header = f.read(MAGIC_READ_SIZE)
    for offset, sig, label in EXEC_SIGS:
        if header[offset: offset + len(sig)] == sig:
            return True, label
    return False, ""


def has_double_extension(path: Path, blocked_exts_set: set[str]) -> bool:
    """
    Detect double-extension social-engineering tricks.

    Returns True if a file has ≥ 2 suffixes and the final one is in the
    dangerous-extension set  (e.g. `report.pdf.exe`).
    """
    suffixes = path.suffixes  # e.g. ['.pdf', '.exe']
    if len(suffixes) >= 2:
        # removeprefix used correctly — see S2 audit fix
        final_ext = suffixes[-1].lower().removeprefix(".")
        return final_ext in blocked_exts_set
    return False


# ── Public scanner ─────────────────────────────────────────────────────────────

class PostCopyScanner:
    """
    Walk a destination directory and flag suspicious files.

    Each flagged item is a dict::

        {
            "path":   str,          # absolute path in destination
            "ext":    str,          # file extension (or "(none)")
            "reason": str,          # human-readable reason
            "action": "purge"|"warn"|"strip"|"unscanned",
            "streams": list[str],  # "strip" entries only
        }

    *purge* → the file should be deleted from the destination.
    *warn*  → the file has a known-safe container extension; log a
              warning but leave it in place.
    *strip* → the file is kept, but its alternate streams must be removed.
    *unscanned* → the item could not be read, so nothing is known about it.
    """

    def __init__(
        self,
        blocked_exts: set[str],
        skip_dirs: set[str] | None = None,
        zip_doc_exts: set[str] | None = None,
        ole_doc_exts: set[str] | None = None,
        script_doc_exts: set[str] | None = None,
        scan_plain: bool = True,
        allowed_exts: set[str] | None = None,
        archive_exts: set[str] | None = None,
    ) -> None:
        self.blocked_exts = blocked_exts
        self.skip_dirs = {d.casefold() for d in (skip_dirs or set())}
        self.zip_doc_exts = zip_doc_exts or ZIP_DOC_EXTS
        self.ole_doc_exts = ole_doc_exts or OLE_DOC_EXTS
        self.script_doc_exts = script_doc_exts or SAFE_SCRIPT_EXTS
        self.scan_plain = scan_plain
        self.allowed_exts = allowed_exts or set()
        self.archive_exts = ARCHIVE_DOC_EXTS if archive_exts is None else archive_exts

    # ------------------------------------------------------------------ #

    def _is_expected(self, label: str, ext: str) -> bool:
        """True if a file with extension *ext* legitimately carries signature *label*."""
        if label in _ARCHIVE_LABELS and _VOLUME_EXT.fullmatch(ext):
            ext = _ARCHIVE_LABELS[label]
        if label == "ZIP Archive (DOCX/JAR/APK)" and ext in self.zip_doc_exts:
            return True
        if label in ("RAR Archive", "7-Zip Archive") and ext in self.archive_exts:
            return True
        if label == "OLE Compound File (MSI/DOC)" and ext in self.ole_doc_exts:
            return True
        if label == "Script with Shebang (#!)" and ext in self.script_doc_exts:
            return True
        # Extensions the user unblocked. Native code only passes under an extension
        # that is openly executable, so allowing .rar never admits a renamed .exe.
        if ext not in self.allowed_exts:
            return False
        return label not in NATIVE_EXEC_LABELS or f"*{ext}" in DANGEROUS_EXTS

    @staticmethod
    def _unscanned(path: Path, err: OSError, cb: Callable[[str, str], None]) -> dict:
        cb(f"  ⚠  NOT SCANNED: {path.name}  ({err.strerror or err})\n", "bad")
        return {
            "path":   str(path),
            "ext":    path.suffix.lower() or "(none)",
            "reason": f"UNSCANNED — could not be read: {err.strerror or err}",
            "action": "unscanned",
        }

    def _inspect_streams(self, path: Path, cb: Callable[[str, str], None]) -> dict | None:
        """Flag alternate data streams on a file or folder."""
        try:
            streams = list_alt_streams(path)
        except OSError as e:
            return self._unscanned(path, e, cb)
        if not streams:
            return None
        listed = ", ".join(streams)
        cb(f"  ⚠  {path.name}  →  hidden data stream(s): {listed}\n", "magic")
        return {
            "path":    str(path),
            "ext":     path.suffix.lower() or "(none)",
            "reason":  f"ALT_STREAM — hidden data stream(s): {listed}",
            "action":  "strip",
            "streams": streams,
        }

    def _inspect(self, path: Path, cb: Callable[[str, str], None]) -> list[dict]:
        """Run every check on one file. Streams are moot if the file is purged."""
        entry = self._inspect_file(path, cb)
        if entry and entry["action"] != "warn":
            return [entry]
        return [e for e in (entry, self._inspect_streams(path, cb)) if e]

    @staticmethod
    def _report(flagged: list[dict], cb: Callable[[str, str], None]) -> None:
        n = Counter(e["action"] for e in flagged)
        cb(
            f"  Scan done — {n['purge']} to purge · {n['strip']} with hidden streams · "
            f"{n['warn']} warned · {n['unscanned']} not scanned\n",
            "magic",
        )

    def _inspect_file(self, path: Path, cb: Callable[[str, str], None]) -> dict | None:
        """Examine a single file against double-extension and magic byte signatures."""
        fname = path.name
        ext = path.suffix.lower()

        # ── Double extension check (H2) ───────────────────────
        if has_double_extension(path, self.blocked_exts):
            entry = {
                "path":   str(path),
                "ext":    ext or "(none)",
                "reason": f"DOUBLE_EXT — suspicious multi-extension: "
                          f"{''.join(path.suffixes)}",
                "action": "purge",
            }
            cb(
                f"  ⚠  {fname}  →  DOUBLE EXTENSION  "
                f"{''.join(path.suffixes)}\n",
                "magic",
            )
            return entry

        # ── Skip known plain-text files (performance) ─────────
        if not self.scan_plain and ext in PLAIN_TEXT_EXTS:
            return None

        # ── Magic-byte check ──────────────────────────────────
        try:
            hit, label = is_exec_by_magic(path)
        except OSError as e:
            return self._unscanned(path, e, cb)
        if not hit:
            return None

        # Determine action: purge or warn
        action = "purge"
        reason = f"MAGIC_BYTE — {label}"

        if self._is_expected(label, ext):
            action = "warn"
            reason = f"MAGIC_BYTE_WARN — {label} (expected for {ext})"

        entry = {
            "path":   str(path),
            "ext":    ext or "(none)",
            "reason": reason,
            "action": action,
        }

        icon = "⚠" if action == "purge" else "ℹ"
        tag = "magic" if action == "purge" else "dim"
        cb(f"  {icon}  {fname}  [{ext}]  →  {label}"
           f"{'  (warn only)' if action == 'warn' else ''}\n", tag)
        return entry

    def scan_file(
        self,
        file_path: str | Path,
        callback: Callable[[str, str], None] | None = None,
    ) -> list[dict]:
        """Inspect an individual file in the destination for security risks."""
        cb = callback or (lambda _m, _t: None)
        path = Path(file_path)
        cb(f"\n🔬  Post-copy scan: {path.name}\n", "magic")
        if not path.is_file():
            return []

        flagged = self._inspect(path, cb)
        self._report(flagged, cb)
        return flagged

    def scan_directory(
        self,
        directory: str,
        callback: Callable[[str, str], None] | None = None,
        abort_event: threading.Event | None = None,
        ignore: set[str] | None = None,
    ) -> list[dict]:
        """
        Walk *directory* and return a list of flagged items.
        If *directory* points directly to a single file, scans that file.

        *ignore* holds paths that did not come from this migration.
        """
        if Path(directory).is_file():
            return self.scan_file(directory, callback=callback)

        flagged: list[dict] = []
        cb = callback or (lambda _m, _t: None)

        cb(f"\n🔬  Post-copy scan: {directory}\n", "magic")

        def _walk_error(e: OSError) -> None:
            flagged.append(self._unscanned(Path(e.filename or directory), e, cb))

        for root_dir, dirs, files in os.walk(directory, onerror=_walk_error):
            if abort_event and abort_event.is_set():
                cb("  🛑  Scan cancelled by user.\n", "warn")
                break
            # Skip bloat / system dirs even inside destination (case-folded comparison)
            dirs[:] = [d for d in dirs if d.casefold() not in self.skip_dirs]

            folder_entry = self._inspect_streams(Path(root_dir), cb)
            if folder_entry:
                flagged.append(folder_entry)

            for fname in files:
                if abort_event and abort_event.is_set():
                    break
                # No exemption by name: GhostHarvest's own log is plain text and
                # passes, while malware could borrow any name exempted here.
                path = Path(root_dir) / fname
                if ignore and str(path) in ignore:
                    continue
                flagged.extend(self._inspect(path, cb))

        self._report(flagged, cb)
        return flagged
