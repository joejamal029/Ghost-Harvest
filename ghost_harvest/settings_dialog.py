"""
GhostHarvest v2.1 — "What to keep or block" dialog.

File types are offered as plain-language groups with a tick box each. The text
fields below them are only needed for exceptions.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable

from .command import split_exclusions
from .constants import FILE_GROUPS
from .rules import RulesConfig, normalize_ext_set, parse_exts
from .theme import BG

__all__ = ["SettingsDialog"]


class SettingsDialog(tk.Toplevel):
    """Modal window for choosing which file types and folders are copied."""

    def __init__(
        self,
        parent: tk.Tk,
        current_rules: RulesConfig,
        on_apply: Callable[[RulesConfig], None],
    ) -> None:
        super().__init__(parent)
        self.title("GhostHarvest — What to keep or block")
        self.configure(bg=BG)
        self.resizable(True, False)
        self.transient(parent)

        self.on_apply = on_apply
        self.keep_vars = {g.key: tk.BooleanVar(self) for g in FILE_GROUPS}
        self.keep_var = tk.StringVar(self)
        self.block_var = tk.StringVar(self)
        self.dirs_var = tk.StringVar(self)

        self._build()
        self._show(current_rules)

        self.bind("<Escape>", lambda _: self.destroy())
        self.bind("<Control-Return>", lambda _: self._save())
        self.grab_set()
        self.first_box.focus_set()

    # ── layout ────────────────────────────────────────────────────────

    def _build(self) -> None:
        root = ttk.Frame(self, padding="20 16 20 16")
        root.pack(fill="both", expand=True)

        ttk.Label(root, text="What to keep or block", style="H1.TLabel").pack(anchor="w")
        ttk.Label(
            root,
            text="Ticked types are copied to your clean folder. Unticked types are left behind.\n"
                 "Documents, photos, music and everything else not listed here are always copied and checked.",
            style="Dim.TLabel",
        ).pack(anchor="w", pady=(2, 10))

        groups = ttk.Frame(root)
        groups.pack(fill="x")
        groups.columnconfigure(1, weight=1)
        row = 0
        for heading, by_default in [
            ("Usually safe to keep", True),
            ("Can carry the infection — tick only what you need", False),
        ]:
            ttk.Label(groups, text=heading, style="H2.TLabel").grid(
                row=row, column=0, columnspan=2, sticky="w", pady=(6, 2))
            row += 1
            for group in (g for g in FILE_GROUPS if g.kept_by_default is by_default):
                box = ttk.Checkbutton(groups, text=group.title, variable=self.keep_vars[group.key])
                box.grid(row=row, column=0, sticky="w", pady=1)
                ttk.Label(groups, text=group.note, style="Dim.TLabel").grid(
                    row=row, column=1, sticky="w", padx=(16, 0))
                if row == 1:
                    self.first_box = box
                row += 1

        ttk.Separator(root).pack(fill="x", pady=(12, 8))
        ttk.Label(root, text="Exceptions (optional)", style="H2.TLabel").pack(anchor="w")
        ttk.Label(
            root,
            text='Separate entries with commas or spaces. Put folder names that contain spaces in "quotes".',
            style="Dim.TLabel",
        ).pack(anchor="w", pady=(0, 6))
        fields = ttk.Frame(root)
        fields.pack(fill="x")
        fields.columnconfigure(1, weight=1)
        for i, (label, var, example) in enumerate([
            ("Always keep these types", self.keep_var, "e.g. .js, .ps1"),
            ("Always block these types", self.block_var, "e.g. .iso, .vhd"),
            ("Skip these folders", self.dirs_var, 'e.g. Temp, "Old Backups"'),
        ]):
            ttk.Label(fields, text=label).grid(row=i, column=0, sticky="w", pady=3)
            ttk.Entry(fields, textvariable=var, font=("Consolas", 10)).grid(
                row=i, column=1, sticky="ew", padx=12, ipady=3)
            ttk.Label(fields, text=example, style="Dim.TLabel").grid(row=i, column=2, sticky="w")

        self.message = ttk.Label(root, text="", style="Warn.TLabel")
        self.message.pack(anchor="w", pady=(8, 0))

        buttons = ttk.Frame(root)
        buttons.pack(fill="x", pady=(8, 0))
        ttk.Button(buttons, text="Save", style="Accent.TButton", command=self._save).pack(side="left")
        ttk.Button(buttons, text="Use until I close the app", command=self._use_once).pack(side="left", padx=8)
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side="right")
        ttk.Button(buttons, text="Restore defaults", command=self._restore_defaults).pack(side="right", padx=8)

    # ── form ↔ rules ──────────────────────────────────────────────────

    def _show(self, rules: RulesConfig) -> None:
        """Fill the form from *rules*."""
        kept, keep, block = rules.to_choices()
        for key, var in self.keep_vars.items():
            var.set(key in kept)
        self.keep_var.set(", ".join(sorted(keep)))
        self.block_var.set(", ".join(sorted(block)))
        self.dirs_var.set(", ".join(f'"{d}"' if " " in d or "," in d else d for d in sorted(rules.extra_blocked_dirs)))

    def _read(self) -> RulesConfig | None:
        """Build rules from the form, or explain the problem and return None."""
        try:
            keep, block = parse_exts(self.keep_var.get()), parse_exts(self.block_var.get())
            dirs = set(split_exclusions(self.dirs_var.get()))
            both = normalize_ext_set(keep & block)
            if both:
                raise ValueError(f"{', '.join(sorted(both))} is listed under both keep and block. Remove it from one.")
        except ValueError as e:
            self._say(str(e), "Warn.TLabel")
            return None
        kept = {key for key, var in self.keep_vars.items() if var.get()}
        return RulesConfig.from_choices(kept, keep, block, dirs)

    def _say(self, text: str, style: str) -> None:
        self.message.config(text=text, style=style)

    # ── buttons ───────────────────────────────────────────────────────

    def _save(self) -> None:
        """Remember the choices for next time, and use them now."""
        rules = self._read()
        if rules is None:
            return
        try:
            if rules.has_overrides():
                rules.save_to_disk()
            else:
                RulesConfig.reset_disk_config()
        except OSError as e:
            self._say(f"Could not save: {e.strerror or e}", "Warn.TLabel")
            return
        self.on_apply(rules)
        self.destroy()

    def _use_once(self) -> None:
        """Use the choices now without remembering them."""
        rules = self._read()
        if rules is not None:
            self.on_apply(rules)
            self.destroy()

    def _restore_defaults(self) -> None:
        """Reset the form only; nothing changes until the user confirms with a button."""
        self._show(RulesConfig())
        self._say("Defaults restored in this form. Choose Save to keep them.", "Good.TLabel")
