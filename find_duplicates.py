#!/usr/bin/env python3
"""duplicate-file-finder — find duplicate files by content.

Groups files by size first (cheap pre-filter), then hashes only the files
whose size occurs more than once, using SHA-256. Report-only by default:
nothing is ever deleted unless you pass --delete explicitly, together with
a --keep policy that decides which copy of each group survives.

Usage:
    python find_duplicates.py PATH [--min-size BYTES] [--json]
        [--human-readable]
    python find_duplicates.py PATH --delete --keep newest
    python find_duplicates.py PATH --delete --keep first --trash

The report is a size report: for every duplicate group it shows the size
of each copy, the group's total size (copies x size) and the bytes wasted
(copies - 1) x size, plus a Size report summary at the end with the total
wasted bytes across all groups. Pass --human-readable (-H) to show sizes
as KiB / MiB / GiB instead of raw byte counts.

Exit codes: 0 = no duplicates found (or delete run completed),
            1 = duplicates found (report mode only),
            2 = usage / input error.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

try:
    from send2trash import send2trash
except ImportError:  # optional dependency; fallback below handles it
    send2trash = None

CHUNK_SIZE = 1024 * 1024  # 1 MiB read chunks


def _walk_error(exc: OSError) -> None:
    """Warn about a directory os.walk could not list, instead of silently
    skipping it."""
    where = getattr(exc, "filename", "") or ""
    print(f"warning: cannot list directory {where}: {exc}", file=sys.stderr)


def iter_files(root: Path):
    """Yield regular files under root, recursively.

    Symlinks are skipped (a symlink is not a second copy of the data, and
    following them can loop). Unreadable directories are skipped with a
    warning instead of aborting the whole scan.
    """
    for dirpath, dirnames, filenames in os.walk(
            root, followlinks=False, onerror=_walk_error):
        # Skip symlinked directories so os.walk never follows them.
        dirnames[:] = [
            d for d in dirnames if not os.path.islink(os.path.join(dirpath, d))
        ]
        for name in filenames:
            path = Path(dirpath) / name
            if path.is_symlink():
                continue
            yield path


def sha256_of(path: Path) -> str | None:
    """SHA-256 hex digest of a file, or None if it cannot be read."""
    digest = hashlib.sha256()
    try:
        with path.open("rb") as f:
            while True:
                chunk = f.read(CHUNK_SIZE)
                if not chunk:
                    break
                digest.update(chunk)
    except OSError as exc:
        print(f"warning: cannot read {path}: {exc}", file=sys.stderr)
        return None
    return digest.hexdigest()


def find_duplicates(root: Path, min_size: int = 0):
    """Return a list of duplicate groups.

    Each group is a list of Path objects with identical content, sorted by
    path for deterministic output. Groups are ordered by wasted bytes
    (size * (count - 1)) descending, largest waste first.

    Returns (groups, scanned, skipped_below_min, skipped_hardlinks).
    Hard links to an already-seen inode are skipped, not reported: two
    names for the same inode are one file, not two copies, and removing
    one frees no disk space.
    """
    if not root.exists():
        raise FileNotFoundError(f"path does not exist: {root}")
    if not root.is_dir():
        raise NotADirectoryError(f"not a directory: {root}")

    # Pass 1: group by size. Files whose size is unique cannot have a
    # duplicate, so they are never hashed.
    by_size: dict[int, list[Path]] = defaultdict(list)
    seen_inodes: set[tuple[int, int]] = set()
    scanned = 0
    skipped_below_min = 0
    skipped_hardlinks = 0
    for path in iter_files(root):
        try:
            st = path.stat()
        except OSError as exc:
            print(f"warning: cannot stat {path}: {exc}", file=sys.stderr)
            continue
        scanned += 1
        # Same (device, inode) seen before = a hard link to a file already
        # counted. It is the same data, not a second copy.
        inode_key = (st.st_dev, st.st_ino)
        if inode_key in seen_inodes:
            skipped_hardlinks += 1
            continue
        seen_inodes.add(inode_key)
        size = st.st_size
        if size < min_size:
            skipped_below_min += 1
            continue
        by_size[size].append(path)

    # Pass 2: hash only the size-collision candidates.
    by_hash: dict[tuple[int, str], list[Path]] = defaultdict(list)
    for size, paths in by_size.items():
        if len(paths) < 2:
            continue
        for path in paths:
            digest = sha256_of(path)
            if digest is None:
                continue
            by_hash[(size, digest)].append(path)

    groups = [sorted(paths) for paths in by_hash.values() if len(paths) > 1]
    groups.sort(key=lambda g: g[0].stat().st_size * (len(g) - 1), reverse=True)
    return groups, scanned, skipped_below_min, skipped_hardlinks


def choose_keeper(group: list[Path], keep: str) -> Path:
    """Pick the one file in a group that survives a --delete run."""
    if keep == "first":
        return group[0]  # groups are sorted by path
    if keep == "newest":
        return max(group, key=lambda p: p.stat().st_mtime)
    if keep == "oldest":
        return min(group, key=lambda p: p.stat().st_mtime)
    raise ValueError(f"unknown --keep policy: {keep!r}")


def _unique_trash_name(trash_files: Path, name: str) -> str:
    """Find a non-colliding name inside the trash files directory."""
    candidate = name
    stem, suffix = os.path.splitext(name)
    n = 1
    while (trash_files / candidate).exists():
        n += 1
        candidate = f"{stem} ({n}){suffix}"
    return candidate


def move_to_trash(path: Path) -> bool:
    """Move a file to the system trash. Returns True on success.

    Uses send2trash when it is installed; otherwise falls back to the
    freedesktop.org trash layout (~/.local/share/Trash/files + a
    matching .trashinfo file), so the file can be restored by a file
    manager. On any failure it warns and returns False — the caller must
    never fall back to a permanent delete when trash was requested.
    """
    if send2trash is not None:
        try:
            send2trash(str(path))
        except Exception as exc:  # noqa: BLE001 - any trash failure is fatal for this file
            print(f"warning: cannot move {path} to trash: {exc}",
                  file=sys.stderr)
            return False
        return True

    trash_base = Path.home() / ".local" / "share" / "Trash"
    trash_files = trash_base / "files"
    trash_info = trash_base / "info"
    try:
        trash_files.mkdir(parents=True, exist_ok=True)
        trash_info.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        print(f"warning: cannot create trash directory {trash_base}: {exc}",
              file=sys.stderr)
        return False

    dest_name = _unique_trash_name(trash_files, path.name)
    try:
        shutil.move(str(path), str(trash_files / dest_name))
    except OSError as exc:
        print(f"warning: cannot move {path} to trash: {exc}",
              file=sys.stderr)
        return False
    # freedesktop .trashinfo so file managers can offer "Restore".
    try:
        (trash_info / f"{dest_name}.trashinfo").write_text(
            "[Trash Info]\n"
            f"Path={path.resolve()}\n"
            "DeletionDate="
            f"{datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S')}\n",
            encoding="utf-8",
        )
    except OSError as exc:
        # The file itself is already in the trash; a missing .trashinfo
        # only costs the "Restore" shortcut, not the data.
        print(f"warning: trashed {path} but could not write its "
              f".trashinfo file: {exc}", file=sys.stderr)
    return True


def remove_extras(groups: list[list[Path]], keep: str,
                  trash: bool = False) -> tuple[int, int, int]:
    """Remove every file in each group except the keeper.

    With trash=False files are permanently deleted with unlink().
    With trash=True they are moved to the system trash instead; a file
    that cannot be trashed is reported and left in place — it is never
    silently permanently deleted.

    Returns (removed_count, freed_bytes, trashed_bytes). Moving a file
    to the trash does NOT free disk space — the bytes stay used until
    the trash is emptied — so trashed bytes are reported separately
    and never counted as freed. (Previously they were added to the
    freed total, so a --trash run wrongly claimed to have freed space
    it had not.)

    A file that cannot be removed is reported and skipped, never fatal.
    """
    removed = 0
    freed = 0
    trashed = 0
    for group in groups:
        keeper = choose_keeper(group, keep)
        for path in group:
            if path == keeper:
                continue
            try:
                size = path.stat().st_size
            except OSError as exc:
                print(f"warning: cannot stat {path}: {exc}", file=sys.stderr)
                continue
            if trash:
                if not move_to_trash(path):
                    continue
                trashed += size
            else:
                try:
                    path.unlink()
                except OSError as exc:
                    print(f"warning: cannot delete {path}: {exc}",
                          file=sys.stderr)
                    continue
                freed += size
            removed += 1
    return removed, freed, trashed


def format_bytes(n: int) -> str:
    """Human-readable size with binary units, e.g. 1835008 -> '1.75 MiB'."""
    units = ["B", "KiB", "MiB", "GiB", "TiB", "PiB"]
    value = float(n)
    for unit in units:
        if abs(value) < 1024 or unit == units[-1]:
            if unit == "B":
                return f"{n} B"
            text = f"{value:.2f}".rstrip("0").rstrip(".")
            return f"{text} {unit}"
        value /= 1024
    return f"{n} B"  # unreachable


def wasted_bytes(group: list[Path]) -> int:
    """Bytes wasted by a group: (copies - 1) x file size."""
    return group[0].stat().st_size * (len(group) - 1)


def total_bytes(group: list[Path]) -> int:
    """Total bytes of all copies in a group: copies x file size."""
    return group[0].stat().st_size * len(group)


def report_text(groups: list[list[Path]], scanned: int, root: Path,
                skipped_below_min: int = 0,
                skipped_hardlinks: int = 0,
                human_readable: bool = False) -> str:
    """Human-readable report, including a per-group size report.

    Each group line shows the size of one copy, the group's total size
    (copies x size) and the bytes wasted ((copies - 1) x size). The
    Size report section at the end repeats the per-group numbers in a
    compact table and gives the grand totals.
    """
    if human_readable:
        fmt = format_bytes
    else:
        fmt = lambda n: f"{n} byte(s)"  # noqa: E731 - tiny local formatter
    lines = [f"Scanned {scanned} file(s) under {root}"]
    if skipped_below_min:
        lines.append(f"Skipped {skipped_below_min} file(s) below --min-size.")
    if skipped_hardlinks:
        lines.append(f"Skipped {skipped_hardlinks} hard link(s) (same file "
                     f"as a path already scanned).")
    if not groups:
        lines.append("No duplicate files found.")
        return "\n".join(lines) + "\n"
    total_wasted = sum(wasted_bytes(g) for g in groups)
    total_dup = sum(total_bytes(g) for g in groups)
    lines.append(
        f"Found {len(groups)} duplicate group(s), "
        f"{sum(len(g) for g in groups)} files, "
        f"{fmt(total_wasted)} wasted."
    )
    for i, group in enumerate(groups, 1):
        size = group[0].stat().st_size
        lines.append(f"\nGroup {i}: {len(group)} files, {fmt(size)} each, "
                     f"{fmt(total_bytes(group))} total "
                     f"({fmt(wasted_bytes(group))} wasted)")
        for path in group:
            lines.append(f"  {path}")
    lines.append("\nSize report")
    for i, group in enumerate(groups, 1):
        size = group[0].stat().st_size
        lines.append(f"  Group {i}: {len(group)} x {fmt(size)} = "
                     f"{fmt(total_bytes(group))} total, "
                     f"{fmt(wasted_bytes(group))} wasted")
    lines.append(f"Total wasted: {fmt(total_wasted)}")
    lines.append(f"Total in duplicate files: {fmt(total_dup)}")
    if total_dup:
        lines.append(f"Wasted share: "
                     f"{100 * total_wasted / total_dup:.1f}% "
                     f"of duplicate bytes")
    return "\n".join(lines) + "\n"


def report_json(groups: list[list[Path]], scanned: int, root: Path,
                skipped_below_min: int = 0,
                skipped_hardlinks: int = 0) -> str:
    payload = {
        "root": str(root),
        "scanned": scanned,
        "skipped_below_min_size": skipped_below_min,
        "skipped_hardlinks": skipped_hardlinks,
        "groups": [
            {
                "size_bytes": group[0].stat().st_size,
                "size_human": format_bytes(group[0].stat().st_size),
                "count": len(group),
                "total_bytes": total_bytes(group),
                "total_bytes_human": format_bytes(total_bytes(group)),
                "wasted_bytes": wasted_bytes(group),
                "wasted_bytes_human": format_bytes(wasted_bytes(group)),
                "files": [str(p) for p in group],
            }
            for group in groups
        ],
        "total_wasted_bytes": sum(wasted_bytes(g) for g in groups),
        "total_wasted_bytes_human": format_bytes(
            sum(wasted_bytes(g) for g in groups)),
        "total_duplicate_bytes": sum(total_bytes(g) for g in groups),
        "total_duplicate_bytes_human": format_bytes(
            sum(total_bytes(g) for g in groups)),
    }
    return json.dumps(payload, indent=2) + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Find duplicate files by content (SHA-256) and report "
                    "the disk space they waste, per group and in total. "
                    "Report-only by default; use --delete to remove extras."
    )
    parser.add_argument("path", type=Path, help="directory to scan")
    parser.add_argument(
        "--min-size", type=int, default=0, metavar="BYTES",
        help="ignore files smaller than BYTES (default: 0, i.e. include "
             "empty files)",
    )
    parser.add_argument(
        "--json", action="store_true",
        help="print the report as JSON instead of human-readable text",
    )
    parser.add_argument(
        "--human-readable", "-H", action="store_true",
        help="show sizes in human-readable units (KiB, MiB, GiB, ...) "
             "instead of raw byte counts in the text report",
    )
    parser.add_argument(
        "--delete", action="store_true",
        help="DANGER: delete all but one file per duplicate group. "
             "Requires --keep. Without this flag nothing is deleted.",
    )
    parser.add_argument(
        "--trash", action="store_true",
        help="with --delete, move the removed files to the system trash "
             "instead of permanently deleting them (uses send2trash when "
             "installed, otherwise the freedesktop trash folder). "
             "A file that cannot be trashed is left in place, never "
             "silently deleted. Requires --delete.",
    )
    parser.add_argument(
        "--keep", choices=["first", "newest", "oldest"], default="first",
        help="which copy survives a --delete run: 'first' (alphabetically "
             "first path, the default), 'newest' (latest mtime) or "
             "'oldest' (earliest mtime)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.min_size < 0:
        print("error: --min-size must be >= 0", file=sys.stderr)
        return 2
    if args.trash and not args.delete:
        print("error: --trash requires --delete", file=sys.stderr)
        return 2

    try:
        groups, scanned, skipped, skipped_links = find_duplicates(
            args.path, args.min_size)
    except (FileNotFoundError, NotADirectoryError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    def report():
        if args.json:
            return report_json(groups, scanned, args.path, skipped,
                               skipped_links)
        return report_text(groups, scanned, args.path, skipped,
                           skipped_links,
                           human_readable=args.human_readable)

    if args.delete:
        if not groups:
            print(report(), end="")
            return 0
        removed, freed, trashed = remove_extras(
            groups, args.keep, trash=args.trash)
        if args.json:
            print(json.dumps({
                "root": str(args.path),
                "removed": removed,
                "freed_bytes": freed,
                "trashed_bytes": trashed,
                "keep": args.keep,
                "destination": "trash" if args.trash else "permanent",
            }, indent=2))
        elif args.trash:
            # Moving to trash frees no space until the trash is emptied.
            print(f"Moved {removed} duplicate file(s) to trash "
                  f"({trashed} byte(s) held in trash; disk space is freed "
                  f"only when the trash is emptied) (kept: {args.keep}).")
        else:
            print(f"Deleted {removed} duplicate file(s), freed {freed} "
                  f"byte(s) (kept: {args.keep}).")
        return 0

    print(report(), end="")
    return 1 if groups else 0


if __name__ == "__main__":
    raise SystemExit(main())
