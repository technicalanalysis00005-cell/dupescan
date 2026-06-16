#!/usr/bin/env python3
"""
dupescan - fast file deduplication scanner and cleaner

Walks a directory tree, groups files by content hash, and reports
duplicate sets with wasted disk space. Optionally replaces duplicates
with hardlinks or symlinks to reclaim space.

Usage:
    dupescan /path/to/scan
    dupescan /path/to/scan --min-size 1024 --json
    dupescan /path/to/scan --hardlink --dry-run
    dupescan /path/to/scan --exclude "*.log" --exclude "node_modules"
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

__version__ = "1.0.0"
__author__ = "Maruga"
__repo__ = "https://github.com/technicalanalysis00005-cell/dupescan"

# --- Terminal colors (auto-disabled when not a tty) ----------------------------

class C:
    USE = sys.stdout.isatty()
    RESET = "\033[0m" if USE else ""
    BOLD = "\033[1m" if USE else ""
    DIM = "\033[2m" if USE else ""
    RED = "\033[31m" if USE else ""
    GREEN = "\033[32m" if USE else ""
    YELLOW = "\033[33m" if USE else ""
    BLUE = "\033[34m" if USE else ""
    MAGENTA = "\033[35m" if USE else ""
    CYAN = "\033[36m" if USE else ""
    BRIGHT_CYAN = "\033[96m" if USE else ""
    BRIGHT_GREEN = "\033[92m" if USE else ""
    BRIGHT_YELLOW = "\033[93m" if USE else ""

CHUNK = 65536  # 64 KiB read buffer

# --- Human-readable sizes -----------------------------------------------------

def human(n: int) -> str:
    """Format byte count as human-readable string."""
    n = float(n)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB", "PiB"):
        if abs(n) < 1024.0:
            return f"{n:6.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} EiB"

# --- Data model ----------------------------------------------------------------

@dataclass
class FileEntry:
    path: Path
    size: int

@dataclass
class DuplicateGroup:
    hash: str
    size: int
    files: list[FileEntry] = field(default_factory=list)

    @property
    def wasted(self) -> int:
        return self.size * (len(self.files) - 1)

# --- File walking --------------------------------------------------------------

def iter_files(root: Path, excludes: list[str], min_size: int,
               follow_symlinks: bool) -> Iterable[FileEntry]:
    """Yield every regular file under root that passes filters."""
    fnmatch = _fnmatch
    for dirpath, dirnames, filenames in os.walk(root, followlinks=follow_symlinks):
        # Prune excluded directories in-place so os.walk skips them
        pruned: list[str] = []
        for d in dirnames:
            if any(fnmatch(d, pat) for pat in excludes):
                pruned.append(d)
        for d in pruned:
            dirnames.remove(d)
        for name in filenames:
            if any(fnmatch(name, pat) for pat in excludes):
                continue
            full = Path(dirpath) / name
            try:
                st = full.stat() if not follow_symlinks else full.lstat()
            except (OSError, PermissionError):
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            if st.st_size < min_size:
                continue
            yield FileEntry(path=full, size=st.st_size)

def _fnmatch(name: str, pattern: str) -> bool:
    """Lightweight glob match: supports *, ?, and segment-glob '**'."""
    import re
    rx = re.escape(pattern).replace(r"\*\*", ".*").replace(r"\*", "[^/]*").replace(r"\?", ".")
    return re.fullmatch(rx, name) is not None

# --- Hashing -------------------------------------------------------------------

def hash_file(path: Path) -> str:
    """Return SHA-256 of file contents."""
    h = hashlib.sha256()
    try:
        with open(path, "rb", buffering=0) as f:
            for block in iter(lambda: f.read(CHUNK), b""):
                h.update(block)
    except (OSError, PermissionError):
        return ""
    return h.hexdigest()

# --- Grouping ------------------------------------------------------------------

def find_duplicates(files: list[FileEntry], show_progress: bool) -> list[DuplicateGroup]:
    """Group files by content hash and keep only those with >1 entry."""
    by_size: dict[int, list[FileEntry]] = defaultdict(list)
    for f in files:
        by_size[f.size].append(f)

    candidates = [grp for grp in by_size.values() if len(grp) > 1]

    by_hash: dict[str, list[FileEntry]] = defaultdict(list)
    total = sum(len(c) for c in candidates)
    seen = 0
    for grp in candidates:
        for entry in grp:
            seen += 1
            if show_progress and total:
                pct = (seen * 100) // total
                sys.stderr.write(f"\r{C.CYAN}Hashing{C.RESET} {seen}/{total} "
                                 f"[{C.BRIGHT_CYAN}{pct:3d}%{C.RESET}]   ")
                sys.stderr.flush()
            digest = hash_file(entry.path)
            if digest:
                by_hash[digest].append(FileEntry(path=entry.path, size=entry.size))
    if show_progress:
        sys.stderr.write("\r" + " " * 60 + "\r")
        sys.stderr.flush()

    return [DuplicateGroup(hash=h, size=files[0].size, files=files)
            for h, files in by_hash.items() if len(files) > 1]

# --- Reporting -----------------------------------------------------------------

def print_report(groups: list[DuplicateGroup], root: Path) -> None:
    if not groups:
        print(f"{C.GREEN}No duplicates found.{C.RESET}")
        return

    groups_sorted = sorted(groups, key=lambda g: g.wasted, reverse=True)
    total_files = sum(len(g.files) for g in groups_sorted)
    total_wasted = sum(g.wasted for g in groups_sorted)

    print(f"{C.BOLD}Scanned root:{C.RESET} {root}")
    print(f"{C.BOLD}Duplicate groups:{C.RESET} {len(groups_sorted)}")
    print(f"{C.BOLD}Duplicate files:{C.RESET} {total_files}")
    print(f"{C.BOLD}Reclaimable space:{C.RESET} "
          f"{C.BRIGHT_YELLOW}{human(total_wasted)}{C.RESET}")
    print()
    print(f"{C.BOLD}{'#':>3}  {'Group':>5}  {'Size':>10}  {'Copies':>6}  "
          f"{'Wasted':>10}  Hash")
    print(f"{C.DIM}{'-' * 3}  {'-' * 5}  {'-' * 10}  {'-' * 6}  "
          f"{'-' * 10}  {'-' * 16}{C.RESET}")

    for i, g in enumerate(groups_sorted, 1):
        # canonical: pick the lexicographically smallest path as the keeper
        keeper = min(g.files, key=lambda e: str(e.path))
        others = sorted((e for e in g.files if e.path != keeper.path),
                        key=lambda e: str(e.path))
        print(f"{C.CYAN}{i:>3}{C.RESET}  "
              f"{i:>5}  "
              f"{human(g.size):>10}  {len(g.files):>6}  "
              f"{C.BRIGHT_YELLOW}{human(g.wasted):>10}{C.RESET}  "
              f"{C.DIM}{g.hash[:16]}{C.RESET}")
        print(f"      {C.GREEN}keep{C.RESET}  {keeper.path}")
        for o in others:
            print(f"      {C.RED}drop{C.RESET}  {o.path}")
        print()

    print(f"{C.BOLD}Summary:{C.RESET} {len(groups_sorted)} groups, "
          f"{total_files} files, "
          f"{C.BRIGHT_YELLOW}{human(total_wasted)} reclaimable{C.RESET}")

# --- Reclaim strategies --------------------------------------------------------

def hardlink_duplicates(groups: list[DuplicateGroup], dry_run: bool) -> tuple[int, int]:
    """Replace each duplicate file with a hardlink to the canonical keeper."""
    changed = errors = 0
    for g in groups:
        keeper = min(g.files, key=lambda e: str(e.path))
        for entry in g.files:
            if entry.path == keeper.path:
                continue
            try:
                if dry_run:
                    changed += 1
                else:
                    tmp = entry.path.with_suffix(entry.path.suffix + ".dupescan-tmp")
                    os.replace(entry.path, tmp)
                    os.link(keeper.path, entry.path)
                    os.unlink(tmp)
                    changed += 1
            except OSError:
                errors += 1
    return changed, errors

def symlink_duplicates(groups: list[DuplicateGroup], dry_run: bool) -> tuple[int, int]:
    """Replace each duplicate file with a relative symlink to the canonical keeper."""
    changed = errors = 0
    for g in groups:
        keeper = min(g.files, key=lambda e: str(e.path))
        for entry in g.files:
            if entry.path == keeper.path:
                continue
            try:
                if dry_run:
                    changed += 1
                else:
                    rel = os.path.relpath(keeper.path, entry.path.parent)
                    entry.path.unlink()
                    entry.path.symlink_to(rel)
                    changed += 1
            except OSError:
                errors += 1
    return changed, errors

def delete_duplicates(groups: list[DuplicateGroup], dry_run: bool) -> tuple[int, int]:
    """Delete duplicate files, keeping one copy of each content set."""
    changed = errors = 0
    for g in groups:
        keeper = min(g.files, key=lambda e: str(e.path))
        for entry in g.files:
            if entry.path == keeper.path:
                continue
            try:
                if dry_run:
                    changed += 1
                else:
                    entry.path.unlink()
                    changed += 1
            except OSError:
                errors += 1
    return changed, errors

# --- CLI -----------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="dupescan",
        description="Find and optionally reclaim duplicate files in a directory tree.",
        epilog=f"v{__version__} - {__repo__}",
    )
    p.add_argument("path", type=Path, help="Root directory to scan")
    p.add_argument("-m", "--min-size", type=int, default=1,
                   help="Skip files smaller than N bytes (default: 1)")
    p.add_argument("-e", "--exclude", action="append", default=[],
                   help="Glob pattern to exclude (can be repeated)")
    p.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    p.add_argument("--no-progress", action="store_true", help="Disable progress bar")
    p.add_argument("--follow-symlinks", action="store_true",
                   help="Follow symlinks (off by default)")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--hardlink", action="store_true",
                   help="Replace duplicates with hardlinks to the keeper")
    g.add_argument("--symlink", action="store_true",
                   help="Replace duplicates with relative symlinks")
    g.add_argument("--delete", action="store_true",
                   help="Delete duplicate files (DANGEROUS)")
    p.add_argument("--dry-run", action="store_true",
                   help="Show what would be done without changing anything")
    p.add_argument("-V", "--version", action="version", version=f"dupescan {__version__}")
    return p

def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    root: Path = args.path.resolve()
    if not root.exists():
        print(f"{C.RED}error:{C.RESET} {root} does not exist", file=sys.stderr)
        return 2
    if not root.is_dir():
        print(f"{C.RED}error:{C.RESET} {root} is not a directory", file=sys.stderr)
        return 2

    excludes = list(args.exclude) + [".git", "__pycache__", ".DS_Store"]
    show_progress = not args.no_progress and not args.json and sys.stderr.isatty()

    if not args.json:
        print(f"{C.BOLD}dupescan{C.RESET} v{__version__} - scanning "
              f"{C.CYAN}{root}{C.RESET}")
        if excludes:
            print(f"{C.DIM}excludes:{C.RESET} {', '.join(excludes)}")
        if args.min_size > 1:
            print(f"{C.DIM}min size:{C.RESET} {human(args.min_size)}")

    files = list(iter_files(root, excludes, args.min_size, args.follow_symlinks))
    if not files:
        if args.json:
            print(json.dumps({"groups": [], "files_scanned": 0,
                              "wasted_bytes": 0}))
        else:
            print(f"{C.GREEN}No files matched filters.{C.RESET}")
        return 0

    if not args.json and show_progress:
        sys.stderr.write(f"{C.CYAN}Indexing{C.RESET} {len(files)} files...   \n")

    groups = find_duplicates(files, show_progress)

    # --- Output mode ---
    if args.json:
        out = {
            "root": str(root),
            "files_scanned": len(files),
            "groups": [
                {
                    "hash": g.hash,
                    "size": g.size,
                    "wasted": g.wasted,
                    "files": [str(f.path) for f in g.files],
                }
                for g in sorted(groups, key=lambda x: x.wasted, reverse=True)
            ],
            "wasted_bytes": sum(g.wasted for g in groups),
        }
        print(json.dumps(out, indent=2))
    else:
        print_report(groups, root)

    # --- Reclaim mode ---
    if args.hardlink or args.symlink or args.delete:
        if args.delete and not args.dry_run:
            print(f"\n{C.RED}{C.BOLD}WARNING:{C.RESET} about to delete duplicate files. "
                  f"Re-run with --dry-run to preview.")
            return 1
        if args.hardlink:
            changed, errors = hardlink_duplicates(groups, args.dry_run)
            label = "hardlinks"
        elif args.symlink:
            changed, errors = symlink_duplicates(groups, args.dry_run)
            label = "symlinks"
        else:
            changed, errors = delete_duplicates(groups, args.dry_run)
            label = "deletions"

        prefix = "[dry-run] " if args.dry_run else ""
        print(f"\n{prefix}{C.GREEN}{changed} {label} applied{C.RESET}"
              + (f", {C.RED}{errors} errors{C.RESET}" if errors else ""))

    return 0

if __name__ == "__main__":
    sys.exit(main())
