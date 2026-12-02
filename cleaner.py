"""MY DESK cleaner engine. (No Qt here - fully unit-tested.)

SAFETY MODEL (read this before changing anything):
  1. NOTHING is selected by default and nothing is ever deleted without an explicit selection.
  2. "whole" categories (temp files, caches ...) only ever delete files that are inside the
     category's own folders. Links/junctions/cloud placeholders are never followed or deleted.
  3. Personal-type files (documents, photos, videos, audio, password databases ...) are NEVER
     deleted by a "whole" category - they are skipped and reported.
  4. "pick" categories (Downloads, Documents, Pictures, Desktop, Videos, your own folders) only delete
     the individual files the user ticked, and only if they were found by the scan and are unchanged.
  5. "view" categories (system files, browser profiles with passwords, MY DESK data) can never be deleted.
  6. A SafetyGuard (Windows folder, Program Files, MY DESK data folder, saved-login files ...) is checked
     again immediately before every deletion.
"""
from __future__ import annotations

import fnmatch
import glob
import os
import stat
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from . import winutils

# ---------------------------------------------------------------- groups
G_SAFE, G_REVIEW, G_PERSONAL, G_SYSTEM, G_DESK, G_VIDEO = "safe", "review", "personal", "system", "desk", "video"
GROUP_ORDER = [G_SAFE, G_REVIEW, G_PERSONAL, G_SYSTEM, G_DESK, G_VIDEO]
GROUP_TITLES = {
    G_SAFE: "Safe to delete",
    G_REVIEW: "Usually safe, but review first",
    G_PERSONAL: "Personal files – ask me",
    G_SYSTEM: "Important system files – do not delete",
    G_DESK: "MY DESK workbooks – protect by default",
    G_VIDEO: "Videos – protect by default",
}

VIDEO_EXTS = frozenset(".mp4 .mkv .avi .mov .wmv .flv .webm .m4v .mpg .mpeg .3gp .vob .mts .m2ts".split())
PERSONAL_EXTS = frozenset(
    (".doc .docx .xls .xlsx .xlsm .csv .ppt .pptx .pdf .odt .ods .odp .rtf .one .pst .ost .accdb .mdb "
     ".jpg .jpeg .png .gif .bmp .heic .heif .webp .tif .tiff .raw .cr2 .nef .arw .dng .psd "
     ".mp3 .wav .flac .m4a .aac .ogg .wma "
     ".kdbx .kdb .pfx .pem .key .ppk .gpg .asc .wallet").split()) | VIDEO_EXTS
# Files that hold saved logins / browser data. Never deleted, in any category.
PROTECTED_NAMES = frozenset(
    ("login data", "login data for account", "cookies", "web data", "history", "bookmarks", "favicons",
     "top sites", "preferences", "secure preferences", "local state", "key4.db", "key3.db", "logins.json",
     "cookies.sqlite", "places.sqlite", "formhistory.sqlite", "autofill", "desktop.ini"))

_SKIP_ATTRS = 0x400 | 0x40000 | 0x400000   # reparse point | recall-on-open | recall-on-data-access (cloud)
MAX_PICK_ENTRIES = 5000


# ---------------------------------------------------------------- helpers
def fmt_size(n: float) -> str:
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def _norm(path: str, resolve: bool = False) -> str:
    return os.path.normcase(os.path.realpath(path) if resolve else os.path.abspath(path))


def _under(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def _is_link(st: os.stat_result) -> bool:
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & _SKIP_ATTRS)


# ---------------------------------------------------------------- guard
class SafetyGuard:
    def __init__(self, data_dir=None, protected_roots=None, exceptions=None):
        e = os.environ
        if protected_roots is None:
            drive = e.get("SYSTEMDRIVE", "C:") + os.sep
            protected_roots = [e.get("WINDIR"), e.get("PROGRAMFILES"), e.get("PROGRAMFILES(X86)"),
                               e.get("PROGRAMW6432"), drive + "System Volume Information",
                               drive + "$Recycle.Bin", drive + "Recovery", drive + "Boot"]
        if exceptions is None:
            exceptions = [os.path.join(e["WINDIR"], "Temp")] if e.get("WINDIR") else []
        self.protected = [_norm(p, True) for p in protected_roots if p]
        self.exceptions = [_norm(p, True) for p in exceptions if p]
        self.always = [_norm(data_dir, True)] if data_dir else []

    def reason(self, path: str, resolve: bool = False) -> Optional[str]:
        """Why this path must never be deleted, or None if the guard allows it."""
        p = _norm(path, resolve)
        for root in self.always:
            if _under(p, root):
                return "MY DESK data folder"
        if not any(_under(p, ex) for ex in self.exceptions):
            for root in self.protected:
                if _under(p, root):
                    return "protected system location"
        if os.path.basename(p).lower() in PROTECTED_NAMES:
            return "saved logins / browser data"
        return None


# ---------------------------------------------------------------- model
@dataclass
class Entry:
    path: str
    size: int
    mtime: float


@dataclass
class Category:
    id: str
    group: str
    name: str
    used_for: str
    if_deleted: str
    recommendation: str
    roots: list = field(default_factory=list)
    mode: str = "whole"          # whole | pick | view | recycle
    min_age_hours: float = 0.0
    browser: Optional[str] = None
    globs: tuple = ()
    recursive: bool = True
    include_ext: frozenset = frozenset()
    exclude_ext: frozenset = frozenset()
    budget_s: float = 0.0
    locked: bool = False
    # scan results
    count: int = 0
    size: int = 0
    skipped: int = 0
    approx: bool = False
    truncated: bool = False
    scanned: bool = False
    error: str = ""
    entries: list = field(default_factory=list)
    sample: list = field(default_factory=list)
    # what the user chose
    selected: bool = False
    chosen: set = field(default_factory=set)

    @property
    def can_delete(self) -> bool:
        return self.mode in ("whole", "recycle") or (self.mode == "pick" and not self.locked)

    def chosen_count_size(self) -> tuple:
        if self.mode == "pick":
            sizes = {e.path: e.size for e in self.entries}
            return len(self.chosen), sum(sizes.get(p, 0) for p in self.chosen)
        return (self.count, self.size) if self.selected else (0, 0)

    def is_chosen(self) -> bool:
        if not self.can_delete:
            return False
        return bool(self.chosen) if self.mode == "pick" else self.selected


# ---------------------------------------------------------------- scanning
def walk_files(root, recursive=True, cancel=None, deadline=0.0, state=None, dirs_out=None):
    """Yield (path, size, mtime) of regular files. Never follows links / junctions / cloud placeholders."""
    stack = [root]
    while stack:
        if cancel is not None and cancel.is_set():
            return
        if deadline and time.monotonic() > deadline:
            if state is not None:
                state["budget_hit"] = True
            return
        folder = stack.pop()
        try:
            it = os.scandir(folder)
        except OSError:
            continue
        with it:
            for entry in it:
                try:
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                if _is_link(st):
                    continue
                if stat.S_ISDIR(st.st_mode):
                    if recursive and not entry.name.startswith("_MEI"):
                        stack.append(entry.path)
                        if dirs_out is not None:
                            dirs_out.append(entry.path)
                elif stat.S_ISREG(st.st_mode):
                    yield entry.path, st.st_size, st.st_mtime


def _skip_reason(cat: Category, path: str, mtime: float, now: float, guard: SafetyGuard) -> Optional[str]:
    """None = eligible. 'nomatch' = silently ignored. Anything else = skipped and counted."""
    name = os.path.basename(path).lower()
    ext = os.path.splitext(name)[1]
    if cat.globs and not any(fnmatch.fnmatch(name, g) for g in cat.globs):
        return "nomatch"
    if cat.include_ext and ext not in cat.include_ext:
        return "nomatch"
    if cat.exclude_ext and ext in cat.exclude_ext:
        return "nomatch"
    why = guard.reason(path)
    if why:
        return why
    if cat.mode == "whole":
        if ext in PERSONAL_EXTS:
            return "personal file type"
        if cat.min_age_hours and (now - mtime) < cat.min_age_hours * 3600:
            return "too recent"
    return None


def scan_category(cat: Category, guard: SafetyGuard, now: Optional[float] = None, cancel=None) -> None:
    now = time.time() if now is None else now
    cat.count = cat.size = cat.skipped = 0
    cat.approx = cat.truncated = False
    cat.error = ""
    cat.entries, cat.sample = [], []
    if cat.mode == "recycle":
        cat.count, cat.size = winutils.recycle_bin_info()
        cat.scanned = True
        return
    deadline = time.monotonic() + cat.budget_s if cat.budget_s else 0.0
    state: dict = {}
    seen = set()
    for root in cat.roots:
        if not os.path.isdir(root):
            continue
        for path, size, mtime in walk_files(root, cat.recursive, cancel, deadline, state):
            key = os.path.normcase(path)
            if key in seen:
                continue
            seen.add(key)
            if cat.mode == "view":
                cat.count += 1
                cat.size += size
                continue
            why = _skip_reason(cat, path, mtime, now, guard)
            if why == "nomatch":
                continue
            if why:
                cat.skipped += 1
                continue
            cat.count += 1
            cat.size += size
            if cat.mode == "pick":
                cat.entries.append(Entry(path, size, mtime))
            elif len(cat.sample) < 200:
                cat.sample.append(Entry(path, size, mtime))
    if cat.mode == "pick":
        cat.entries.sort(key=lambda e: e.size, reverse=True)
        if len(cat.entries) > MAX_PICK_ENTRIES:
            cat.entries = cat.entries[:MAX_PICK_ENTRIES]
            cat.truncated = True
    cat.approx = bool(state.get("budget_hit"))
    cat.scanned = True


# ---------------------------------------------------------------- plan / clean
@dataclass
class PlanLine:
    cat: Category
    files: int
    size: int
    action: str


def build_plan(cats) -> list:
    plan = []
    for c in cats:
        if not c.is_chosen():
            continue
        n, size = c.chosen_count_size()
        if n <= 0:
            continue
        plan.append(PlanLine(c, n, size, ""))
    return plan


def action_text(cat: Category, recycle_personal: bool) -> str:
    if cat.mode == "recycle":
        return "Empty Recycle Bin (permanent)"
    if cat.mode == "pick":
        return "Move to Recycle Bin (can be restored)" if recycle_personal else "Delete permanently"
    return "Delete permanently"


@dataclass
class CleanSummary:
    deleted: int = 0
    freed: int = 0
    in_use: int = 0
    skipped_protected: int = 0
    errors: list = field(default_factory=list)
    per_category: dict = field(default_factory=dict)
    cancelled: bool = False


def _remove_file(path: str) -> bool:
    try:
        os.remove(path)
        return True
    except FileNotFoundError:
        return True
    except PermissionError:
        try:
            os.chmod(path, stat.S_IWRITE)
            os.remove(path)
            return True
        except OSError:
            return False
    except OSError:
        return False


def _trash(path: str) -> None:
    from send2trash import send2trash
    send2trash(path)


def run_clean(cats, guard: SafetyGuard, recycle_personal: bool, cancel: threading.Event,
              progress: Optional[Callable] = None, now: Optional[float] = None) -> CleanSummary:
    now = time.time() if now is None else now
    out = CleanSummary()
    todo = [c for c in cats if c.is_chosen()]
    total = sum(max(c.chosen_count_size()[0], 1) for c in todo)
    done = 0
    last = 0.0

    def tick(msg):
        nonlocal last
        t = time.monotonic()
        if progress and t - last > 0.08:
            last = t
            progress(msg, done, total)

    for cat in todo:
        files = freed = 0
        if cancel.is_set():
            out.cancelled = True
            break
        if cat.mode == "recycle":
            tick(f"Emptying {cat.name}…")
            if winutils.empty_recycle_bin():
                files, freed = cat.count, cat.size
            else:
                out.errors.append("Could not empty the Recycle Bin.")
            done += 1
        elif cat.mode == "whole":
            doomed, dirs = [], []
            for root in cat.roots:
                if not os.path.isdir(root):
                    continue
                for path, size, mtime in walk_files(root, cat.recursive, cancel, dirs_out=dirs):
                    why = _skip_reason(cat, path, mtime, now, guard)
                    if why == "nomatch":
                        continue
                    if why:
                        out.skipped_protected += 1
                        continue
                    doomed.append((path, size))
            for path, size in doomed:
                if cancel.is_set():
                    out.cancelled = True
                    break
                if guard.reason(path, resolve=True):       # last check right before deleting
                    out.skipped_protected += 1
                    continue
                tick(f"{cat.name}: {os.path.basename(path)}")
                if _remove_file(path):
                    files += 1
                    freed += size
                else:
                    out.in_use += 1
                done += 1
            if not out.cancelled:                           # remove folders that became empty (never the root)
                for d in sorted(set(dirs), key=len, reverse=True):
                    if guard.reason(d, resolve=True):
                        continue
                    try:
                        os.rmdir(d)
                    except OSError:
                        pass
        elif cat.mode == "pick":
            known = {e.path: e for e in cat.entries}
            roots = [_norm(r, True) for r in cat.roots if os.path.isdir(r)]
            for path in sorted(cat.chosen):
                if cancel.is_set():
                    out.cancelled = True
                    break
                done += 1
                entry = known.get(path)
                try:
                    st = os.lstat(path)
                except OSError:
                    continue                                 # already gone
                real = _norm(path, True)
                ok = (entry is not None and not _is_link(st) and stat.S_ISREG(st.st_mode)
                      and st.st_size == entry.size and any(_under(real, r) for r in roots)
                      and guard.reason(path, resolve=True) is None)
                if not ok:
                    out.skipped_protected += 1
                    out.errors.append(f"Skipped (changed since the scan or protected): {path}")
                    continue
                tick(f"{cat.name}: {os.path.basename(path)}")
                try:
                    if recycle_personal:
                        _trash(path)
                    elif not _remove_file(path):
                        raise OSError("file is in use or access was denied")
                    files += 1
                    freed += entry.size
                except Exception as exc:                     # noqa: BLE001 - report, keep going
                    out.in_use += 1
                    out.errors.append(f"{os.path.basename(path)}: {exc}")
        out.deleted += files
        out.freed += freed
        out.per_category[cat.id] = (files, freed)
    if progress:
        progress("Finished", total, total)
    return out


# ---------------------------------------------------------------- category factory
def _unique(paths):
    seen, out = set(), []
    for p in paths:
        k = os.path.normcase(os.path.realpath(p))
        if k not in seen:
            seen.add(k)
            out.append(p)
    return out


def _chromium_roots(user_data: str) -> list:
    roots = []
    if user_data and os.path.isdir(user_data):
        for prof in sorted(os.listdir(user_data)):
            if prof == "Default" or prof.startswith("Profile "):
                for sub in ("Cache", "Code Cache", "GPUCache", os.path.join("Service Worker", "CacheStorage")):
                    p = os.path.join(user_data, prof, sub)
                    if os.path.isdir(p):
                        roots.append(p)
    return roots


def default_categories(mode: str, env=None, extra_folders=(), min_age_hours: float = 24.0) -> list:
    """mode: 'quick' or 'full'. ``env`` lets tests inject folders."""
    e = os.environ if env is None else env
    g = lambda k: e.get(k, "") or ""  # noqa: E731
    home = g("USERPROFILE") or str(Path.home())
    local, roam, windir = g("LOCALAPPDATA"), g("APPDATA"), g("WINDIR")
    one = g("ONEDRIVE")

    def user_dirs(name):
        c = [os.path.join(home, name)]
        if one:
            c.append(os.path.join(one, name))
        return _unique([p for p in c if os.path.isdir(p)] or c[:1])

    J = os.path.join
    cats: list = []
    add = cats.append

    add(Category("user_temp", G_SAFE, "Temporary files (your account)",
                 "Scratch files that apps and installers create while they run.",
                 "Nothing you need is lost; apps recreate what they need. Files in use, recent files and your documents/photos are skipped.",
                 "Delete", roots=[g("TEMP") or g("TMP")] if (g("TEMP") or g("TMP")) else [], min_age_hours=min_age_hours))
    add(Category("thumbs", G_SAFE, "Thumbnail cache",
                 "Small preview pictures Explorer keeps so folders open faster.",
                 "Windows rebuilds them; folders with many pictures may open slightly slower once.",
                 "Delete", roots=[J(local, "Microsoft", "Windows", "Explorer")] if local else [],
                 globs=("thumbcache_*.db", "iconcache_*.db"), recursive=False))
    add(Category("crash_dumps", G_SAFE, "Crash dump files",
                 "Memory snapshots saved when a program crashed (for developers).",
                 "Nothing. Only useful if you are debugging a crash.",
                 "Delete", roots=[J(local, "CrashDumps")] if local else []))
    add(Category("wer_user", G_SAFE, "Error report files (your account)",
                 "Reports Windows prepared about program crashes.",
                 "Nothing important; Windows creates new reports if needed.",
                 "Delete", roots=[J(local, "Microsoft", "Windows", "WER")] if local else []))

    add(Category("recycle", G_REVIEW, "Recycle Bin",
                 "Files you already deleted that can still be restored.",
                 "They can no longer be restored. Check the Recycle Bin first!",
                 "Review the Recycle Bin, then empty it only if sure", mode="recycle"))
    add(Category("win_temp", G_REVIEW, "Windows temporary files",
                 "Temporary files created by Windows and installers (needs Administrator to clean).",
                 "Nothing important. Without Administrator rights most items are skipped.",
                 "Delete after review", roots=[J(windir, "Temp")] if windir else [], min_age_hours=min_age_hours))
    add(Category("inet_cache", G_REVIEW, "Internet cache (Windows)",
                 "Cached web content used by Windows components and older apps.",
                 "Pages/images may load slightly slower once.",
                 "Delete after review", roots=[J(local, "Microsoft", "Windows", "INetCache")] if local else []))
    add(Category("shader_cache", G_REVIEW, "Graphics shader cache",
                 "Compiled graphics data that games and apps reuse.",
                 "Rebuilt automatically; first launch of games may stutter briefly.",
                 "Delete after review", roots=[J(local, "D3DSCache")] if local else []))
    add(Category("wer_system", G_REVIEW, "Error report queue (system)",
                 "Queued crash reports waiting to be sent to Microsoft.",
                 "Nothing important; needs Administrator to clean.",
                 "Delete after review", roots=[J(g("PROGRAMDATA"), "Microsoft", "Windows", "WER", "ReportQueue")] if g("PROGRAMDATA") else []))
    browsers = [
        ("chrome_cache", "Google Chrome cache", "chrome.exe", _chromium_roots(J(local, "Google", "Chrome", "User Data")) if local else []),
        ("edge_cache", "Microsoft Edge cache", "msedge.exe", _chromium_roots(J(local, "Microsoft", "Edge", "User Data")) if local else []),
        ("brave_cache", "Brave cache", "brave.exe", _chromium_roots(J(local, "BraveSoftware", "Brave-Browser", "User Data")) if local else []),
        ("firefox_cache", "Firefox cache", "firefox.exe",
         [p for p in glob.glob(J(local, "Mozilla", "Firefox", "Profiles", "*", "cache2"))] if local else []),
    ]
    for cid, name, exe, roots in browsers:
        if roots:
            add(Category(cid, G_REVIEW, name,
                         "Saved copies of websites (pictures, scripts) so pages load faster. NOT passwords, logins, history or bookmarks.",
                         "Websites load a bit slower the first time. You stay logged in; passwords and bookmarks are untouched.",
                         "Delete after review (the browser must be closed)", roots=roots, browser=exe))

    if mode == "full":
        for cid, folder, nice, used in (
                ("downloads", "Downloads", "Downloads", "Files you downloaded from the internet (installers, PDFs, pictures...)."),
                ("documents", "Documents", "Documents", "Your own documents, spreadsheets and projects."),
                ("pictures", "Pictures", "Photos / Pictures", "Your photos and screenshots."),
                ("desktop", "Desktop", "Desktop", "Files and shortcuts on your desktop.")):
            add(Category(cid, G_PERSONAL, nice, used,
                         "Deleted files are lost for good unless you keep a backup (they go to the Recycle Bin if that option is on). OneDrive folders sync the deletion to the cloud.",
                         "Keep. Open 'Review files' and tick only what you are sure about.",
                         roots=user_dirs(folder), mode="pick", exclude_ext=VIDEO_EXTS))
        for i, folder in enumerate(extra_folders):
            add(Category(f"custom{i}", G_PERSONAL, f"Selected folder: {os.path.basename(folder.rstrip(os.sep)) or folder}",
                         f"A folder you chose to scan ({folder}).",
                         "Deleted files are lost unless you keep a backup.",
                         "Keep. Review and tick only what you are sure about.", roots=[folder], mode="pick",
                         exclude_ext=VIDEO_EXTS))
        add(Category("browser_profiles", G_PERSONAL, "Browser profiles (passwords, logins, history, bookmarks)",
                     "Your saved passwords, logins, cookies, history and bookmarks.",
                     "You would lose saved passwords and be logged out everywhere. MY DESK NEVER deletes these.",
                     "Keep. View only. Use the browser's own 'Clear browsing data' if you really want to.",
                     roots=[p for p in (J(local, "Google", "Chrome", "User Data"), J(local, "Microsoft", "Edge", "User Data"),
                                        J(local, "BraveSoftware", "Brave-Browser", "User Data"),
                                        J(roam, "Mozilla", "Firefox", "Profiles")) if p and os.path.isdir(p)],
                     mode="view", budget_s=15.0))
        vroots = _unique(user_dirs("Videos") + user_dirs("Downloads") + user_dirs("Desktop")
                         + user_dirs("Documents") + user_dirs("Pictures"))
        add(Category("videos", G_VIDEO, "Videos",
                     "Video files found in Videos, Downloads, Desktop, Documents and Pictures.",
                     "Deleted videos are lost unless you keep a backup. Large files, so they free the most space.",
                     "Keep (protected). Click 'Protect videos' off only if you want to review them.",
                     roots=vroots, mode="pick", include_ext=VIDEO_EXTS, locked=True))

    pf = [p for p in (g("PROGRAMFILES"), g("PROGRAMFILES(X86)")) if p]
    add(Category("sys_windows", G_SYSTEM, "Windows folder", "Windows itself.",
                 "Windows may stop starting. MY DESK never touches it.", "Do not delete",
                 roots=[windir] if windir else [], mode="view", budget_s=12.0))
    add(Category("sys_drivers", G_SYSTEM, "Drivers", "Drivers that make your hardware (display, Wi-Fi, sound) work.",
                 "Devices stop working. MY DESK never touches them.", "Do not delete",
                 roots=[J(windir, "System32", "drivers")] if windir else [], mode="view", budget_s=8.0))
    add(Category("sys_programs", G_SYSTEM, "Installed programs (Program Files)", "Programs installed on this PC.",
                 "Programs stop working. Uninstall programs from Windows Settings, not from here.", "Do not delete",
                 roots=pf, mode="view", budget_s=12.0))
    add(Category("desk", G_DESK, "MY DESK workbooks and settings",
                 "Your spreadsheets and settings stored by MY DESK (encrypted).",
                 "All your MY DESK workbooks would be lost. The cleaner can NOT delete them.",
                 "Keep. Delete workbooks only from the 'Manage Files' page.", mode="view", locked=True))

    keep = {"quick": {G_SAFE, G_REVIEW, G_SYSTEM, G_DESK}, "full": set(GROUP_ORDER)}[mode]
    return [c for c in cats if c.group in keep]
