
# 👻 GhostHarvest v2.1

**Surgical file migration from malware-infected NTFS drives.**

Wraps `robocopy` in a tkinter GUI with post-copy magic-byte scanning, parallel SHA-256 integrity verification, double-extension and hidden-stream detection, and an audit manifest of every flagged file. Zero external dependencies — Python 3.9+ stdlib only.

![GhostHarvest Homepage](docs/screenshots/GhostHarvest%20Homepage.png)

---

## Quick Start

```powershell
cd "path\to\Ghost-Harvest"
python main.py          # auto-elevates via UAC
```

> **Runtime:** Python 3.9+ (uses `str.removeprefix`). Windows only (`robocopy`, `ctypes.windll`).
> No `pip install` needed — entire tool runs on the standard library.

---

## 📖 The Story Behind GhostHarvest (The Human Element)

GhostHarvest was not born in a boardroom or as a theoretical exercise—it was forged out of real-world necessity, survival, and a literal dream.

### The Geacata Infection
Years ago, my laptop was compromised by the **Geacata virus**—a stealthy malware family notorious for infecting external media immediately upon connection. Lacking a safe way to extract my files without compromising other devices, I had no choice but to let my infected hard drive sit in isolation for years.

After I eventually got a new, clean PC, the frustration of having years of my personal files trapped on that drive reached a boiling point. I couldn't even load them onto my phone. I decided: *That's it, I'm going to research how this virus really works.* Through deep technical digging, I discovered that Geacata propagates primarily by exploiting Windows' native AutoPlay media auto-runs and naive explorer folder-access triggers.

### From a Dream to Code
By disabling AutoPlay and standardizing a highly secure clean environment, I managed to isolate the drive safely. However, standard Windows File Explorer transfers were still far too dangerous because they touch files naively and can trigger hidden scripts. That is when I learned about `robocopy` and paired it with the ultra-fast directory indexing concepts of WizTree to map out my transfer pathways.

The final spark was a **dream**. I literally had a dream where I built a dedicated software suite that could securely "harvest" files from infected environments. When I woke up, despite knowing nothing about device security at the time, I set to work with a singular focus: bringing that dream GUI into reality.

### The Evolution to v2.1
What began as a single-file debug script that I wrote just to recover my own files has evolved into a modular, tested recovery tool. Through rigorous iterations, GhostHarvest evolved to include:
* **Bidirectional recursion protection** to prevent endless copy loops.
* **A robust two-pass integrity walk** to verify every copied byte and call out dropped files.
* **Fail-closed reporting**: a file that cannot be scanned, purged or verified is reported as a problem, never as a success.
* **Locale-agnostic regex parsers** to handle different OS settings safely.
* **A hardened post-copy scanner** checking magic byte signatures and double extensions to keep executables out.

---

## 🛡️ Pre-Flight Defensive Strategy

Before you plug your infected drive in, you should follow this dual-layer defense model:

### 1. Disable AutoPlay (Windows Native Feature)
AutoPlay is a native Windows feature that automatically executes media or opens drives upon connection. To prevent viruses like Geacata from penetrating your system before you even open GhostHarvest, disable it globally:
* Press `Win + I` to open **Settings**.
* Go to **Bluetooth & devices** > **AutoPlay** (or search "AutoPlay settings" in the Start Menu).
* Toggle **Use AutoPlay for all media and devices** to **Off**.

### 2. Run a First-Line Antivirus Clean
We strongly recommend running a full scan with a reputable antivirus (like **Malwarebytes** or **Windows Defender**) before running the extraction. 

> [!NOTE]
> **Does GhostHarvest's design make antivirus scans unnecessary?**
>
> No. GhostHarvest blocks 36 extensions, checks files against 16 signatures, and catches double extensions and hidden data streams, but **it operates surgically at the file-transfer level.** It does not scan active system memory, neutralize running rootkits, or disinfect the host OS's kernel. 
> 
> Think of a deep antivirus clean as the **shields** that neutralize active payloads, and GhostHarvest as the **surgical corridor** that filters what comes across. Header checks cannot recognise every threat, so scan the recovered files with your antivirus as well.

---

> [!TIP]
> ### Security & Reliability Statement
> When extracting data from legacy compromised drives, security concerns are natural. GhostHarvest mitigates these risks by leveraging standard, highly robust file-transfer primitives that have been trusted in enterprise environments for decades. 
>
> By combining this underlying robustness with strict, automated magic-byte checks, bidirectional recursion protection, and multi-stage verifications, the tool ensures a controlled and secure recovery environment.

---

## Project Layout

```
Ghost Harvest/
│
├── main.py                          # Entry point — UAC elevation → GUI
├── README.md                        # ← you are here
├── PRACTICAL_GUIDE.md               # User manual & practical testing guide
├── launch.bat                       # Diagnostic launch script
├── LICENSE                          # MIT
│
└── ghost_harvest/                   # v2.1 modular package
    ├── __init__.py                  # __version__ = "2.1.0"
    ├── app.py                       # GUI shell + pipeline orchestration
    ├── command.py                   # Robocopy CLI builder (file & folder list args)
    ├── constants.py                 # Security-critical lists (single source of truth)
    ├── hasher.py                    # Parallel SHA-256 verification (files & folders)
    ├── manifest.py                  # _BLOCKED.txt writer
    ├── rules.py                     # RulesConfig dataclass & disk persistence
    ├── scanner.py                   # Post-copy magic-byte + double-ext scanner
    ├── settings_dialog.py           # "What to keep or block" dialog
    ├── streams.py                   # NTFS alternate data stream detection & removal
    ├── theme.py                     # Catppuccin Mocha palette + ttk style config
    ├── utils.py                     # Admin detection, UAC elevation, file hashing, path detection
    │
    └── tests/
        ├── __init__.py              # Tests package descriptor
        ├── test_pipeline.py         # 27 tests, mostly end-to-end with real robocopy
        ├── test_settings.py         # 12 tests for the rules and their dialog
        └── validate_security.py     # 56 quick security assertions
```

---

## Architecture

### Dependency Graph

```
main.py
  └─► ghost_harvest.app        (GhostHarvest window)
        ├─► .command            (build_args / build_display_cmd)
        │     ├─► .constants
        │     └─► .utils        (is_file_path)
        ├─► .scanner            (PostCopyScanner)
        │     ├─► .constants
        │     └─► .streams      (list_alt_streams)
        ├─► .streams            (remove_alt_streams)
        ├─► .hasher             (ParallelHashVerifier)
        │     ├─► .constants
        │     └─► .utils        (sha256 / is_file_path / is_link / matches_dir_pattern)
        ├─► .manifest           (write_manifest)
        ├─► .rules              (RulesConfig / JSON persistence)
        │     └─► .constants
        ├─► .settings_dialog    (SettingsDialog modal)
        │     ├─► .rules
        │     └─► .theme
        ├─► .theme              (apply_theme + colour constants)
        └─► .utils              (enable_backup_privilege / force_delete / format_size / is_file_path / strip_ansi)
```

Every module imports **only** from siblings within the `ghost_harvest` package.
There are no circular imports and no external dependencies.

### Migration Pipeline

Each source folder is processed through this sequential pipeline on a daemon thread:

```
┌──────────────────────────────────────────────────────────────────────┐
│                                                                      │
│  ①  ROBOCOPY                                                         │
│      subprocess.Popen(args_list, shell=False)                        │
│      Flags: /E /COPY:DAT /MT:N /ZB /R:2 /W:5 /NP /XJ /XF … /XD …   │
│      Exit codes 0–7 = success  │  ≥8 = error (steps ②–⑤ still run)  │
│                                                                      │
│  ②  POST-COPY SCAN  (scanner.PostCopyScanner)                        │
│      Walks the DESTINATION — never re-traverses the infected source  │
│      ├── Magic-byte check (16 signatures × first 16 bytes)           │
│      ├── Double-extension check  (e.g. report.pdf.exe)               │
│      ├── Hidden-stream check     (e.g. notes.txt:payload.exe)        │
│      └── ZIP/OLE allowlist → action = "warn" | "purge"               │
│                                                                      │
│  ③  PURGE                                                            │
│      Deletes "purge" files (even read-only) · strips hidden streams  │
│                                                                      │
│  ④  SHA-256 VERIFY  (hasher.ParallelHashVerifier)                    │
│      ThreadPoolExecutor walks dest/src, hashes, and compares copies  │
│      Reports: ok / mismatch / missing from destination / destination-only │
│                                                                      │
│  ⑤  MANIFEST  (manifest.write_manifest)                              │
│      Appends every flagged file to _BLOCKED.txt                      │
│                                                                      │
│  ⑥  SECURITY SUMMARY                                                 │
│      Prints aggregated stats to the GUI log panel                    │
│                                                                      │
└──────────────────────────────────────────────────────────────────────┘
```

### Threading Model

```
┌──────────────────┐         ┌───────────────────────────┐
│   Main Thread    │         │    Pipeline Thread        │
│   (tkinter)      │         │    (daemon=True)          │
│                  │  after  │                           │
│  _log()     ◄────┼─────── │  Popen / scanner / hasher │
│  _set_status()   │   0ms   │                           │
│  progress.stop() │         │  callback → after(0, ...) │
│                  │         │                           │
│                  │         │  ┌──────────────────────┐ │
│                  │         │  │ ThreadPoolExecutor   │ │
│                  │         │  │ (SHA-256 workers)    │ │
│                  │         │  └──────────────────────┘ │
└──────────────────┘         └───────────────────────────┘
```

All GUI mutations are marshalled to the main thread via `self.after(0, ...)`.
The hasher's `ThreadPoolExecutor` runs inside the pipeline thread; its callbacks
also route through `after()`, so tkinter never sees concurrent writes.

---

## Module Reference

### `constants.py` — Security Lists

The single source of truth for every security-critical value.

| Constant | Type | Count | Purpose |
|----------|------|------:|---------|
| `DANGEROUS_EXTS` | `list[str]` | 36 | Glob patterns passed to robocopy `/XF` |
| `BLOAT_DIRS` | `list[str]` | 21 | Folder names passed to robocopy `/XD` |
| `PLAIN_TEXT_EXTS` | `set[str]` | 65 | Extensions skipped by magic-byte scanner |
| `EXEC_SIGS` | `list[tuple]` | 16 | `(offset, bytes, label)` for header matching |
| `ZIP_DOC_EXTS` | `set[str]` | 13 | ZIP-magic exts that get warn-not-purge |
| `ARCHIVE_DOC_EXTS` | `set[str]` | 4 | RAR / 7-Zip exts that get warn-not-purge |
| `FILE_GROUPS` | `list[FileGroup]` | 6 | Plain-language groups shown in the settings dialog |
| `OLE_DOC_EXTS` | `set[str]` | 6 | OLE-magic exts that get warn-not-purge |
| `SAFE_SCRIPT_EXTS` | `set[str]` | 10 | Extensions with shebangs that get warn-not-purge |
| `MAGIC_READ_SIZE` | `int` | — | Bytes read per file for header check (16) |
| `NATIVE_EXEC_LABELS` | `set[str]` | 7 | Signatures that unblocking an archive type never excuses |
| `LOG_FILENAME` | `str` | — | `"_GhostHarvest_log.txt"` |
| `MANIFEST_FILENAME` | `str` | — | `"_BLOCKED.txt"` |

### `rules.py` — Dynamic Rules Configuration

```python
@dataclass
class RulesConfig:
    allowed_exts: set[str]
    extra_blocked_exts: set[str]
    extra_blocked_dirs: set[str]
    custom_script_exts: set[str]
    is_persistent: bool
```

Provides a unified single source of truth for runtime overrides. Synchronizes extension unblocking between Robocopy `/XF` exclusions and `PostCopyScanner` allowlists. Supports persistent JSON storage at `%APPDATA%\GhostHarvest\rules_config.json`.

### `settings_dialog.py` — What to Keep or Block

![What to keep or block](docs/screenshots/What%20to%20keep%20or%20block.png)

Provides the `SettingsDialog(tk.Toplevel)` window, opened with **`⚙ Choose what to keep or block…`** or `Ctrl+,`. Each group of file types has a tick box; exceptions and skipped folders can be typed below. `RulesConfig.to_choices()` and `from_choices()` convert between the form and the rules.

### `command.py` — Robocopy Argument Builder

```python
build_args(
    source: str, dest: str, threads: int = 16,
    *, file_name=None, restartable, dry_run, block_exts, skip_bloat, custom_xd, save_log, rules=None
) -> list[str]
```

Returns a **list** — never a string. Supports both **directory trees** (using `/E`) and **individual files** (omits `/E` and passes the target filename). Automatically detects files via `is_file_path()` or explicit `file_name`.

```python
build_display_cmd(args: list[str]) -> str
```

Quotes args containing spaces for human-readable preview. Used only in the
GUI text box — never passed to `Popen`.

### `scanner.py` — Post-Copy Security Scanner

```python
class PostCopyScanner:
    def __init__(self, blocked_exts, skip_dirs, zip_doc_exts, ole_doc_exts, script_doc_exts, scan_plain, allowed_exts, archive_exts)
    def scan_file(self, file_path, callback) -> list[dict]
    def scan_directory(self, directory, callback, abort_event, ignore) -> list[dict]
```

Walks the **destination** after robocopy finishes (never the infected source). If given a single file path, it automatically evaluates that file directly via `scan_file`.

Files that were already in the destination and have no counterpart in the source are
left alone and not scanned.

**Decision matrix:**

| Finding | Extension in allowlist? | Action |
|-------------|------------------------|--------|
| ZIP (`PK..`) | `.docx`, `.xlsx`, etc. | `warn` |
| OLE (`D0 CF 11 E0`) | `.doc`, `.xls`, etc. | `warn` |
| RAR / 7-Zip, including split volumes (`.r00`, `.7z.001`) | `.rar`, `.7z`, `.cbr`, `.cb7` | `warn` |
| Script with Shebang (`#!`) | `.py`, `.sh`, `.ps1`, etc. (`SAFE_SCRIPT_EXTS`) | `warn` |
| Other non-native signature | Extension kept by the user | `warn` |
| Native code (PE, LNK, ELF, Mach-O) | Kept by the user **and** an openly executable type, e.g. `.exe` | `warn` |
| Any signature | No allowlist match | `purge` |
| Double extension detected | — | `purge` |
| Hidden data stream | — | `strip` (file kept, stream removed; Mark-of-the-Web is preserved) |
| File or folder cannot be read | — | `unscanned` (run ends as "Done with errors") |

Standalone helpers exposed for testing:

```python
is_exec_by_magic(path: Path) -> tuple[bool, str]
has_double_extension(path: Path, blocked_exts_set: set[str]) -> bool
```

### `hasher.py` — Parallel SHA-256 Verification

```python
class ParallelHashVerifier:
    def __init__(self, max_workers: int = 16)
    def verify(self, src, dest, callback, abort_event, *,
               blocked_exts, skip_dirs, removed) -> tuple[int, int, int]   # ok, fail, missing
```

Uses `concurrent.futures.ThreadPoolExecutor`. Supports dual-pass recursive directory verification or direct file-to-file hash comparisons when verifying individual files. The keyword arguments describe
what was left out on purpose, so blocked or purged files are not reported as missing.

### `manifest.py` — Blocked File Manifest

```python
write_manifest(blocked: list[dict], dest: str) -> Path | None
```

Appends a timestamped section to `_BLOCKED.txt`, so earlier runs stay on record.
Each entry shows the action (`PURGE`, `STRIP`, `WARN`, `BLOCKED`, `UNSCANNED` or
`FAILED`), the file path, extension, and reason. Files that robocopy filters out by
extension inside a folder are not listed individually.

### `streams.py` — Alternate Data Streams

| Function | Purpose |
|----------|---------|
| `list_alt_streams(path) → list[str]` | Names hidden streams on a file or folder via `FindFirstStreamW` |
| `remove_alt_streams(path, names)` | Deletes them, leaving content and attributes intact |

### `utils.py` — System Utilities

| Function | Purpose |
|----------|---------|
| `is_admin() → bool` | Calls `IsUserAnAdmin()` via ctypes |
| `elevate()` | Re-launches via `ShellExecuteW("runas")` with **only** `sys.argv[0]` |
| `sha256(path, chunk) → str` | Streaming SHA-256 in 1 MiB chunks; returns `""` on error |
| `enable_backup_privilege() → bool` | Lets verification read the protected files `/ZB` copies |
| `force_delete(path)` | Deletes a file even if it is read-only |
| `is_link(path) → bool` | Detects symlinks and junctions, which robocopy skips |
| `matches_dir_pattern(path, patterns) → bool` | Mirrors robocopy `/XD` matching |
| `format_size(b) → str` | `1234567890` → `"1.15 GB"` |
| `is_file_path(path) → bool` | Robust file-vs-folder detection with filesystem & extension fallback |

### `theme.py` — Catppuccin Mocha

Exports ten colour constants (`BG`, `SURFACE`, `OVERLAY`, `TEXT`, `SUBTEXT`,
`ACCENT`, `GREEN`, `RED`, `YELLOW`, `MAUVE`) and:

```python
apply_theme(root: tk.Tk) -> None
```

Configures ttk `clam` theme with custom styles: `H1.TLabel`, `H2.TLabel`,
`Dim.TLabel`, `Good.TLabel`, `Warn.TLabel`, `Accent.TButton`, `Run.TButton`,
`Stop.TButton`.

### `app.py` — Main Window

The `GhostHarvest(tk.Tk)` class. Key internal methods:

| Method | Thread | Purpose |
|--------|--------|---------|
| `_build()` | main | Constructs all widgets |
| `_current_args()` | main | Snapshots UI state → `build_args()` |
| `_refresh_preview()` | main | Updates command preview text box |
| `_debounced_refresh()` | main | 200 ms debounce via `after_cancel`/`after` |
| `_preflight()` | main→bg | Spawns dry-run thread for file/size estimate |
| `_start()` | main | Validates inputs, shows confirmation, starts pipeline |
| `_run_pipeline(settings)` | **bg** | Runs `_pipeline`; reports unexpected errors and unlocks the UI |
| `_pipeline(settings)` | **bg** | Runs the 6-step pipeline for each queued item |
| `_stop()` | main | Sets `aborted` flag, kills Popen |
| `_log(text, tag)` | main | Inserts coloured text into the ScrolledText |

---

## Threat Model

GhostHarvest is designed for **one specific scenario**: extracting clean user
files from an NTFS drive already treated by an AV/anti-malware tool (e.g.
Malwarebytes), where residual infected or suspicious files may remain.

### What it defends against

| Threat | Defence | Bypass risk |
|--------|---------|-------------|
| Known executable extensions | `/XF` blocklist (36 exts) | Rename to unlisted ext |
| Renamed executables | Magic-byte header scan (16 sigs) | Polyglot files, encrypted payloads |
| Double-extension tricks | `has_double_extension()` | Triple extensions, RTL override |
| NTFS junction/symlink escape | `/XJ` flag on robocopy | Hardlinks (not excluded) |
| Command injection via paths | `shell=False` + list args | None (fully mitigated) |
| Argument injection in UAC | Only script path passed | None (fully mitigated) |
| File corruption during copy | SHA-256 source ↔ dest verify | Read errors returning partial data |
| Payloads in NTFS alternate data streams | Streams removed from copied files and folders | Payload placed in `Zone.Identifier`, which is kept |
| Macro-enabled Office docs | `.docm`/`.xlsm`/`.pptm` blocked by ext | Manual rename to `.docx` |

### What it does NOT defend against

- **Kernel-level rootkits** — if the OS itself is compromised, no user-mode tool
  is trustworthy. Boot from a clean OS / live USB instead.
- **Fileless malware** — payloads in registry, WMI, or memory aren't file-based.
- **Malware inside archives** — `.zip`, `.rar` and `.7z` files are kept by default but
  never unpacked. Scan them with an antivirus before opening, or untick
  **Keep compressed archives** to leave them behind.
- **Encrypted/packed payloads** — a `.dat` file with AES-encrypted malware won't
  trigger any signature. Consider entropy analysis as a future enhancement.
- **Steganographic payloads** — e.g. Gatak/Stegoloader hiding code in PNG pixels.
  Requires specialised analysis beyond header scanning.

---

## Extending the Tool

### Adding a new blocked extension

Edit `DANGEROUS_EXTS` in [`constants.py`](ghost_harvest/constants.py):

```python
DANGEROUS_EXTS: list[str] = [
    ...
    "*.my_new_ext",
]
```

Robocopy picks it up via `/XF` automatically. If the extension is also
a known plain-text format, add it to `PLAIN_TEXT_EXTS` as well so the
magic-byte scanner skips it.

### Adding a new magic-byte signature

Append to `EXEC_SIGS` in [`constants.py`](ghost_harvest/constants.py):

```python
EXEC_SIGS: list[tuple[int, bytes, str]] = [
    ...
    (0, b"\xDE\xAD", "My Custom Signature"),
]
```

If the signature shares magic bytes with a legitimate document format,
add the safe extensions to `ZIP_DOC_EXTS` or `OLE_DOC_EXTS` to avoid
false-positive purges.

### Adding a new scan check

Subclass or extend `PostCopyScanner.scan_directory()` in
[`scanner.py`](ghost_harvest/scanner.py). The scanner yields dicts with
`action: "purge" | "strip" | "warn" | "unscanned"` — the pipeline in `app.py` consumes these
generically, so no changes needed there.

---

## Running Tests

End-to-end tests run real migrations on throwaway folders, using harmless files that
only look like malware. They need Windows. From an
administrator terminal they also use `/ZB` and check that protected files are rescued:

```powershell
python -X utf8 -m unittest
```

Quick security assertions (exits non-zero on failure):

```powershell
python -X utf8 ghost_harvest\tests\validate_security.py
```

Expected output:

```
========================================================
  GhostHarvest v2.1 — Security Validation
========================================================
  ...
  56 passed · 0 failed
========================================================
```

The assertions cover the security fixes (S1–S11):
argument list types, `removeprefix` correctness, `elevate()` source inspection,
`/XJ` presence, bare-except absence, extension completeness, and signature
coverage.

---

## Robocopy Flag Reference

Flags used by GhostHarvest and why:

| Flag | Purpose | Security relevance |
|------|---------|-------------------|
| `/E` | Copy subdirectories including empty ones | — |
| `/COPY:DAT` | Data + Attributes + Timestamps | Deliberately excludes **S**ecurity (ACLs). Streams are copied, then removed by the scanner |
| `/MT:N` | Multi-threaded copy (1–32) | — |
| `/ZB` | Restartable mode → backup mode fallback | Uses `SeBackupPrivilege` to bypass ACLs (desired for recovery) |
| `/NP` | No percentage display | Required: with it on, `/ZB` fails to rescue protected files |
| `/R:2 /W:5` | 2 retries, 5 sec wait | Prevents hanging on locked files |
| `/XJ` | Exclude junction points | **S4** — prevents symlink traversal attacks |
| `/L` | List only (dry run) | Used by pre-flight scan |
| `/BYTES` | Exact byte counts | Pre-flight only |
| `/XF` | Exclude files by pattern | **S6** — 36 dangerous extensions |
| `/XD` | Exclude directories by name | **H1** — bloat + malware-hiding dirs |

### Exit code interpretation

Robocopy uses bitmap exit codes:

| Bit | Value | Meaning |
|-----|------:|---------|
| 0 | 0 | No errors, no copies (already synced) |
| 0 | 1 | Files copied successfully |
| 1 | 2 | Extra files detected at destination |
| 2 | 4 | Mismatched files detected |
| 3 | 8 | **Copy errors** (retry limit exceeded) |
| 4 | 16 | **Fatal error** (usage / access) |

GhostHarvest treats `0–7` as success, `≥ 8` as error. After an error it still scans and
verifies, because one unreadable file sets code 8 while everything else was copied.

---

## Licence

Released under the [MIT License](LICENSE).
