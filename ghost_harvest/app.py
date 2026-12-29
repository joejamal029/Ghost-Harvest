"""
GhostHarvest v2.1 — Main application window.

Tkinter GUI that orchestrates robocopy-based file migration from an
infected drive with post-copy security scanning, parallelised hash
verification, and a blocked-file manifest.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk

from .command import build_args, build_display_cmd, split_exclusions
from .constants import ARCHIVE_DOC_EXTS, BLOAT_DIRS, DANGEROUS_EXTS, ZIP_DOC_EXTS, OLE_DOC_EXTS, SAFE_SCRIPT_EXTS, ROBOCOPY_SUCCESS_CODES, LOG_FILENAME
from .hasher import ParallelHashVerifier
from .manifest import write_manifest
from .streams import remove_alt_streams
from .utils import enable_backup_privilege, force_delete, format_size, is_file_path, strip_ansi
from .scanner import PostCopyScanner
from .rules import RulesConfig
from .settings_dialog import SettingsDialog
from .theme import (
    ACCENT, BG, GREEN, MAUVE, RED, SUBTEXT, SURFACE, TEXT, YELLOW,
    apply_theme,
)
from typing import Any, Callable

__all__ = ["GhostHarvest"]


class GhostHarvest(tk.Tk):
    """Main application window."""

    def __init__(self) -> None:
        super().__init__()
        self.title("👻 GhostHarvest v2.1 — Safe Migration Tool")
        self.geometry("900x820")
        self.minsize(760, 680)
        self.configure(bg=BG)

        # ── Queue & settings ──────────────────────────────────────────
        self.queue: list[str] = []
        self.dest_var    = tk.StringVar(value=r"C:\CleanWorkspace")
        self.threads_var = tk.IntVar(value=16)
        self.block_exts  = tk.BooleanVar(value=True)
        self.skip_bloat  = tk.BooleanVar(value=True)
        self.keep_archives = tk.BooleanVar(value=True)
        self.restartable = tk.BooleanVar(value=True)
        self.dry_run     = tk.BooleanVar(value=False)
        self.magic_scan  = tk.BooleanVar(value=True)
        self.scan_plain  = tk.BooleanVar(value=True)
        self.hash_verify = tk.BooleanVar(value=True)
        self.save_log    = tk.BooleanVar(value=True)

        # ── Runtime state ─────────────────────────────────────────────
        self.rules = RulesConfig.load_from_disk()
        self.running = False
        self.abort_event = threading.Event()
        self.process_lock = threading.Lock()
        self.process: subprocess.Popen | None = None
        self._refresh_timer: str | None = None
        self._alive = True

        apply_theme(self)
        self._build()
        self._update_rules_badge()
        self._refresh_preview()
        self._update_space()

    def destroy(self) -> None:
        self._alive = False
        super().destroy()

    # ══════════════════════════════════════════════════════════════════
    # BUILD UI
    # ══════════════════════════════════════════════════════════════════

    def _build(self) -> None:
        root = ttk.Frame(self, padding="20 16 20 16")
        root.pack(fill="both", expand=True)

        # ── Header ────────────────────────────────────────────────────
        hdr = ttk.Frame(root)
        hdr.pack(fill="x", pady=(0, 3))
        ttk.Label(hdr, text="👻  GhostHarvest", style="H1.TLabel").pack(side="left")
        ttk.Label(
            hdr,
            text="   v2.1  ·  Surgical migration from infected drives",
            style="Dim.TLabel",
        ).pack(side="left", pady=(7, 0))
        ttk.Separator(root).pack(fill="x", pady=(6, 8))

        # ── Source queue ──────────────────────────────────────────────
        qh = ttk.Frame(root)
        qh.pack(fill="x", pady=(0, 4))
        ttk.Label(qh, text="Source Queue", style="H2.TLabel").pack(side="left")

        # Direct-typing input controls (prevents direct interaction of file explorer with infected drives)
        add_frame = ttk.Frame(qh)
        add_frame.pack(side="right")

        self.src_entry_var = tk.StringVar()
        self.src_entry = ttk.Entry(add_frame, textvariable=self.src_entry_var, width=30, font=("Consolas", 10))
        self.src_entry.pack(side="left", padx=(0, 6), ipady=3)
        self.src_entry_var.set("Type file or folder path...")

        self.src_entry.bind("<FocusIn>", lambda _: self._clear_src_placeholder())
        self.src_entry.bind("<FocusOut>", lambda _: self._add_src_placeholder())
        self.src_entry.bind("<Return>", lambda _: self._q_add_typed())

        ttk.Button(add_frame, text="+ Add Typed Path", command=self._q_add_typed).pack(side="left", padx=(0, 4))
        ttk.Button(add_frame, text="+ File(s)…", command=self._q_add_files).pack(side="left", padx=(0, 4))
        ttk.Button(add_frame, text="+ Folder…", command=self._q_add_folder).pack(side="left")

        qb = ttk.Frame(root)
        qb.pack(fill="x")

        lb_wrap = ttk.Frame(qb)
        lb_wrap.pack(side="left", fill="both", expand=True)
        sb = tk.Scrollbar(
            lb_wrap, orient="vertical",
            bg=SURFACE, troughcolor=SURFACE,
            highlightthickness=0, relief="flat", bd=0,
        )
        self.q_lb = tk.Listbox(
            lb_wrap, height=4, selectmode="single",
            bg=SURFACE, fg=TEXT, selectbackground=ACCENT, selectforeground=BG,
            font=("Consolas", 10), relief="flat", bd=0,
            activestyle="none", yscrollcommand=sb.set,
        )
        sb.config(command=self.q_lb.yview)
        self.q_lb.pack(side="left", fill="both", expand=True, ipady=4)
        sb.pack(side="right", fill="y")

        ctrl = ttk.Frame(qb)
        ctrl.pack(side="right", padx=(8, 0), fill="y")
        for label, cmd in [("↑", self._q_up), ("↓", self._q_down), ("✕", self._q_rm)]:
            ttk.Button(ctrl, text=label, width=3, command=cmd).pack(pady=(0, 3))

        # ── Destination ───────────────────────────────────────────────
        ttk.Separator(root).pack(fill="x", pady=7)
        self._path_row(root, "Destination:", self.dest_var, self._browse_dest)
        self.space_lbl = ttk.Label(root, text="", style="Dim.TLabel")
        self.space_lbl.pack(anchor="w", pady=(3, 0))
        self.dest_var.trace_add("write", lambda *_: self._update_space())
        ttk.Separator(root).pack(fill="x", pady=7)

        # ── Filters ───────────────────────────────────────────────────
        flt_hdr = ttk.Frame(root)
        flt_hdr.pack(fill="x", pady=(0, 5))
        ttk.Label(flt_hdr, text="Filters", style="H2.TLabel").pack(side="left")

        self.rules_badge_lbl = ttk.Label(flt_hdr, text="", style="Warn.TLabel")
        self.rules_badge_lbl.pack(side="left", padx=(12, 0))

        ttk.Button(
            flt_hdr, text="⚙  Choose what to keep or block…", command=self._open_settings
        ).pack(side="right")
        self.bind("<Control-comma>", lambda _: self._open_settings())
        ttk.Checkbutton(
            root,
            text="🛡  Block dangerous executables  "
                 "(.exe .bat .vbs .cmd .lnk .msi .ps1 .scr .dll .sys .chm …)",
            variable=self.block_exts,
            command=self._debounced_refresh,
        ).pack(anchor="w", pady=2)
        ttk.Checkbutton(
            root,
            text="🗑  Skip dev bloat + system dirs  "
                 "(node_modules .git $Recycle.Bin System Volume Information …)",
            variable=self.skip_bloat,
            command=self._debounced_refresh,
        ).pack(anchor="w", pady=2)

        ttk.Checkbutton(
            root,
            text="📦  Keep compressed archives  (.zip .rar .7z — contents are not checked, scan before opening)",
            variable=self.keep_archives,
            command=self._on_archives_toggled,
        ).pack(anchor="w", pady=2)

        xd = ttk.Frame(root)
        xd.pack(fill="x", pady=(6, 0))
        ttk.Label(
            xd, text="Also skip these folders  (e.g. Temp, \"Old Backups\"):",
            style="Dim.TLabel",
        ).pack(side="left", padx=(0, 8))
        self.custom_xd = ttk.Entry(xd, font=("Consolas", 10))
        self.custom_xd.pack(side="left", fill="x", expand=True, ipady=3)
        self.custom_xd.bind("<KeyRelease>", lambda _: self._debounced_refresh())
        ttk.Separator(root).pack(fill="x", pady=7)

        # ── Settings ──────────────────────────────────────────────────
        ttk.Label(root, text="Settings", style="H2.TLabel").pack(anchor="w", pady=(0, 6))

        sf = ttk.Frame(root)
        sf.pack(fill="x", pady=(0, 6))
        ttk.Label(sf, text="Threads:", style="H2.TLabel").pack(side="left")
        self.thread_lbl = tk.Label(
            sf, text="16", bg=BG, fg=ACCENT, font=("Segoe UI", 12, "bold"),
        )
        self.thread_lbl.pack(side="left", padx=(8, 12))

        def _slide(v: str) -> None:
            self.thread_lbl.config(text=str(int(float(v))))
            self._debounced_refresh()

        ttk.Scale(
            sf, from_=1, to=32, variable=self.threads_var,
            orient="horizontal", command=_slide,
        ).pack(side="left", fill="x", expand=True)
        ttk.Label(sf, text=" 32", style="Dim.TLabel").pack(side="left")

        cbr = ttk.Frame(root)
        cbr.pack(fill="x", pady=(0, 4))
        for text, var, cmd in [
            ("⚡ Restartable /ZB",  self.restartable, self._debounced_refresh),
            ("🔍 Dry run",          self.dry_run,     self._debounced_refresh),
            ("🔬 Magic byte scan",  self.magic_scan,  lambda: None),
            ("📄 Scan plain-text",  self.scan_plain,  lambda: None),
            ("🔑 SHA-256 verify",   self.hash_verify, lambda: None),
            ("📄 Save log",         self.save_log,    lambda: None),
        ]:
            ttk.Checkbutton(
                cbr, text=text, variable=var,
                command=cmd,
            ).pack(side="left", padx=(0, 14))

        ttk.Separator(root).pack(fill="x", pady=7)

        # ── Command preview ───────────────────────────────────────────
        ph = ttk.Frame(root)
        ph.pack(fill="x", pady=(0, 4))
        ttk.Label(ph, text="Command Preview", style="H2.TLabel").pack(side="left")
        self.q_count_lbl = ttk.Label(ph, text="", style="Dim.TLabel")
        self.q_count_lbl.pack(side="left", padx=(8, 0), pady=(1, 0))

        self.cmd_box = tk.Text(
            root, height=3, font=("Consolas", 9),
            bg="#181825", fg=SUBTEXT, relief="flat", wrap="word",
            state="disabled", pady=8, padx=10,
            selectbackground=ACCENT, selectforeground=BG,
        )
        self.cmd_box.pack(fill="x")

        br = ttk.Frame(root)
        br.pack(fill="x", pady=(8, 10))
        ttk.Button(br, text="⟳  Refresh", command=self._refresh_preview).pack(side="left")
        ttk.Button(br, text="📋  Copy", command=self._copy_cmd).pack(side="left", padx=(6, 0))
        ttk.Button(
            br, text="🔍  Pre-flight",
            style="Accent.TButton", command=self._preflight,
        ).pack(side="left", padx=(6, 0))

        self.run_btn = ttk.Button(
            br, text="▶   RUN MIGRATION",
            style="Run.TButton", command=self._toggle_run,
        )
        self.run_btn.pack(side="right")

        # ── Progress + log ────────────────────────────────────────────
        self.progress = ttk.Progressbar(root, mode="indeterminate")
        self.progress.pack(fill="x", pady=(0, 4))

        self.status_lbl = tk.Label(
            root, text="Ready.", bg=BG, fg=SUBTEXT,
            font=("Segoe UI", 9), anchor="w",
        )
        self.status_lbl.pack(fill="x", pady=(0, 5))

        self.log = scrolledtext.ScrolledText(
            root, height=8, font=("Consolas", 9),
            bg="#181825", fg=SUBTEXT, relief="flat",
            insertbackground=TEXT, wrap="word", state="disabled",
            pady=6, padx=10, selectbackground=ACCENT, selectforeground=BG,
        )
        self.log.pack(fill="both", expand=True)

        for tag, colour in [
            ("good", GREEN), ("bad", RED), ("info", ACCENT),
            ("dim", SUBTEXT), ("warn", YELLOW), ("magic", MAUVE),
        ]:
            self.log.tag_config(tag, foreground=colour)

    # ══════════════════════════════════════════════════════════════════
    # WIDGET HELPERS
    # ══════════════════════════════════════════════════════════════════

    def _path_row(
        self, parent: ttk.Frame, label: str,
        var: tk.StringVar, cmd: Callable[[], None],
    ) -> None:
        f = ttk.Frame(parent)
        f.pack(fill="x", pady=3)
        ttk.Label(f, text=label, width=16).pack(side="left")
        ttk.Entry(f, textvariable=var, font=("Consolas", 10)).pack(
            side="left", fill="x", expand=True, padx=(0, 8), ipady=5,
        )
        ttk.Button(f, text="Browse…", command=cmd, width=10).pack(side="left")

    def _browse_dest(self) -> None:
        p = filedialog.askdirectory(title="Select Destination on Clean Drive")
        if p:
            self.dest_var.set(p.replace("/", "\\"))

    def _update_space(self) -> None:
        try:
            target = Path(self.dest_var.get().strip())
            if target.exists():
                _, used, free = shutil.disk_usage(target)
                style = "Good.TLabel" if free / 1024**3 > 50 else "Warn.TLabel"
                self.space_lbl.config(
                    text=f"Destination folder — {used / 1024**3:.1f} GB used · {free / 1024**3:.1f} GB free",
                    style=style,
                )
            else:
                self.space_lbl.config(text="Destination folder does not exist yet", style="Warn.TLabel")
        except (OSError, ValueError, PermissionError):
            self.space_lbl.config(text="Unable to check disk space", style="Warn.TLabel")

    def _open_settings(self) -> None:
        SettingsDialog(self, self.rules, self._on_rules_applied)

    def _on_rules_applied(self, new_rules: RulesConfig) -> None:
        self.rules = new_rules
        self._update_rules_badge()
        self._refresh_preview()

    def _on_archives_toggled(self) -> None:
        """Shortcut on the main window for the archives choice in the settings dialog."""
        kept, keep, block = self.rules.to_choices()
        kept = kept | {"archives"} if self.keep_archives.get() else kept - {"archives"}
        self._on_rules_applied(RulesConfig.from_choices(kept, keep, block, self.rules.extra_blocked_dirs))

    def _update_rules_badge(self) -> None:
        self.keep_archives.set("archives" in self.rules.to_choices()[0])
        summary = self.rules.describe()
        if len(summary) > 70:
            summary = summary[:69] + "…"
        saved = " (saved)" if summary and self.rules.is_persistent else ""
        self.rules_badge_lbl.config(text=summary + saved)

    # ══════════════════════════════════════════════════════════════════
    # QUEUE MANAGEMENT
    # ══════════════════════════════════════════════════════════════════

    def _clear_src_placeholder(self) -> None:
        if self.src_entry_var.get() == "Type file or folder path...":
            self.src_entry_var.set("")

    def _add_src_placeholder(self) -> None:
        if not self.src_entry_var.get().strip():
            self.src_entry_var.set("Type file or folder path...")

    def _q_add_typed(self) -> None:
        p = self.src_entry_var.get().strip()
        if p and p != "Type file or folder path...":
            p = p.replace("/", "\\")
            if p not in self.queue:
                self.queue.append(p)
                self.q_lb.insert("end", p)
                self._refresh_preview()
            self.src_entry_var.set("")
            self._add_src_placeholder()
            self.focus_set()

    def _q_add_files(self) -> None:
        paths = filedialog.askopenfilenames(title="Select File(s) to Add to Queue")
        if paths:
            added = False
            for p in paths:
                p = p.replace("/", "\\")
                if p not in self.queue:
                    self.queue.append(p)
                    self.q_lb.insert("end", p)
                    added = True
            if added:
                self._refresh_preview()

    def _q_add_folder(self) -> None:
        p = filedialog.askdirectory(title="Add Source Folder to Queue")
        if p:
            p = p.replace("/", "\\")
            if p not in self.queue:
                self.queue.append(p)
                self.q_lb.insert("end", p)
                self._refresh_preview()

    def _q_add(self) -> None:
        self._q_add_folder()

    def _q_rm(self) -> None:
        sel = self.q_lb.curselection()
        if sel:
            idx = sel[0]
            self.queue.pop(idx)
            self.q_lb.delete(idx)
            self._refresh_preview()

    def _q_up(self) -> None:
        sel = self.q_lb.curselection()
        if sel and sel[0] > 0:
            i = sel[0]
            self.queue[i], self.queue[i - 1] = self.queue[i - 1], self.queue[i]
            self._sync_lb()
            self.q_lb.selection_set(i - 1)

    def _q_down(self) -> None:
        sel = self.q_lb.curselection()
        if sel and sel[0] < len(self.queue) - 1:
            i = sel[0]
            self.queue[i], self.queue[i + 1] = self.queue[i + 1], self.queue[i]
            self._sync_lb()
            self.q_lb.selection_set(i + 1)

    def _sync_lb(self) -> None:
        self.q_lb.delete(0, "end")
        for p in self.queue:
            self.q_lb.insert("end", p)

    # ══════════════════════════════════════════════════════════════════
    # COMMAND PREVIEW
    # ══════════════════════════════════════════════════════════════════

    def _current_args(
        self,
        src: str | None = None,
        dst: str | None = None,
        settings: dict | None = None,
    ) -> list[str]:
        """Build robocopy arg list from settings dict or current UI state."""
        if settings:
            source = src or (settings["queue"][0] if settings["queue"] else "<SOURCE>")
            dest = dst or settings["dest"] or "<DESTINATION>"
            return build_args(
                source=source,
                dest=dest,
                threads=settings["threads"],
                restartable=settings["restartable"],
                dry_run=settings["dry_run"],
                block_exts=settings["block_exts"],
                skip_bloat=settings["skip_bloat"],
                custom_xd=settings["custom_xd"],
                save_log=settings["save_log"],
                rules=settings.get("rules", self.rules),
            )

        source = src or (self.queue[0] if self.queue else "<SOURCE>")
        dest = dst or self.dest_var.get().strip() or "<DESTINATION>"
        return build_args(
            source=source,
            dest=dest,
            threads=int(self.threads_var.get()),
            restartable=self.restartable.get(),
            dry_run=self.dry_run.get(),
            block_exts=self.block_exts.get(),
            skip_bloat=self.skip_bloat.get(),
            custom_xd=self.custom_xd.get().strip(),
            save_log=self.save_log.get(),
            rules=self.rules,
        )

    def _refresh_preview(self) -> None:
        n = len(self.queue)
        label = (
            "(no items queued)" if n == 0
            else f"({n} item{'s' if n > 1 else ''} queued"
                 + (" — showing #1)" if n > 1 else ")")
        )
        self.q_count_lbl.config(text=label)

        try:
            cmd = build_display_cmd(self._current_args())
        except ValueError as e:  # e.g. a quote still being typed
            cmd = f"⚠  {e}"
        self.cmd_box.config(state="normal")
        self.cmd_box.delete("1.0", "end")
        self.cmd_box.insert("1.0", cmd)
        self.cmd_box.config(state="disabled")

    def _debounced_refresh(self) -> None:
        """Debounce preview rebuilds (200 ms) to avoid per-keystroke lag."""
        if self._refresh_timer is not None:
            self.after_cancel(self._refresh_timer)
        self._refresh_timer = self.after(200, self._refresh_preview)

    def _exclusions_ok(self) -> bool:
        """Report an unparsable exclusions field before anything runs with it."""
        try:
            split_exclusions(self.custom_xd.get())
            return True
        except ValueError as e:
            messagebox.showwarning("Folder Exclusions", str(e))
            return False

    @staticmethod
    def _targets(src: str, dest: str) -> tuple[str, str]:
        """
        Return ``(robocopy destination folder, path to scan)`` for a queued item.

        Folders land in ``dest\\<name>``; single files land directly in ``dest``.
        """
        p = Path(src)
        if is_file_path(src):
            return dest, str(Path(dest) / p.name)
        folder = str(Path(dest) / (p.name or p.drive.replace(":", "").strip()))
        return folder, folder

    def _copy_cmd(self) -> None:
        if not self._exclusions_ok():
            return
        self.clipboard_clear()
        self.clipboard_append(build_display_cmd(self._current_args()))
        self._log("📋  Command copied to clipboard\n", "info")

    # ══════════════════════════════════════════════════════════════════
    # PRE-FLIGHT
    # ══════════════════════════════════════════════════════════════════

    def _preflight(self) -> None:
        if not self.queue:
            messagebox.showwarning("Empty Queue", "Add at least one source file or folder.")
            return
        if not self.dest_var.get().strip():
            messagebox.showwarning("No Destination", "Set a destination folder.")
            return

        settings: dict[str, Any] = {
            "queue": list(self.queue),
            "dest": self.dest_var.get().strip(),
            "threads": int(self.threads_var.get()),
            "restartable": self.restartable.get(),
            "dry_run": True,
            "block_exts": self.block_exts.get(),
            "skip_bloat": self.skip_bloat.get(),
            "custom_xd": self.custom_xd.get().strip(),
            "save_log": self.save_log.get(),
            "scan_plain": self.scan_plain.get(),
        }

        if not self._exclusions_ok():
            return

        self._log("\n🔍  Pre-flight scan running…\n", "info")
        self._set_status("Pre-flight…", ACCENT)
        self.progress.start(12)
        threading.Thread(target=self._thread_preflight, args=(settings,), daemon=True).start()

    def _thread_preflight(self, settings: dict[str, Any]) -> None:
        total_files = total_bytes = to_copy = 0
        dest = settings["dest"]

        for src in settings["queue"]:
            dst, _ = self._targets(src, dest)
            args = self._current_args(src=src, dst=dst, settings=settings)
            args.append("/BYTES")  # exact byte counts instead of rounded "1.2 m"

            try:
                proc = subprocess.Popen(
                    args,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="oem",
                    errors="replace",
                    creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
                )

                lines: list[str] = []
                if proc.stdout:
                    for line in proc.stdout:
                        clean_line = strip_ansi(line)
                        lines.append(clean_line)
                        if self._alive:
                            self.after(0, self._log, clean_line)
                    proc.stdout.close()
                proc.wait()

                totals = self._parse_robocopy_summary(lines)
                if totals:
                    total_files += totals[0]
                    to_copy += totals[1]
                    total_bytes += totals[2]
                elif self._alive:
                    self.after(0, self._log, f"  ⚠  No totals from robocopy for {src}\n", "warn")
            except OSError as e:
                if self._alive:
                    self.after(0, self._log, f"  Error on {src}: {e}\n", "bad")

        size_str = format_size(total_bytes)

        summary_text = (
            f"\n{'─' * 52}\n"
            f"  PRE-FLIGHT SUMMARY\n"
            f"{'─' * 52}\n"
            f"  Items queued     :  {len(settings['queue'])}\n"
            f"  Total files found:  {total_files:,}\n"
            f"  Files to copy    :  {to_copy:,}\n"
            f"  Estimated size   :  {size_str}\n"
            f"  Skipped          :  {total_files - to_copy:,}  (blocked or already at destination)\n"
            f"{'─' * 52}\n\n"
        )
        if self._alive:
            self.after(0, self._log, summary_text, "info")
            self.after(
                0, self._set_status,
                f"Pre-flight done — {to_copy:,} files to copy · {size_str}", GREEN,
            )
            self.after(0, self.progress.stop)

    @staticmethod
    def _parse_robocopy_summary(lines: list[str]) -> tuple[int, int, int] | None:
        """
        Return ``(files found, files to copy, bytes to copy)`` from robocopy output.

        Robocopy ends with Dirs, Files and Bytes rows, each holding six numbers:
        Total, Copied, Skipped, Mismatch, FAILED, Extras. The labels are translated on
        non-English Windows, so rows are recognised by shape and order, not by name.
        Needs /BYTES, which makes every column a plain integer.
        """
        rows = [m.groups() for ln in lines if (m := re.search(r":" + r"\s+(\d+)" * 6 + r"\s*$", ln))]
        if len(rows) < 3:
            return None
        files, size = rows[-2], rows[-1]
        return int(files[0]), int(files[1]), int(size[1])

    # ══════════════════════════════════════════════════════════════════
    # RUN / STOP
    # ══════════════════════════════════════════════════════════════════

    def _toggle_run(self) -> None:
        if self.running:
            self._stop()
        else:
            self._start()

    def _start(self) -> None:
        if not self.queue:
            messagebox.showwarning("Empty Queue", "Add at least one source file or folder.")
            return
        dest = self.dest_var.get().strip()
        if not dest:
            messagebox.showwarning("No Destination", "Set a destination folder.")
            return

        settings: dict[str, Any] = {
            "queue": list(self.queue),
            "dest": dest,
            "threads": int(self.threads_var.get()),
            "restartable": self.restartable.get(),
            "dry_run": self.dry_run.get(),
            "block_exts": self.block_exts.get(),
            "skip_bloat": self.skip_bloat.get(),
            "custom_xd": self.custom_xd.get().strip(),
            "save_log": self.save_log.get(),
            "magic_scan": self.magic_scan.get(),
            "scan_plain": self.scan_plain.get(),
            "hash_verify": self.hash_verify.get(),
            "rules": self.rules,
        }

        # Check destination-inside-source guard (IMP-001 / BUG-009)
        dest_path = Path(dest).resolve()
        for src in settings["queue"]:
            src_path = Path(src).resolve()
            if is_file_path(src_path):
                if src_path == dest_path / src_path.name:
                    self._log(f"⚠  Source file '{src}' is already located at destination '{dest}'. Aborted.\n", "bad")
                    self._finish()
                    return
            else:
                if src_path in dest_path.parents or dest_path in src_path.parents or dest_path == src_path:
                    self._log(f"⚠  Destination '{dest}' is inside or contains source '{src}' – would cause infinite recursion. Aborted.\n", "bad")
                    self._finish()
                    return

        # Two sources that land on the same path would silently overwrite each other
        claimed: dict[str, str] = {}
        for src in settings["queue"]:
            key = os.path.normcase(self._targets(src, dest)[1])
            if key in claimed:
                self._log(
                    f"⚠  '{claimed[key]}' and '{src}' would both be written to '{key}' and overwrite "
                    "each other. Migrate them separately, to different destinations. Aborted.\n",
                    "bad",
                )
                self._set_status("⚠  Name clash in queue — nothing was copied.", YELLOW)
                return
            claimed[key] = src

        if not self._exclusions_ok():
            return

        n = len(settings["queue"])
        mode = "DRY RUN  (no files written)" if settings["dry_run"] else "LIVE COPY"
        flags: list[str] = []
        if settings["magic_scan"]:
            flags.append("post-copy magic scan")
        if settings["hash_verify"]:
            flags.append("SHA-256 verify (parallel)")
        if settings["restartable"]:
            flags.append("restartable /ZB")

        if not messagebox.askyesno(
            "Confirm Migration",
            f"Mode    : {mode}\n"
            f"Items   : {n}\n"
            f"Dest    : {dest}\n"
            f"Options : {', '.join(flags) or 'none'}\n\n"
            "Proceed?",
        ):
            return

        if not settings["dry_run"]:
            os.makedirs(dest, exist_ok=True)
        self.running = True
        self.abort_event.clear()
        self.run_btn.config(text="⬛  STOP", style="Stop.TButton")
        self.progress.start(12)
        self._set_status("Running…", ACCENT)

        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self._log(f"\n{'═' * 58}\n", "dim")
        self._log(f"▶  Migration started  {ts}\n", "info")
        self._log(f"   {n} item(s)  →  {dest}\n", "dim")
        self._log(f"{'═' * 58}\n", "dim")

        threading.Thread(target=self._run_pipeline, args=(settings,), daemon=True).start()

    # ══════════════════════════════════════════════════════════════════
    # PIPELINE  (runs on a background thread)
    # ══════════════════════════════════════════════════════════════════

    def _run_pipeline(self, settings: dict[str, Any]) -> None:
        """Run the pipeline; an unexpected error must never leave the UI stuck on 'Running…'."""
        try:
            if settings["restartable"]:
                enable_backup_privilege()  # verify what /ZB lets robocopy copy
            self._pipeline(settings)
        except Exception as exc:
            if self._alive:
                self.after(
                    0, self._log,
                    f"\n❌  Stopped by an unexpected error: {type(exc).__name__}: {exc}\n"
                    "   Files already copied may not have been scanned. Do not open them.\n", "bad",
                )
                self.after(0, self._set_status, "❌  Migration failed — check log.", RED)
                self.after(0, self._finish)

    @staticmethod
    def _unrelated_files(src: str, folder: str) -> set[str]:
        """Files already in the destination with no counterpart in *src*; not ours to delete."""
        found: set[str] = set()
        for root_dir, _dirs, files in os.walk(folder):
            for name in files:
                path = os.path.join(root_dir, name)
                try:
                    os.lstat(os.path.join(src, os.path.relpath(path, folder)))
                except (FileNotFoundError, NotADirectoryError):
                    found.add(str(Path(path)))
                except OSError:
                    pass  # cannot tell, so treat it as ours and scan it
        return found

    @staticmethod
    def _apply_scan_action(item: dict) -> bool:
        """Carry out a scanner verdict. Returns False if a risk is left in the destination."""
        path = Path(item["path"])
        try:
            if item["action"] == "purge":
                force_delete(path)
            elif item["action"] == "strip":
                remove_alt_streams(path, item["streams"])
        except OSError as e:
            item["reason"] += f"  ({item['action']} FAILED: {e.strerror or e})"
            item["action"] = "failed"
        return item["action"] not in ("failed", "unscanned")

    def _pipeline(self, settings: dict[str, Any]) -> None:
        manifest: list[dict] = []
        all_ok = True
        stats = {
            "blocked_ext": 0,
            "blocked_magic": 0,
            "streams": 0,
            "unresolved": 0,
            "warned": 0,
            "hash_ok": 0,
            "hash_fail": 0,
            "missing": 0,
            "double_ext": 0,
        }
        dest = settings["dest"]

        # Build blocked extensions and scanner allowlists from active rules
        rules: RulesConfig | None = settings.get("rules")
        if rules is not None:
            blocked_exts_set = rules.get_effective_blocked_exts_set()
            skip_dirs_set = set(rules.get_effective_bloat_dirs(BLOAT_DIRS)) if settings["skip_bloat"] else set()
            zip_doc_exts_set = rules.get_effective_zip_doc_exts()
            ole_doc_exts_set = rules.get_effective_ole_doc_exts()
            script_doc_exts_set = rules.get_effective_script_exts()
            allowed_exts_set = rules.allowed_exts
            archive_exts_set = rules.get_effective_archive_exts()
        else:
            blocked_exts_set = {
                e.removeprefix("*.").lower() for e in DANGEROUS_EXTS
            }
            skip_dirs_set = set(BLOAT_DIRS) if settings["skip_bloat"] else set()
            zip_doc_exts_set = ZIP_DOC_EXTS
            ole_doc_exts_set = OLE_DOC_EXTS
            script_doc_exts_set = SAFE_SCRIPT_EXTS
            allowed_exts_set = set()
            archive_exts_set = ARCHIVE_DOC_EXTS

        # What robocopy is told to leave behind, so verification does not call it missing
        excluded_dirs = [*skip_dirs_set, *split_exclusions(settings["custom_xd"])]
        excluded_exts = blocked_exts_set if settings["block_exts"] else set()

        for i, src in enumerate(settings["queue"], 1):
            if self.abort_event.is_set():
                break

            is_file = is_file_path(src)
            src_path = Path(src)

            folder_dest, scan_target = self._targets(src, dest)
            header_title = f"File: {src_path.name}" if is_file else f"Folder: {src}"
            unrelated: set[str] = set()
            if not is_file and not settings["dry_run"]:
                unrelated = self._unrelated_files(src, folder_dest)
                unrelated.discard(str(Path(folder_dest) / LOG_FILENAME))
                os.makedirs(folder_dest, exist_ok=True)

            if self._alive:
                self.after(
                    0, self._log,
                    f"\n{'─' * 58}\n  [{i}/{len(settings['queue'])}]  {header_title}\n{'─' * 58}\n",
                    "info",
                )

            if unrelated and self._alive:
                self.after(
                    0, self._log,
                    f"  ℹ  {len(unrelated)} file(s) already in the destination are not from this "
                    "source; they are left alone and not scanned.\n", "warn",
                )

            if is_file and src_path.suffix.lower().removeprefix(".") in excluded_exts:
                stats["blocked_ext"] += 1
                manifest.append({
                    "path": src, "ext": src_path.suffix.lower(),
                    "reason": "EXTENSION — on the blocked list, not copied", "action": "blocked",
                })
                if self._alive:
                    self.after(0, self._log, f"  🛡  Blocked by extension, not copied: {src_path.name}\n", "warn")
                continue

            # ── Step 1: Robocopy ──────────────────────────────────────
            args = self._current_args(src=src, dst=folder_dest, settings=settings)
            display = build_display_cmd(args)
            if self._alive:
                self.after(0, self._log, f"\n$ {display}\n\n", "dim")

            rc: int | None = None
            log_file = None
            if settings.get("save_log") and not settings.get("dry_run"):
                try:
                    log_path = Path(folder_dest) / LOG_FILENAME
                    log_file = open(log_path, "a", encoding="utf-8", errors="replace")
                except OSError as log_err:
                    if self._alive:
                        self.after(0, self._log, f"  ⚠  Could not open log file: {log_err}\n", "warn")

            try:
                with self.process_lock:
                    if self.abort_event.is_set():
                        break
                    self.process = subprocess.Popen(
                        args,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        encoding="oem",
                        errors="replace",
                        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
                    )
                if self.process.stdout:
                    for line in self.process.stdout:
                        clean_line = strip_ansi(line)
                        if self._alive:
                            self.after(0, self._log, clean_line)
                        if log_file:
                            log_file.write(clean_line)
                        if self.abort_event.is_set():
                            self.process.kill()
                            break
                    self.process.stdout.close()
                self.process.wait()
                rc = self.process.returncode

                if rc is not None and rc in ROBOCOPY_SUCCESS_CODES:
                    if self._alive:
                        self.after(
                            0, self._log,
                            f"\n  ✅  Robocopy done  (exit {rc})\n", "good",
                        )
                else:
                    if self._alive:
                        self.after(
                            0, self._log,
                            f"\n  ❌  Robocopy error  (exit {rc})\n", "bad",
                        )
                    all_ok = False

            except OSError as exc:
                if self._alive:
                    self.after(0, self._log, f"\n  ❌  {exc}\n", "bad")
                all_ok = False
            finally:
                if log_file:
                    log_file.close()
                with self.process_lock:
                    self.process = None

            # ── Step 2: Post-copy magic scan (Q3 — destination only) ─
            # Runs even after a robocopy error: one unreadable file sets exit code 8,
            # yet everything else was copied and still has to be checked.
            removed: set[str] = set()
            if rc is not None and settings["magic_scan"] and not settings["dry_run"] and not self.abort_event.is_set():
                def _scan_cb(msg: str, tag: str) -> None:
                    if self._alive:
                        self.after(0, self._log, msg, tag)

                scanner = PostCopyScanner(
                    blocked_exts=blocked_exts_set,
                    skip_dirs=skip_dirs_set,
                    zip_doc_exts=zip_doc_exts_set,
                    ole_doc_exts=ole_doc_exts_set,
                    script_doc_exts=script_doc_exts_set,
                    scan_plain=settings["scan_plain"],
                    allowed_exts=allowed_exts_set,
                    archive_exts=archive_exts_set,
                )
                flagged = scanner.scan_directory(
                    scan_target,
                    callback=_scan_cb,
                    abort_event=self.abort_event,
                    ignore=unrelated,
                )

                # Purge, strip or warn
                for item in flagged:
                    manifest.append(item)
                    name = Path(item["path"]).name
                    if not self._apply_scan_action(item):
                        stats["unresolved"] += 1
                        all_ok = False
                        _scan_cb(f"  ❌  STILL IN DESTINATION: {name} — {item['reason']}\n", "bad")
                    elif item["action"] == "purge":
                        removed.add(item["path"])
                        stats["double_ext" if "DOUBLE_EXT" in item["reason"] else "blocked_magic"] += 1
                        _scan_cb(f"  🗑  Purged: {name}\n", "warn")
                    elif item["action"] == "strip":
                        stats["streams"] += 1
                        _scan_cb(f"  ✂  Hidden stream removed from: {name}\n", "warn")
                    else:
                        stats["warned"] += 1

            # ── Step 3: SHA-256 verification (parallelised) ──────────
            if rc is not None and settings["hash_verify"] and not settings["dry_run"] and not self.abort_event.is_set():
                def _hash_cb(msg: str, tag: str) -> None:
                    if self._alive:
                        self.after(0, self._log, msg, tag)

                verifier = ParallelHashVerifier(
                    max_workers=settings["threads"],
                )
                ok, fail, missing = verifier.verify(
                    src, scan_target,
                    callback=_hash_cb,
                    abort_event=self.abort_event,
                    blocked_exts=excluded_exts,
                    skip_dirs=excluded_dirs,
                    removed=removed,
                )
                stats["hash_ok"] += ok
                stats["hash_fail"] += fail
                stats["missing"] += missing
                if fail or missing:
                    all_ok = False

        # ── Step 4: Write blocked manifest ────────────────────────────
        if not settings["dry_run"]:
            if manifest:
                mpath = write_manifest(manifest, dest)
                if mpath:
                    if self._alive:
                        self.after(
                            0, self._log,
                            f"\n📄  Blocked manifest → {mpath}\n", "dim",
                        )
                else:
                    if self._alive:
                        self.after(
                            0, self._log,
                            "\n⚠  Failed to write blocked manifest.\n", "warn",
                        )

        # ── Step 5: Security summary (H6) ────────────────────────────
        if not settings["dry_run"]:
            summary = (
                f"\n{'═' * 58}\n"
                f"  SECURITY SUMMARY\n"
                f"{'═' * 58}\n"
                f"  Blocked by magic bytes   :  {stats['blocked_magic']}\n"
                f"  Blocked queued files     :  {stats['blocked_ext']}\n"
                f"  Hidden streams removed   :  {stats['streams']}\n"
                f"  UNRESOLVED (see manifest):  {stats['unresolved']}\n"
                f"  Double-extension purged  :  {stats['double_ext']}\n"
                f"  Archive warnings         :  {stats['warned']}\n"
                f"  SHA-256 verified OK      :  {stats['hash_ok']:,}\n"
                f"  SHA-256 mismatches       :  {stats['hash_fail']}\n"
                f"  Missing from destination :  {stats['missing']}\n"
                f"{'═' * 58}\n\n"
            )
            clean = all_ok and not (stats["blocked_magic"] or stats["double_ext"] or stats["streams"])
            tag = "good" if clean else "warn"
            if self._alive:
                self.after(0, self._log, summary, tag)

        # ── Final status ──────────────────────────────────────────────
        if self._alive:
            if self.abort_event.is_set():
                if not settings["dry_run"]:
                    self.after(
                        0, self._log,
                        "\n⚠  Stopped early: files already copied may not have been scanned. "
                        "Run again before opening them.\n", "bad",
                    )
                self.after(0, self._set_status, "⬛  Stopped by user.", SUBTEXT)
            elif settings["dry_run"] and all_ok:
                self.after(0, self._set_status, "✅  Dry run complete — nothing was copied.", GREEN)
            elif all_ok:
                self.after(
                    0, self._log,
                    f"\n{'═' * 58}\n✅  All items migrated successfully.\n{'═' * 58}\n",
                    "good",
                )
                self.after(0, self._set_status, "✅  Migration complete.", GREEN)
            else:
                self.after(
                    0, self._set_status,
                    "⚠  Done with errors — check log.", YELLOW,
                )

            self.after(0, self._finish)

    def _stop(self) -> None:
        self.abort_event.set()
        with self.process_lock:
            if self.process:
                try:
                    self.process.kill()
                except OSError:
                    pass
        self._log("\n⬛  Stop requested.\n", "bad")

    def _finish(self) -> None:
        self.running = False
        with self.process_lock:
            self.process = None
        self.run_btn.config(text="▶   RUN MIGRATION", style="Run.TButton")
        self.progress.stop()

    # ══════════════════════════════════════════════════════════════════
    # LOG / STATUS HELPERS
    # ══════════════════════════════════════════════════════════════════

    def _set_status(self, text: str, colour: str) -> None:
        if not self._alive:
            return
        self.status_lbl.config(text=text, fg=colour)

    def _log(self, text: str, tag: str = "") -> None:
        if not self._alive:
            return
        self.log.config(state="normal")
        if tag:
            self.log.insert("end", text, tag)
        else:
            self.log.insert("end", text)
        self.log.see("end")
        self.log.config(state="disabled")
