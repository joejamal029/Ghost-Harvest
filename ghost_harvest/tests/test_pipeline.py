"""
End-to-end tests: real robocopy, real files, the real pipeline.

Each test builds a throwaway source and destination, runs a migration, and
checks what is left on disk and what the user is told. The "malware" is a
harmless text payload that starts with the bytes ``MZ``.

Run from the repository root:  python -X utf8 -m unittest
From an administrator terminal, the same tests also use /ZB backup mode.
"""

from __future__ import annotations

import msvcrt
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ghost_harvest import app as app_module
from ghost_harvest.command import build_args, split_exclusions
from ghost_harvest.rules import RulesConfig
from ghost_harvest.utils import force_delete, is_admin

FAKE_EXE = b"MZ\x90\x00 harmless test payload"
FAKE_RAR = b"Rar!\x1a\x07\x00 harmless test payload"
FAKE_7Z = b"7z\xbc\xaf\x27\x1c harmless test payload"

DONE = "Migration complete"
PROBLEM = "Done with errors"


def fast_build_args(*args, **kwargs) -> list[str]:
    """The real command, minus the 5-second wait between retries."""
    return ["/W:0" if a == "/W:5" else a for a in build_args(*args, **kwargs)]


class LockedFile:
    """
    Lock a file's contents so that every other reader gets an error.

    A byte-range lock, because opening without sharing does not stop /ZB.
    """

    def __init__(self, path: Path) -> None:
        self.path = path

    def __enter__(self) -> None:
        self.file = open(self.path, "rb+")
        msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1024)

    def __exit__(self, *_exc: object) -> None:
        self.file.seek(0)
        msvcrt.locking(self.file.fileno(), msvcrt.LK_UNLCK, 1024)
        self.file.close()


@unittest.skipUnless(sys.platform == "win32", "needs robocopy and NTFS")
class PipelineTest(unittest.TestCase):
    app: app_module.GhostHarvest

    @classmethod
    def setUpClass(cls) -> None:
        # Building the window takes seconds, so all tests share one (reset in setUp).
        appdata = tempfile.TemporaryDirectory()
        cls.addClassCleanup(appdata.cleanup)
        with mock.patch.dict(os.environ, {"APPDATA": appdata.name}):
            cls.app = app_module.GhostHarvest()
        cls.app.withdraw()
        cls.addClassCleanup(cls.app.destroy)

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.box = Path(tmp.name).resolve()
        self.src = self.box / "drive" / "Docs"
        self.out = self.box / "clean"
        self.dst = self.out / "Docs"
        self.src.mkdir(parents=True)

        patcher = mock.patch.object(app_module, "build_args", fast_build_args)
        patcher.start()
        self.addCleanup(patcher.stop)

        self.app.queue = []
        self.app.abort_event.clear()
        self.app.status_lbl.config(text="")
        self.app.log.config(state="normal")
        self.app.log.delete("1.0", "end")

    # ── helpers ───────────────────────────────────────────────────────

    def migrate(self, *queue: Path, **overrides) -> str:
        """Run a migration to completion and return the final status text."""
        settings = {
            "queue": [str(q) for q in queue or (self.src,)], "dest": str(self.out),
            "threads": 4, "restartable": is_admin(), "dry_run": False, "block_exts": True,
            "skip_bloat": True, "custom_xd": "", "save_log": True, "magic_scan": True,
            "scan_plain": True, "hash_verify": True, "rules": RulesConfig(),
        }
        settings.update(overrides)
        if not settings["dry_run"]:
            self.out.mkdir(exist_ok=True)
        self.app._run_pipeline(settings)
        return self.flush()

    def flush(self) -> str:
        for _ in range(3):
            self.app.update()
        return self.app.status_lbl.cget("text")

    def log(self) -> str:
        return self.app.log.get("1.0", "end")

    def manifest(self) -> str:
        return (self.out / "_BLOCKED.txt").read_text(encoding="utf-8")

    # ── flagged files really leave the destination ────────────────────

    def test_clean_file_is_copied_and_verified(self) -> None:
        (self.src / "notes.txt").write_text("hello")
        self.assertIn(DONE, self.migrate())
        self.assertEqual((self.dst / "notes.txt").read_text(), "hello")
        self.assertIn("SHA-256 verified OK      :  1", self.log())

    def test_disguised_executable_is_purged(self) -> None:
        (self.src / "holiday.jpg").write_bytes(FAKE_EXE)
        self.assertIn(DONE, self.migrate())
        self.assertFalse((self.dst / "holiday.jpg").exists())
        self.assertIn("[PURGE]", self.manifest())
        self.assertNotIn("MISSING", self.log())

    def test_read_only_executable_is_purged(self) -> None:
        payload = self.src / "holiday.jpg"
        payload.write_bytes(FAKE_EXE)
        os.chmod(payload, stat.S_IREAD)
        self.addCleanup(os.chmod, payload, stat.S_IWRITE)
        self.migrate()
        self.assertFalse((self.dst / "holiday.jpg").exists())

    def test_tool_file_names_are_not_exempt_from_scanning(self) -> None:
        (self.src / "_GhostHarvest_evil.jpg").write_bytes(FAKE_EXE)
        (self.src / "_BLOCKED.txt").write_bytes(FAKE_EXE)
        self.migrate()
        self.assertEqual([p.name for p in self.dst.iterdir()], ["_GhostHarvest_log.txt"])

    def test_scan_still_runs_when_one_file_cannot_be_copied(self) -> None:
        (self.src / "holiday.jpg").write_bytes(FAKE_EXE)
        (self.src / "damaged.txt").write_text("x")
        with LockedFile(self.src / "damaged.txt"):
            status = self.migrate()
        self.assertFalse((self.dst / "holiday.jpg").exists())
        self.assertIn(PROBLEM, status)

    def test_hidden_streams_are_removed_and_the_file_is_kept(self) -> None:
        note = self.src / "notes.txt"
        note.write_text("hello")
        Path(f"{note}:payload.exe").write_bytes(FAKE_EXE)
        Path(f"{note}:Zone.Identifier").write_text("[ZoneTransfer]\nZoneId=3")
        folder = self.src / "sub"
        folder.mkdir()
        Path(f"{folder}:payload.exe").write_bytes(FAKE_EXE)

        self.assertIn(DONE, self.migrate())
        copy = self.dst / "notes.txt"
        self.assertEqual(copy.read_text(), "hello")
        for hidden in (f"{copy}:payload.exe", f"{self.dst / 'sub'}:payload.exe"):
            with self.assertRaises(OSError):
                open(hidden, "rb")
        self.assertIn("ZoneId=3", Path(f"{copy}:Zone.Identifier").read_text())

    @unittest.skipUnless(is_admin(), "backup mode needs administrator rights")
    def test_backup_mode_recovers_protected_files(self) -> None:
        def icacls(path: Path, *args: str) -> None:
            subprocess.run(["icacls", str(path), *args], check=True, capture_output=True)

        denied, foreign = self.src / "denied.txt", self.src / "old profile"
        denied.write_text("protected")
        foreign.mkdir()
        (foreign / "diary.txt").write_text("dear diary")
        (foreign / "holiday.jpg").write_bytes(FAKE_EXE)
        icacls(denied, "/deny", "*S-1-1-0:(RD)")
        for path in (foreign / "diary.txt", foreign / "holiday.jpg", foreign):  # only LOCAL SERVICE has access
            icacls(path, "/inheritance:r", "/grant", "*S-1-5-19:(F)")
            self.addCleanup(icacls, path, "/reset")  # runs in reverse: folder first
        self.addCleanup(icacls, denied, "/reset")

        self.assertIn(DONE, self.migrate(), self.log())
        self.assertEqual((self.dst / "denied.txt").read_text(), "protected")
        self.assertEqual((self.dst / "old profile" / "diary.txt").read_text(), "dear diary")
        self.assertFalse((self.dst / "old profile" / "holiday.jpg").exists())
        self.assertIn("SHA-256 verified OK      :  2", self.log())

    # ── success is only reported when it is true ──────────────────────

    def test_unreadable_file_is_reported_not_assumed_clean(self) -> None:
        (self.src / "photo.jpg").write_bytes(FAKE_EXE)
        self.migrate(magic_scan=False, hash_verify=False)
        with LockedFile(self.dst / "photo.jpg"):
            status = self.migrate(hash_verify=False)
        self.assertIn(PROBLEM, status)
        self.assertIn("UNSCANNED", self.manifest())

    def test_failed_purge_is_reported(self) -> None:
        (self.src / "holiday.jpg").write_bytes(FAKE_EXE)
        with mock.patch.object(app_module, "force_delete", side_effect=PermissionError(13, "denied")):
            self.assertIn(PROBLEM, self.migrate())
        self.assertIn("[FAILED]", self.manifest())

    def test_missing_file_is_reported(self) -> None:
        (self.src / "damaged.txt").write_text("x")
        with LockedFile(self.src / "damaged.txt"):
            self.assertIn(PROBLEM, self.migrate())
        self.assertIn("Missing from destination :  1", self.log())

    def test_unexpected_error_unlocks_the_window(self) -> None:
        self.app.running = True
        with mock.patch.object(self.app, "_pipeline", side_effect=RuntimeError("boom")):
            self.app._run_pipeline({"restartable": False})
        self.assertIn("failed", self.flush())
        self.assertFalse(self.app.running)

    # ── the user's own files and rules are respected ──────────────────

    def test_existing_destination_files_are_left_alone(self) -> None:
        self.dst.mkdir(parents=True)
        (self.dst / "my_tool.exe").write_bytes(FAKE_EXE)
        (self.src / "notes.txt").write_text("x")
        self.migrate()
        self.assertTrue((self.dst / "my_tool.exe").exists())

    def test_second_run_keeps_the_first_manifest(self) -> None:
        for name in ("one.jpg", "two.jpg"):
            (self.src / name).write_bytes(FAKE_EXE)
            self.migrate()
            (self.src / name).unlink()
        self.assertIn("one.jpg", self.manifest())
        self.assertIn("two.jpg", self.manifest())

    def test_same_named_sources_are_refused(self) -> None:
        twin = self.box / "other_drive" / "Docs"
        twin.mkdir(parents=True)
        self.app.queue = [str(self.src), str(twin)]
        self.app.dest_var.set(str(self.out))
        with mock.patch.object(app_module.messagebox, "askyesno", return_value=True) as confirm:
            self.app._start()
        confirm.assert_not_called()
        self.assertIn("Name clash", self.flush())

    def test_unblocked_extensions_survive_the_scan(self) -> None:
        (self.src / "tool.exe").write_bytes(FAKE_EXE)
        (self.src / "photos.rar").write_bytes(FAKE_RAR)
        self.migrate(rules=RulesConfig(allowed_exts={".exe", ".rar"}))
        self.assertTrue((self.dst / "tool.exe").exists())
        self.assertTrue((self.dst / "photos.rar").exists())

    def test_archives_and_split_volumes_are_kept_by_default(self) -> None:
        archives = {"a.rar": FAKE_RAR, "a.r00": FAKE_RAR, "b.7z": FAKE_7Z, "b.7z.001": FAKE_7Z}
        for name, content in archives.items():
            (self.src / name).write_bytes(content)
        self.assertIn(DONE, self.migrate())
        for name in archives:
            self.assertTrue((self.dst / name).exists(), name)
        self.assertEqual(self.manifest().count("[WARN]"), len(archives))

    def test_disguised_files_are_purged_whatever_the_archive_rule(self) -> None:
        (self.src / "photos.rar").write_bytes(FAKE_EXE)
        (self.src / "holiday.jpg").write_bytes(FAKE_RAR)
        for rules in (RulesConfig(), RulesConfig(allowed_exts={".rar"})):
            self.migrate(rules=rules)
            self.assertFalse((self.dst / "photos.rar").exists())
            self.assertFalse((self.dst / "holiday.jpg").exists())

    def test_archives_can_be_blocked_from_the_main_window(self) -> None:
        (self.src / "a.rar").write_bytes(FAKE_RAR)
        (self.src / "a.r00").write_bytes(FAKE_RAR)
        self.addCleanup(self.app._on_rules_applied, RulesConfig())
        self.app.keep_archives.set(False)
        self.app._on_archives_toggled()
        self.assertIn("compressed archives", self.app.rules_badge_lbl.cget("text"))
        self.migrate(rules=self.app.rules)
        self.assertFalse((self.dst / "a.rar").exists())
        self.assertFalse((self.dst / "a.r00").exists())

    def test_custom_blocked_extension_is_not_called_missing(self) -> None:
        (self.src / "disk.iso").write_text("x")
        self.assertIn(DONE, self.migrate(rules=RulesConfig(extra_blocked_exts={".iso"})))
        self.assertNotIn("MISSING", self.log())

    def test_blocked_single_file_is_recorded(self) -> None:
        (self.src / "setup.exe").write_bytes(FAKE_EXE)
        self.migrate(self.src / "setup.exe")
        self.assertFalse((self.out / "setup.exe").exists())
        self.assertIn("[BLOCKED]", self.manifest())

    def test_folder_exclusions_accept_full_paths_and_spaces(self) -> None:
        for name in ("by path", "by name", "kept"):
            (self.src / name).mkdir()
            (self.src / name / "f.txt").write_text("x")
        status = self.migrate(custom_xd=f'"{self.src / "by path"}" "by name"')
        self.assertIn(DONE, status)
        self.assertEqual([p.name for p in self.dst.iterdir() if p.is_dir()], ["kept"])

    # ── dry run and pre-flight ────────────────────────────────────────

    def test_dry_run_writes_nothing(self) -> None:
        (self.src / "notes.txt").write_text("x")
        self.assertIn("Dry run complete", self.migrate(dry_run=True))
        self.assertFalse(self.out.exists())

    def test_preflight_totals_are_exact(self) -> None:
        (self.src / "a.txt").write_bytes(b"x" * 1500)
        (self.src / "b.txt").write_bytes(b"x" * 500)
        (self.src / "setup.exe").write_bytes(b"x" * 9000)
        self.app._thread_preflight({
            "queue": [str(self.src)], "dest": str(self.out), "threads": 4,
            "restartable": False, "dry_run": True, "block_exts": True,
            "skip_bloat": True, "custom_xd": "", "save_log": True,
        })
        self.assertIn("2 files to copy · 2.0 KB", self.flush())


class ForceDeleteTest(unittest.TestCase):
    def test_file_already_removed_by_antivirus_is_not_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            force_delete(Path(tmp) / "gone.jpg")


class CommandTest(unittest.TestCase):
    def test_progress_display_is_off(self) -> None:
        # Guards test_backup_mode_recovers_protected_files when run without admin rights.
        self.assertIn("/NP", build_args(r"E:\Docs", r"C:\Clean"))


class ExclusionParsingTest(unittest.TestCase):
    def test_backslashes_and_quotes(self) -> None:
        self.assertEqual(split_exclusions(r'Temp "My Old Files" E:\Old\Temp'),
                         ["Temp", "My Old Files", r"E:\Old\Temp"])

    def test_unclosed_quote_is_an_error(self) -> None:
        with self.assertRaises(ValueError):
            split_exclusions('"My Folder')


if __name__ == "__main__":
    unittest.main()
