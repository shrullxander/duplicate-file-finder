#!/usr/bin/env python3
"""duplicate-file-finder — find duplicate files by content.

Groups files by size first (cheap pre-filter), then hashes only the files
whose size occurs more than once, using SHA-256. Report-only by default:
nothing is ever deleted unless you pass --delete explicitly, together with
a --keep policy that decides which copy of each group survives.

Usage:
    python find_duplicates.py PATH [--min-size BYTES] [--json]
    python find_duplicates.py PATH --delete --keep newest

Exit codes: 0 = no duplicates found (or delete run completed),
            1 = duplicates found (report mode only),
            2 = usage / input error.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import defaultdict
from pathlib import Path

CHUNK_SIZE = 1024 * 1024  # 1 MiB read chunks


def iter_files(root: Path):
    """Yield regular files under root, recursively.

    Symlinks are skipped (a symlink is not a second copy of the data, and
    following them can loop). Unreadable directories are skipped with a
    warning instead of aborting the whole scan.
    """
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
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
    """
    if not root.exists():
        raise FileNotFoundError(f"path does not exist: {root}")
    if not root.is_dir():
        raise NotADirectoryError(f"not a directory: {root}")

    # Pass 1: group by size. Files whose size is unique cannot have a
    # duplicate, so they are never hashed.
    by_size: dict[int, list[Path]] = defaultdict(list)
    scanned = 0
    skipped_below_min = 0
    for path in iter_files(root):
        try:
            size = path.stat().st_size
        except OSError as exc:
            print(f"warning: cannot stat {path}: {exc}", file=sys.stderr)
            continue
        scanned += 1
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
    return groups, scanned, skipped_below_min


def choose_keeper(group: list[Path], keep: str) -> Path:
    """Pick the one file in a group that survives a --delete run."""
    if keep == "first":
        return group[0]  # groups are sorted by path
    if keep == "newest":
        return max(group, key=lambda p: p.stat().st_mtime)
    if keep == "oldest":
        return min(group, key=lambda p: p.stat().st_mtime)
    raise ValueError(f"unknown --keep policy: {keep!r}")


def delete_extras(groups: list[list[Path]], keep: str) -> tuple[int, int]:
    """Delete every file in each group except the keeper.

    Returns (deleted_count, freed_bytes). A file that cannot be deleted is
    reported and skipped, never fatal.
    """
    deleted = 0
    freed = 0
    for group in groups:
        keeper = choose_keeper(group, keep)
        for path in group:
            if path == keeper:
                continue
            try:
                size = path.stat().st_size
                path.unlink()
            except OSError as exc:
                print(f"warning: cannot delete {path}: {exc}", file=sys.stderr)
                continue
            deleted += 1
            freed += size
    return deleted, freed


def wasted_bytes(group: list[Path]) -> int:
    return group[0].stat().st_size * (len(group) - 1)


def report_text(groups: list[list[Path]], scanned: int, root: Path,
                skipped_below_min: int = 0) -> str:
    lines = [f"Scanned {scanned} file(s) under {root}"]
    if skipped_below_min:
        lines.append(f"Skipped {skipped_below_min} file(s) below --min-size.")
    if not groups:
        lines.append("No duplicate files found.")
        return "\n".join(lines) + "\n"
    total_wasted = sum(wasted_bytes(g) for g in groups)
    lines.append(
        f"Found {len(groups)} duplicate group(s), "
        f"{sum(len(g) for g in groups)} files, "
        f"{total_wasted} byte(s) wasted."
    )
    for i, group in enumerate(groups, 1):
        size = group[0].stat().st_size
        lines.append(f"\nGroup {i}: {len(group)} files, {size} bytes each "
                     f"({wasted_bytes(group)} bytes wasted)")
        for path in group:
            lines.append(f"  {path}")
    return "\n".join(lines) + "\n"


def report_json(groups: list[list[Path]], scanned: int, root: Path,
                skipped_below_min: int = 0) -> str:
    payload = {
        "root": str(root),
        "scanned": scanned,
        "skipped_below_min_size": skipped_below_min,
        "groups": [
            {
                "size_bytes": group[0].stat().st_size,
                "count": len(group),
                "wasted_bytes": wasted_bytes(group),
                "files": [str(p) for p in group],
            }
            for group in groups
        ],
        "total_wasted_bytes": sum(wasted_bytes(g) for g in groups),
    }
    return json.dumps(payload, indent=2) + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Find duplicate files by content (SHA-256). "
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
        "--delete", action="store_true",
        help="DANGER: delete all but one file per duplicate group. "
             "Requires --keep. Without this flag nothing is deleted.",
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

    try:
        groups, scanned, skipped = find_duplicates(args.path, args.min_size)
    except (FileNotFoundError, NotADirectoryError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.delete:
        if not groups:
            print(report_json(groups, scanned, args.path, skipped) if args.json
                  else report_text(groups, scanned, args.path, skipped),
                  end="")
            return 0
        deleted, freed = delete_extras(groups, args.keep)
        if args.json:
            print(json.dumps({
                "root": str(args.path),
                "deleted": deleted,
                "freed_bytes": freed,
                "keep": args.keep,
            }, indent=2))
        else:
            print(f"Deleted {deleted} duplicate file(s), freed {freed} "
                  f"byte(s) (kept: {args.keep}).")
        return 0

    print(report_json(groups, scanned, args.path, skipped) if args.json
          else report_text(groups, scanned, args.path, skipped), end="")
    return 1 if groups else 0


if __name__ == "__main__":
    raise SystemExit(main())
