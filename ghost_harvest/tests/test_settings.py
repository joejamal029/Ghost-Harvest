"""
Tests for the keep/block rules and the dialog that edits them.

Run from the repository root:  python -X utf8 -m unittest
"""

from __future__ import annotations

import os
import tempfile
import tkinter as tk
import unittest
from collections import Counter
from unittest import mock

from ghost_harvest.command import split_exclusions
from ghost_harvest.constants import DANGEROUS_EXTS, FILE_GROUPS
from ghost_harvest.rules import RulesConfig, parse_exts
from ghost_harvest.settings_dialog import SettingsDialog
from ghost_harvest.theme import apply_theme


class RulesTest(unittest.TestCase):
    def test_every_blocked_type_is_in_exactly_one_group(self) -> None:
        grouped = Counter(ext for g in FILE_GROUPS if not g.kept_by_default for ext in g.exts)
        self.assertEqual(grouped, Counter(p.removeprefix("*") for p in DANGEROUS_EXTS))

    def test_defaults_keep_archives_only(self) -> None:
        self.assertEqual(RulesConfig().to_choices(), ({"archives"}, set(), set()))
        self.assertFalse(RulesConfig.from_choices({"archives"}, set(), set(), set()).has_overrides())

    def test_choices_survive_a_round_trip(self) -> None:
        for kept, keep, block in [
            ({"archives", "scripts"}, set(), set()),
            (set(), set(), {".iso"}),
            (set(), {".zip"}, set()),                   # block archives, except .zip
            ({"archives"}, set(), {".rar"}),            # keep archives, except .rar
            ({"archives", "programs"}, set(), {".scr"}),
            ({"archives"}, {".ps1"}, set()),
        ]:
            with self.subTest(kept=kept, keep=keep, block=block):
                rules = RulesConfig.from_choices(kept, keep, block, set())
                self.assertEqual(rules.to_choices(), (kept, keep, block))

    def test_exceptions_reach_robocopy(self) -> None:
        patterns = RulesConfig.from_choices({"programs"}, {".js"}, {".scr"}, set()).get_effective_dangerous_exts()
        for ext, blocked in {"*.exe": False, "*.js": False, "*.scr": True, "*.bat": True, "*.rar": True}.items():
            self.assertEqual(ext in patterns, blocked, ext)

    def test_wildcards_and_paths_are_rejected(self) -> None:
        self.assertEqual(parse_exts("iso, *.VHD .js"), {".iso", ".vhd", ".js"})
        for bad in ("*.*", "*", "tar.gz", r"C:\x"):
            with self.subTest(bad), self.assertRaises(ValueError):
                parse_exts(bad)

    def test_folder_list_accepts_commas_spaces_and_quotes(self) -> None:
        self.assertEqual(split_exclusions('Temp, "Old Backups",E:\\Cache Logs'),
                         ["Temp", "Old Backups", r"E:\Cache", "Logs"])


class SettingsDialogTest(unittest.TestCase):
    root: tk.Tk

    @classmethod
    def setUpClass(cls) -> None:
        cls.root = tk.Tk()
        apply_theme(cls.root)
        cls.addClassCleanup(cls.root.destroy)

    def setUp(self) -> None:
        appdata = tempfile.TemporaryDirectory()
        self.addCleanup(appdata.cleanup)
        env = mock.patch.dict(os.environ, {"APPDATA": appdata.name})
        env.start()
        self.addCleanup(env.stop)
        self.applied: list[RulesConfig] = []

    def open(self, rules: RulesConfig | None = None) -> SettingsDialog:
        dialog = SettingsDialog(self.root, rules or RulesConfig(), self.applied.append)
        self.addCleanup(dialog.destroy)  # harmless if already closed
        self.root.update()
        return dialog

    def test_saved_choices_come_back_next_time(self) -> None:
        dialog = self.open()
        dialog.keep_vars["archives"].set(False)
        dialog.keep_vars["scripts"].set(True)
        dialog.block_var.set("iso")
        dialog.dirs_var.set('Temp, "Old Backups"')
        dialog._save()
        self.assertFalse(dialog.winfo_exists())

        again = self.open(RulesConfig.load_from_disk())
        self.assertFalse(again.keep_vars["archives"].get())
        self.assertTrue(again.keep_vars["scripts"].get())
        self.assertEqual(again.block_var.get(), ".iso")
        self.assertEqual(again.dirs_var.get(), '"Old Backups", Temp')

    def test_use_once_is_not_remembered(self) -> None:
        dialog = self.open()
        dialog.keep_vars["archives"].set(False)
        dialog._use_once()
        self.assertIn(".rar", self.applied[0].extra_blocked_exts)
        self.assertFalse(RulesConfig.load_from_disk().has_overrides())

    def test_mistakes_are_explained_and_nothing_is_applied(self) -> None:
        dialog = self.open()
        for keep, block, dirs, expected in [
            (".iso", ".iso", "", "both keep and block"),
            ("*.*", "", "", "not a file type"),
            ("", "", '"Old Backups', "closing quote"),
        ]:
            with self.subTest(expected):
                dialog.keep_var.set(keep)
                dialog.block_var.set(block)
                dialog.dirs_var.set(dirs)
                dialog._save()
                self.assertIn(expected, dialog.message.cget("text"))
        self.assertEqual(self.applied, [])

    def test_restoring_defaults_waits_for_save(self) -> None:
        RulesConfig(extra_blocked_exts={".iso"}).save_to_disk()
        dialog = self.open(RulesConfig.load_from_disk())
        dialog._restore_defaults()
        self.assertTrue(RulesConfig.load_from_disk().has_overrides())
        dialog._save()
        self.assertFalse(RulesConfig.load_from_disk().has_overrides())

    def test_older_saved_script_types_stay_visible(self) -> None:
        self.assertEqual(self.open(RulesConfig(custom_script_exts={".awk"})).keep_var.get(), ".awk")

    def test_escape_cancels(self) -> None:
        dialog = self.open()
        dialog.focus_force()
        dialog.event_generate("<Escape>")
        self.root.update()
        self.assertFalse(dialog.winfo_exists())
        self.assertEqual(self.applied, [])


if __name__ == "__main__":
    unittest.main()
