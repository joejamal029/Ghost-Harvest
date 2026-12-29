"""Quick validation of all security fixes."""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

import inspect
import ghost_harvest.utils as u_mod
import ghost_harvest.scanner as s_mod
import ghost_harvest.hasher as h_mod
import ghost_harvest.app as a_mod
import ghost_harvest.command as c_mod
import ghost_harvest.manifest as m_mod
from ghost_harvest.command import build_args
from ghost_harvest.constants import DANGEROUS_EXTS, EXEC_SIGS
from ghost_harvest.utils import elevate, is_file_path
from ghost_harvest.scanner import has_double_extension
from ghost_harvest.rules import RulesConfig, normalize_ext
import tempfile

passed = 0
failed = 0

def check(name, condition):
    global passed, failed
    if condition:
        print(f"  ✅  {name}")
        passed += 1
    else:
        print(f"  ❌  {name}")
        failed += 1

print("=" * 56)
print("  GhostHarvest v2.1 — Security Validation")
print("=" * 56)

# S1: build_args returns list, not string
print("\n[S1] Command injection prevention (shell=False)")
args = build_args("C:\\source", "C:\\dest", 8,
                  restartable=True, dry_run=False, block_exts=True,
                  skip_bloat=True, custom_xd="", save_log=True)
check("build_args returns a list", isinstance(args, list))
check("First arg is 'robocopy'", args[0] == "robocopy")

# Injection path stays as single element
evil = 'C:\\foo" & net user hacker /add & "'
args2 = build_args(evil, "C:\\dest", 8)
check("Injection path is single list element", args2[1] == evil)

# S2: Extension parsing (removeprefix fix)
print("\n[S2] Extension parsing (removeprefix fix)")
blocked_set = {"wsf", "scr", "msi", "js", "exe", "ps1", "dll", "sys"}
check("Double extension detected (.pdf.exe)", has_double_extension(Path("report.pdf.exe"), blocked_set))
check("Single dangerous extension not flagged", not has_double_extension(Path("report.exe"), blocked_set))
check("Safe double extension not flagged", not has_double_extension(Path("report.txt.pdf"), blocked_set))

# S3: elevate() signature — only accepts script path
print("\n[S3] UAC elevation safety")
try:
    src = inspect.getsource(elevate)
except OSError:
    print("  ⚠  Cannot inspect elevate() source – skipping S3 checks")
    src = ""
if src:
    check("elevate() does NOT use ' '.join(sys.argv)", "\" \".join(sys.argv)" not in src)
    check("elevate() only passes sys.argv[0]", "sys.argv[0]" in src)
    check("elevate() uses resolved script path", "Path(sys.argv[0]).resolve()" in src)
    check("elevate() uses quoted script path parameter", "f'\"{script}\"'" in src)
else:
    print("  ⚠  S3 checks skipped – source unavailable")

# S4: /XJ junction exclusion
print("\n[S4] Junction point exclusion")
check("/XJ in default args", "/XJ" in args)

# S5: No bare except in codebase
print("\n[S5] Exception handling")
for mod_name, mod in [
    ("utils", u_mod), ("scanner", s_mod), ("hasher", h_mod),
    ("app", a_mod), ("command", c_mod), ("manifest", m_mod)
]:
    src_lines = inspect.getsource(mod).split("\n")
    bare_excepts = [ln.strip() for ln in src_lines if ln.strip().startswith("except:")]
    check(f"No bare 'except:' in {mod_name}.py", len(bare_excepts) == 0)

# S6: Expanded extension list
print("\n[S6] Expanded dangerous extensions")
ext_set = {e.removeprefix("*.").lower() for e in DANGEROUS_EXTS}
for must_have in [
    "dll", "sys", "cpl", "chm", "docm", "xlsm", "pptm", "psc1", "url"
]:
    check(f"'.{must_have}' in blocklist", must_have in ext_set)

# S7: Expanded magic signatures
print("\n[S7] Expanded magic byte signatures")
check(f"{len(EXEC_SIGS)} signatures (was 5, now 16)", len(EXEC_SIGS) >= 16)
labels = {label for _, _, label in EXEC_SIGS}
for must_have in [
    "CAB", "OLE", "ZIP", "RAR", "7-Zip", "CHM", "SWF", "LNK", "Shebang"
]:
    found = any(must_have in label_str for label_str in labels)
    check(f"Signature for {must_have}", found)

# Pre-flight totals (BUG-004)
print("\n[BUG-004] Pre-flight summary parser")
parse = a_mod.GhostHarvest._parse_robocopy_summary
english = [
    "               Total    Copied   Skipped  Mismatch    FAILED    Extras\n",
    "    Dirs :         3         2         1         0         0         0\n",
    "   Files :         5         3         2         0         0         0\n",
    "   Bytes :     12345      2000     10345         0         0         0\n",
    "   Times :   0:00:00   0:00:00                       0:00:00   0:00:00\n",
]
german = [ln.replace("Dirs", "Verzeich.").replace("Files", "Dateien") for ln in english]
check("Reads found / to copy / bytes to copy", parse(english) == (5, 3, 2000))
check("Works with translated labels", parse(german) == (5, 3, 2000))
check("Returns None when robocopy printed no summary", parse(["ERROR 2 : not found"]) is None)

# S8: RulesConfig Dynamic Overrides
print("\n[S8] RulesConfig Dynamic Overrides")
rules = RulesConfig(allowed_exts={".zip", ".py"}, extra_blocked_exts={".iso"}, extra_blocked_dirs={"custom_build"})
eff_xf = rules.get_effective_dangerous_exts()
check("Allowed extension '.zip' removed from /XF", "*.zip" not in eff_xf)
check("Extra blocked extension '.iso' added to /XF", "*.iso" in eff_xf)
eff_xd = rules.get_effective_bloat_dirs()
check("Extra blocked directory added to /XD", "custom_build" in eff_xd)

# S9: Shebang Script Preservation (ISSUE-014 Fix)
print("\n[S9] Shebang Script Preservation (ISSUE-014 Fix)")
scanner = s_mod.PostCopyScanner(blocked_exts=rules.get_effective_blocked_exts_set(), script_doc_exts=rules.get_effective_script_exts())
check("SAFE_SCRIPT_EXTS includes '.py'", ".py" in scanner.script_doc_exts)

# S10: Extension Normalization
print("\n[S10] Extension Normalization")
check("normalize_ext('*.ZIP') -> '.zip'", normalize_ext("*.ZIP") == ".zip")
check("normalize_ext('exe') -> '.exe'", normalize_ext("exe") == ".exe")

# S11: Individual File & Folder Support
print("\n[S11] Individual File & Folder Support")
check("is_file_path detects file with extension", is_file_path(r"C:\data\file.txt") is True)
check("is_file_path detects trailing slash as directory", is_file_path(r"C:\data\folder\\") is False)
check("is_file_path detects slash-free folder name as directory", is_file_path(r"C:\data\folder") is False)

file_cmd = build_args(r"C:\Source\document.pdf", r"D:\Clean")
check("Single-file robocopy contains filename", "document.pdf" in file_cmd)
check("Single-file robocopy omits /E", "/E" not in file_cmd)
check("Single-file robocopy targets parent source", file_cmd[1].rstrip("\\") == r"C:\Source")
check("Single-file robocopy targets destination directory", file_cmd[2].rstrip("\\") == r"D:\Clean")

folder_cmd = build_args(r"C:\Source\Folder", r"D:\Clean\Folder")
check("Folder robocopy includes /E", "/E" in folder_cmd)

with tempfile.TemporaryDirectory() as td:
    tf = Path(td) / "safe.txt"
    tf.write_text("hello world")
    bad_tf = Path(td) / "danger.pdf.exe"
    bad_tf.write_bytes(b"MZ\x90\x00")

    sc = s_mod.PostCopyScanner(blocked_exts={"exe"})
    res_safe = sc.scan_directory(str(tf))
    check("Scanner approves safe single file", len(res_safe) == 0)
    res_bad = sc.scan_directory(str(bad_tf))
    check("Scanner flags suspicious single file", len(res_bad) == 1 and res_bad[0]["action"] == "purge")

    # Verify single file hashing
    hv = h_mod.ParallelHashVerifier()
    ok, fail, miss = hv.verify(str(tf), str(tf))
    check("Hasher verifies matching single file", ok == 1 and fail == 0 and miss == 0)

# Summary
print(f"\n{'=' * 56}")
print(f"  {passed} passed · {failed} failed")
print(f"{'=' * 56}")
sys.exit(1 if failed else 0)
