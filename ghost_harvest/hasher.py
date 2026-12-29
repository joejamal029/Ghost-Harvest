"""
GhostHarvest v2.1 — Parallelised SHA-256 verification.

After robocopy copies files, this module walks the destination and
verifies each file's SHA-256 hash against its source counterpart
using a ThreadPoolExecutor for I/O-bound parallelism.
"""

from __future__ import annotations

import os
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable, Iterable

from .constants import BLOAT_DIRS, DANGEROUS_EXTS, LOG_FILENAME
from .utils import is_file_path, is_link, matches_dir_pattern, sha256

__all__ = ["ParallelHashVerifier"]


class ParallelHashVerifier:
    """
    Verify SHA-256 hashes of copied files against their source originals.

    Uses a thread pool whose size matches the robocopy MT thread count
    to keep I/O throughput high without exhausting file handles.
    """

    def __init__(self, max_workers: int = 16) -> None:
        self.max_workers = max(1, min(max_workers, 64))

    # ------------------------------------------------------------------ #

    def verify(
        self,
        src: str,
        dest: str,
        callback: Callable[[str, str], None] | None = None,
        abort_event: threading.Event | None = None,
        *,
        blocked_exts: set[str] | None = None,
        skip_dirs: Iterable[str] | None = None,
        removed: set[str] | None = None,
    ) -> tuple[int, int, int]:
        """
        Walk *dest*, hash each file, compare against *src*, and discover missing source transfers.
        Supports verifying individual files or complete directory hierarchies.
        Returns ``(ok, fail, missing_from_dest)`` counts.

        *blocked_exts* and *skip_dirs* must match what robocopy was told to exclude,
        and *removed* holds destination paths the scanner deleted. Files covered by
        any of them are absent on purpose and are not counted as missing.
        """
        cb = callback or (lambda _m, _t: None)
        removed = removed or set()
        if blocked_exts is None:
            blocked_exts = {e.removeprefix("*.").lower() for e in DANGEROUS_EXTS}
        skip_patterns = list(BLOAT_DIRS if skip_dirs is None else skip_dirs)

        if is_file_path(src):
            src_file = Path(src)
            cb(f"\n🔑  SHA-256 verify: {src_file.name}\n", "info")
            if Path(dest).is_dir():
                dst_file = Path(dest) / src_file.name
            else:
                dst_file = Path(dest)

            if str(dst_file) in removed:
                cb("  Removed by the security scan; nothing to verify.\n", "dim")
                return 0, 0, 0

            if not dst_file.exists():
                cb(f"  ❌  MISSING AT DESTINATION: {src_file.name}\n", "bad")
                return 0, 0, 1

            h_src = sha256(src_file)
            h_dst = sha256(dst_file)
            if h_src and h_dst and h_src == h_dst:
                cb(f"  OK   {src_file.name}\n", "good")
                return 1, 0, 0
            else:
                cb(f"  FAIL {src_file.name}  (SHA-256 MISMATCH)\n", "bad")
                return 0, 1, 0

        cb(f"\n🔑  SHA-256 verify: {Path(dest).name}\n", "info")

        pairs: list[tuple[Path, Path]] = []
        destination_only = 0

        # Pass 1: Walk destination for integrity matching
        for root_dir, _dirs, files in os.walk(dest):
            for fname in files:
                if abort_event and abort_event.is_set():
                    cb("  🛑  Verification cancelled by user.\n", "warn")
                    return 0, 0, 0
                dst_path = Path(root_dir) / fname
                if dst_path == Path(dest) / LOG_FILENAME:
                    continue
                try:
                    rel = dst_path.relative_to(dest)
                    src_path = Path(src) / rel
                except ValueError:
                    destination_only += 1
                    continue
                if not src_path.exists():
                    destination_only += 1
                    continue
                pairs.append((src_path, dst_path))

        # Pass 2: Walk source to identify completely dropped transfers
        missing_from_dest = 0
        unlisted = 0

        def _walk_error(e: OSError) -> None:
            nonlocal unlisted
            unlisted += 1
            cb(f"  ❌  CANNOT CHECK SOURCE FOLDER: {e.filename}  ({e.strerror or e})\n", "bad")

        for root_dir, dirs, files in os.walk(src, onerror=_walk_error):
            if abort_event and abort_event.is_set():
                break
            dirs[:] = [
                d for d in dirs
                if not matches_dir_pattern(Path(root_dir) / d, skip_patterns)
                and not is_link(Path(root_dir) / d)
            ]
            for fname in files:
                ext = Path(fname).suffix.lower().removeprefix(".")
                src_file_path = Path(root_dir) / fname
                if ext in blocked_exts or src_file_path == Path(src) / LOG_FILENAME:
                    continue
                try:
                    rel = src_file_path.relative_to(src)
                    dst_file_path = Path(dest) / rel
                    if str(dst_file_path) in removed or is_link(src_file_path):
                        continue
                    if not dst_file_path.exists():
                        missing_from_dest += 1
                        cb(f"  ❌  MISSING AT DESTINATION: {rel}\n", "bad")
                except ValueError:
                    continue

        if not pairs and missing_from_dest == 0 and unlisted == 0:
            cb("  No files to verify.\n", "dim")
            return 0, 0, missing_from_dest

        # Parallel hashing
        ok = 0
        fail = 0

        def _check(src_p: Path, dst_p: Path) -> tuple[str, str, str]:
            return dst_p.name, sha256(src_p), sha256(dst_p)

        with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
            futures = {
                pool.submit(_check, sp, dp): (sp, dp)
                for sp, dp in pairs
            }
            for future in as_completed(futures):
                if abort_event and abort_event.is_set():
                    for f in futures:
                        f.cancel()
                    cb("  🛑  Verification cancelled by user.\n", "warn")
                    break
                sp, dp = futures[future]
                try:
                    name, sh, dh = future.result()
                    rel_display = str(dp.relative_to(dest))
                except Exception:
                    fail += 1
                    continue

                if not sh and not dh:
                    cb(f"  ⚠  Cannot hash both source and destination: {rel_display}\n", "warn")
                    fail += 1
                    continue

                if not sh or not dh:
                    fail += 1
                    cb(f"  ⚠  Could not hash: {rel_display}\n", "warn")
                    continue

                if sh == dh:
                    ok += 1
                else:
                    fail += 1
                    cb(f"  ❌  MISMATCH: {rel_display}\n", "bad")

        tag = "good" if (fail == 0 and missing_from_dest == 0 and unlisted == 0) else "bad"
        total_hashed = ok + fail
        cb(
            f"  {total_hashed:,} files hashed → {ok:,} OK · {fail} mismatched · "
            f"{missing_from_dest} missing from destination · {destination_only} destination-only\n",
            tag,
        )
        return ok, fail + unlisted, missing_from_dest
