#!/usr/bin/env python3
"""duplicate-file-finder — find duplicate files by content.

Groups files by size first (cheap pre-filter), then hashes only the files
whose size occurs more than once, using SHA-256. Report-only by default:
nothing is ever deleted unless you pass --delete explicitly, together with
a --keep policy that decides which copy of each group survives.

Usage:
    python find_duplicates.py PATH [--min-size SIZE] [--max-size SIZE]
        [--json] [--human-readable] [--exclude PATTERN ...] [--progress]
    python find_duplicates.py PATH --delete --keep newest
    python find_duplicates.py PATH --delete --keep first --trash
    python find_duplicates.py PATH --delete --keep-oldest
    python find_duplicates.py PATH --delete --keep-newest --trash
    python find_duplicates.py PATH --delete --keep first --delete-empty-dirs
    python find_duplicates.py PATH --delete --keep first --dry-run
    python find_duplicates.py PATH --hash-algo md5
    python find_duplicates.py PATH --csv report.csv
    python find_duplicates.py PATH --min-count 3
    python find_duplicates.py PATH --newer-than 7d
    python find_duplicates.py PATH --older-than 2024-01-01
    python find_duplicates.py PATH --newer-than 2024-01-01 --older-than 2025-01-01
    python find_duplicates.py PATH --same-name

SIZE accepts plain bytes (1024) or a suffix: B, KB, MB, GB, TB
(e.g. 1KB = 1024 bytes, 2.5MB = 2621440 bytes).

--newer-than / --older-than filter by modification time: only files
modified after (resp. before) the cutoff are scanned at all — the
rest are never grouped, reported, or deleted, and are counted as
skipped outside the time window. A cutoff is a date (2024-03-01,
local midnight at the start of that day), a date-time
(2024-03-01T12:30 or 2024-03-01T12:30:00, local time; an offset
like +07:00 or Z may follow), or a duration ago (30s, 15m, 24h, 7d,
2w — m is minutes): --newer-than 7d means "modified within the last
7 days", --older-than 7d means "modified more than 7 days ago".
Both flags together select a window; a file exactly at a cutoff is
outside it. An empty window (--newer-than at or after --older-than)
is a usage error.

The report is a size report: for every duplicate group it shows the size
of each copy, the group's total size (copies x size) and the bytes wasted
(copies - 1) x size, plus a Size report summary at the end with the total
wasted bytes across all groups. Pass --human-readable (-H) to show sizes
as KiB / MiB / GiB instead of raw byte counts.

--same-name narrows what counts as a duplicate: files are grouped
only when they have the same basename AND the same size AND the same
content hash. Identical content under different names (photo.jpg vs
photo (1).jpg) is not grouped, reported, or deleted. The basename
match is exact and case-sensitive — Photo.jpg and photo.jpg are
different names and are never grouped together — because on a
case-sensitive filesystem they are different files, and guessing
they were "the same name" could delete a copy the user meant to
keep distinct. It composes with --exclude, --min-size/--max-size,
--hash-algo, --min-count, --newer-than/--older-than, --csv and
--json (the JSON report carries "same_name": true), and with
--delete exactly like any other grouping: one keeper per group
survives under the --keep policy, so no group ever loses every copy.

Content is compared with SHA-256 by default (--hash-algo). The other
choices (md5, sha1, blake2b) trade strength for speed on very large
scans: md5 is the fastest and is fine here because files are grouped
by size first — a false duplicate would need two different files with
the same size AND the same digest. The JSON report names the algorithm
used, so a report always says how its groups were established.

Exit codes: 0 = no duplicates found (or delete run completed),
            1 = duplicates found (report mode only),
            2 = usage / input error.
"""

from __future__ import annotations

import argparse
import csv
import fnmatch
import hashlib
import json
import math
import os
import re
import shutil
import stat
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from send2trash import send2trash
except ImportError:  # optional dependency; fallback below handles it
    send2trash = None

__version__ = "1.13.0"

CHUNK_SIZE = 1024 * 1024  # 1 MiB read chunks

_SIZE_SUFFIXES = {
    "B": 1,
    "KB": 1024,
    "MB": 1024 ** 2,
    "GB": 1024 ** 3,
    "TB": 1024 ** 4,
}


def parse_size(value) -> int:
    """Parse a size like '1024', '1KB' or '2.5MB' into bytes.

    Plain numbers are bytes; a trailing B/KB/MB/GB/TB suffix (case
    insensitive) multiplies by the corresponding binary power, so 1KB
    is 1024 bytes and 1.5KB is 1536. Raises
    argparse.ArgumentTypeError for anything unparseable or negative,
    so argparse reports it as a usage error (exit code 2) instead of
    a traceback. Used as the `type` for --min-size and --max-size.
    """
    text = str(value).strip().upper()
    if not text:
        raise argparse.ArgumentTypeError(f"invalid size: {value!r}")
    multiplier = 1
    for suffix, factor in sorted(_SIZE_SUFFIXES.items(),
                                 key=lambda kv: -len(kv[0])):
        if text.endswith(suffix):
            multiplier = factor
            text = text[: -len(suffix)].strip()
            break
    try:
        number = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"invalid size: {value!r} (expected a number optionally "
            f"followed by B, KB, MB, GB or TB)") from None
    if not math.isfinite(number):
        # float("inf") / float("nan") parse fine, but int(inf) raises
        # OverflowError and int(nan) raises ValueError — and argparse
        # only converts ValueError (not OverflowError) into a usage
        # error, so --min-size inf used to crash with an uncaught
        # traceback instead of "error: argument --min-size: ...".
        raise argparse.ArgumentTypeError(
            f"invalid size: {value!r} (must be a finite number)")
    if number < 0:
        raise argparse.ArgumentTypeError(
            f"invalid size: {value!r} (must be >= 0)")
    result = number * multiplier
    if not math.isfinite(result):
        # A finite number times a TB multiplier can still overflow to
        # inf (e.g. 1e300TB); same clean error, not an OverflowError.
        raise argparse.ArgumentTypeError(
            f"invalid size: {value!r} (too large)")
    return int(result)


_DURATION_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*([smhdw])$", re.IGNORECASE)
_DURATION_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
_DATETIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}"
    r"(?:[T ]\d{2}:\d{2}(?::\d{2})?)?"
    r"(?:Z|[+-]\d{2}:\d{2})?$")
_TIME_FILTER_HELP = (
    "expected a date (2024-03-01), a date-time (2024-03-01T12:30, "
    "optionally with seconds and a +07:00/Z offset), or a duration "
    "ago (30s, 15m, 24h, 7d, 2w; m = minutes)")


def parse_time_filter(value, now: datetime | None = None) -> float:
    """Parse a --newer-than / --older-than value into a Unix timestamp.

    Three forms (see the module docstring): a date ``YYYY-MM-DD``
    (local midnight at the start of that day), a date-time
    ``YYYY-MM-DDTHH:MM[:SS]`` in local time (a space may replace the
    ``T``; an offset ``+07:00`` or ``Z`` may follow), or a duration
    ago — a number plus ``s``/``m``/``h``/``d``/``w`` (seconds,
    minutes, hours, days, weeks), subtracted from ``now`` (the
    current time when not given; injectable for tests).

    Raises argparse.ArgumentTypeError for anything else — a bad
    calendar date (2024-02-30), a negative or unit-less duration, an
    unknown unit (7y, 1month), free text — so argparse reports a
    clean usage error (exit 2) instead of a traceback or, worse, a
    silently wrong cutoff. Used as the `type` for both flags.
    """
    text = str(value).strip()
    match = _DURATION_RE.match(text)
    if match is not None:
        amount = float(match.group(1))
        seconds = amount * _DURATION_SECONDS[match.group(2).lower()]
        if not math.isfinite(seconds) or seconds > 10000 * 366 * 86400:
            raise argparse.ArgumentTypeError(
                f"invalid time filter: {value!r} (duration too large)")
        base = now if now is not None else datetime.now(timezone.utc)
        try:
            return (base - timedelta(seconds=seconds)).timestamp()
        except (OverflowError, OSError, ValueError):
            raise argparse.ArgumentTypeError(
                f"invalid time filter: {value!r} (duration too large)"
            ) from None
    if _DATETIME_RE.match(text):
        iso = text.replace(" ", "T", 1)
        if iso.endswith("Z"):
            iso = iso[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(iso)
        except ValueError:
            raise argparse.ArgumentTypeError(
                f"invalid time filter: {value!r} "
                f"(not a real calendar date/time)") from None
        if parsed.tzinfo is None:
            # Naive = local time, like every other timestamp this
            # tool shows. astimezone() attaches the local zone.
            parsed = parsed.astimezone()
        try:
            return parsed.timestamp()
        except (OverflowError, OSError, ValueError):
            raise argparse.ArgumentTypeError(
                f"invalid time filter: {value!r} (out of range)"
            ) from None
    raise argparse.ArgumentTypeError(
        f"invalid time filter: {value!r} ({_TIME_FILTER_HELP})")


def format_time_filter(timestamp: float | None) -> str | None:
    """A cutoff timestamp as local ISO text, for reports (None stays)."""
    if timestamp is None:
        return None
    return datetime.fromtimestamp(timestamp).astimezone().isoformat(
        timespec="seconds")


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


HASH_ALGOS = ("sha256", "sha1", "md5", "blake2b")


def hash_of(path: Path, algo: str = "sha256") -> str | None:
    """Hex digest of a file with hash algorithm *algo*, or None if it
    cannot be read.

    ``hashlib.new(..., usedforsecurity=False)`` keeps md5 usable on
    systems where OpenSSL is in FIPS mode (there md5 is refused for
    security uses, but content comparison is not one — and the size
    pre-filter means a false duplicate would need the same size AND
    the same digest). An unknown algorithm raises ValueError with the
    supported names instead of hashlib's terse message.
    """
    try:
        digest = hashlib.new(algo, usedforsecurity=False)
    except ValueError:
        raise ValueError(
            f"unknown hash algorithm {algo!r}; expected one of: "
            + ", ".join(HASH_ALGOS)) from None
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


def sha256_of(path: Path) -> str | None:
    """SHA-256 hex digest of a file, or None if it cannot be read."""
    return hash_of(path, "sha256")


def _normalize_exclude(exclude) -> list[str]:
    """Flatten --exclude values into a list of glob patterns.

    Accepts None, a single string, or an iterable of strings; each string
    may itself hold several comma-separated patterns. Empty entries are
    dropped.
    """
    if exclude is None:
        return []
    if isinstance(exclude, str):
        exclude = [exclude]
    patterns: list[str] = []
    for value in exclude:
        patterns.extend(p.strip() for p in str(value).split(","))
    return [p for p in patterns if p]


def _is_excluded(rel: Path, patterns: list[str]) -> bool:
    """True if rel (path relative to the scan root) matches any pattern.

    A pattern matches when it matches the relative path, the file's
    basename, any parent directory name, or a leading directory of the
    relative path — so `*.log` skips logs at any depth, `node_modules`
    skips that whole directory tree, and `sub/*.tmp` skips .tmp files
    directly under sub/. `*` crosses directory separators, so `**`
    behaves the same way. Matching is case-sensitive.
    """
    posix = rel.as_posix()
    for pattern in patterns:
        pat = pattern.strip().rstrip("/")
        if not pat:
            continue
        if fnmatch.fnmatchcase(posix, pat):
            return True
        if fnmatch.fnmatchcase(rel.name, pat):
            return True
        if any(fnmatch.fnmatchcase(part, pat) for part in rel.parts[:-1]):
            return True
        if posix == pat or posix.startswith(pat + "/"):
            return True
    return False


def find_duplicates(root: Path, min_size: int = 0, max_size: int | None = None,
                    exclude=None, progress: bool = False,
                    hash_algo: str = "sha256", min_count: int = 2,
                    newer_than: float | None = None,
                    older_than: float | None = None,
                    same_name: bool = False):
    """Return a list of duplicate groups.

    Each group is a list of Path objects with identical content, sorted by
    path for deterministic output. Groups are ordered by wasted bytes
    (size * (count - 1)) descending, largest waste first.

    `exclude` is an optional list of glob patterns (each may also be a
    comma-separated string): files whose path relative to the root
    matches a pattern are skipped entirely — they are never hashed,
    grouped, reported, or deleted.

    `hash_algo` is the content hash (one of HASH_ALGOS, default
    "sha256"): the size pre-filter means only same-size files are ever
    hashed, so a weaker/faster algorithm only has to separate files
    that already share a size.

    `min_count` (default 2) is the smallest group reported: only
    groups with at least that many copies are returned, so
    `min_count=3` ignores mere pairs entirely — they are not reported
    and, in a --delete run, not touched. It must be >= 2 (a group of
    one is not a duplicate); anything smaller raises ValueError.

    With `progress=True`, progress lines are printed to stderr while the
    scan runs (every 200 files scanned, every 50 files hashed), so a
    large scan shows it is still working instead of sitting silent.
    Progress never goes to stdout, so `--json` output stays parseable.

    `newer_than` / `older_than` are Unix-timestamp cutoffs on the
    modification time (see parse_time_filter for the CLI forms):
    only files with mtime strictly after `newer_than` and strictly
    before `older_than` are scanned; the rest are counted as
    skipped outside the time window and never grouped, reported, or
    deleted. Both together select a window, which must not be empty
    (newer_than < older_than) — an empty window raises ValueError
    instead of silently matching nothing.

    With `same_name=True` (--same-name) a group additionally requires
    an identical basename, matched exactly and case-sensitively:
    same size and same hash under a different name is not a
    duplicate for this run and is never grouped, reported, or
    deleted.

    Returns (groups, scanned, skipped_below_min, skipped_hardlinks,
    skipped_excluded, skipped_non_regular, skipped_above_max,
    skipped_outside_time_window).
    Files larger than `max_size` (when given) are skipped the same way
    files smaller than `min_size` are, and counted separately.
    Hard links to an already-seen inode are skipped, not reported: two
    names for the same inode are one file, not two copies, and removing
    one frees no disk space. Non-regular files (FIFOs, sockets, device
    nodes) are skipped, not reported: hashing one would mean opening it
    for reading, and opening a FIFO blocks until a writer appears, so
    scanning a directory with a FIFO used to hang the whole run.
    """
    if min_count < 2:
        raise ValueError(f"min_count must be >= 2, got {min_count!r}")
    if (newer_than is not None and older_than is not None
            and newer_than >= older_than):
        raise ValueError(
            "empty time window: --newer-than must be before "
            "--older-than")
    if not root.exists():
        raise FileNotFoundError(f"path does not exist: {root}")
    if not root.is_dir():
        raise NotADirectoryError(f"not a directory: {root}")

    # Probe that the root directory can actually be listed. os.walk
    # reports a listing failure through onerror and then yields
    # nothing, so an unreadable root used to scan "successfully" with
    # zero files and print "No duplicate files found." with exit 0 —
    # a clean bill of health for a tree that was never looked at.
    # Opening the directory here fails fast with the real error
    # (e.g. PermissionError) instead; main() turns it into exit 2.
    with os.scandir(root):
        pass

    exclude_patterns = _normalize_exclude(exclude)

    # Pass 1: group by size. Files whose size is unique cannot have a
    # duplicate, so they are never hashed.
    # With --same-name the pre-filter bucket is (size, basename), so
    # same-content files under different names are never even hashed
    # together, and the min_count pruning below stays exact.
    by_size: dict[tuple[int, str], list[Path]] = defaultdict(list)
    seen_inodes: set[tuple[int, int]] = set()
    scanned = 0
    skipped_below_min = 0
    skipped_hardlinks = 0
    skipped_excluded = 0
    skipped_non_regular = 0
    skipped_above_max = 0
    skipped_outside_time_window = 0
    for path in iter_files(root):
        if exclude_patterns:
            try:
                rel = path.relative_to(root)
            except ValueError:
                rel = path
            if _is_excluded(rel, exclude_patterns):
                skipped_excluded += 1
                continue
        try:
            st = path.stat()
        except OSError as exc:
            print(f"warning: cannot stat {path}: {exc}", file=sys.stderr)
            continue
        scanned += 1
        if progress and scanned % 200 == 0:
            print(f"progress: scanned {scanned} files...", file=sys.stderr)
        if not stat.S_ISREG(st.st_mode):
            skipped_non_regular += 1
            print(f"warning: skipping non-regular file {path}",
                  file=sys.stderr)
            continue
        if ((newer_than is not None and st.st_mtime <= newer_than)
                or (older_than is not None
                    and st.st_mtime >= older_than)):
            # Outside the --newer-than/--older-than window (a file
            # exactly at a cutoff is outside): never grouped,
            # reported, or deleted, exactly like the size filters.
            skipped_outside_time_window += 1
            continue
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
        if max_size is not None and size > max_size:
            skipped_above_max += 1
            continue
        by_size[(size, path.name if same_name else "")].append(path)

    # Pass 2: hash only the size-collision candidates.
    by_hash: dict[tuple[int, str, str], list[Path]] = defaultdict(list)
    hashed = 0
    for (size, name), paths in by_size.items():
        # A size bucket smaller than min_count can never yield a
        # group of min_count copies, so don't hash it at all.
        if len(paths) < min_count:
            continue
        for path in paths:
            digest = hash_of(path, hash_algo)
            if digest is None:
                continue
            hashed += 1
            if progress and hashed % 50 == 0:
                print(f"progress: hashed {hashed} files...",
                      file=sys.stderr)
            by_hash[(size, digest, name)].append(path)

    # Groups are ordered by wasted bytes, largest first. The size is
    # already known — it is the first half of the by_hash key — so sort
    # by it directly instead of re-statting a group member: a file that
    # was deleted or replaced after hashing used to crash the whole run
    # with a traceback from the sort key (and wasted a stat call per
    # group for no reason).
    sized_groups = [
        (size, sorted(paths))
        for (size, _digest, _name), paths in by_hash.items()
        if len(paths) >= min_count
    ]
    sized_groups.sort(
        key=lambda item: item[0] * (len(item[1]) - 1), reverse=True)
    groups = [paths for _size, paths in sized_groups]
    return (groups, scanned, skipped_below_min, skipped_hardlinks,
            skipped_excluded, skipped_non_regular, skipped_above_max,
            skipped_outside_time_window)


def choose_keeper(group: list[Path], keep: str) -> Path:
    """Pick the one file in a group that survives a --delete run.

    Members that disappeared between the scan and the delete run
    (deleted by another process, or by an earlier --delete step) are
    ignored instead of crashing the run. A member replaced by a
    directory or a symlink counts as disappeared too: it exists, so
    the old exists()-only check happily picked it as the keeper and
    remove_extras then deleted every real remaining copy, leaving a
    directory (or a link to somewhere else) as the group's only
    "survivor". Only a regular, non-symlink file can be the keeper: for 'newest'/'oldest' the
    old code statted every member blindly, so one deleted copy made
    the whole run die with a FileNotFoundError traceback; and for
    'first' the old code returned group[0] even when it was gone, so
    no surviving file matched the keeper and remove_extras deleted
    every remaining copy of the group. Only when no member survives
    at all is group[0] returned, and then remove_extras finds nothing
    left to delete.
    """
    if keep == "first":
        # Groups are sorted by path; the first surviving member wins.
        for path in group:
            if not path.is_symlink() and path.is_file():
                return path
        return group[0]
    statted: list[tuple[Path, float]] = []
    for path in group:
        if path.is_symlink():
            continue  # replaced by a symlink; not a surviving copy
        try:
            st = path.stat()
        except OSError:
            continue  # member deleted mid-run; ignore it
        if not stat.S_ISREG(st.st_mode):
            continue  # replaced by a directory/FIFO/...; not a copy
        statted.append((path, st.st_mtime))
    if not statted:
        return group[0]
    if keep == "newest":
        return max(statted, key=lambda item: item[1])[0]
    if keep == "oldest":
        return min(statted, key=lambda item: item[1])[0]
    raise ValueError(f"unknown --keep policy: {keep!r}")


def keeper_info(group: list[Path], keep: str) -> tuple[Path, str]:
    """Return (keeper, reason) for a group under policy *keep*.

    The keeper is the file choose_keeper() picks; the reason says why
    it survived, so reports can show which copy is kept and why:
    "first path alphabetically" for 'first', or "newest/oldest by
    modification time (YYYY-MM-DDTHH:MM:SS)" with the keeper's local
    mtime for the time-based policies. A keeper that vanished between
    the scan and now (choose_keeper falls back to group[0] when no
    member survives) still gets a reason, without a timestamp it
    cannot supply.
    """
    keeper = choose_keeper(group, keep)
    if keep == "first":
        return keeper, "first path alphabetically"
    try:
        mtime = keeper.stat().st_mtime
    except OSError:
        return keeper, f"{keep} by modification time (file is gone)"
    when = datetime.fromtimestamp(mtime).strftime("%Y-%m-%dT%H:%M:%S")
    return keeper, f"{keep} by modification time ({when})"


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
    # DeletionDate is LOCAL time: the trash spec's readers interpret
    # the value as local time, so the old code's UTC timestamp showed
    # a deletion 7 hours in the past on a WIB machine (and the entry
    # sorted wrongly in file managers that order by deletion date).
    try:
        (trash_info / f"{dest_name}.trashinfo").write_text(
            "[Trash Info]\n"
            f"Path={path.resolve()}\n"
            "DeletionDate="
            f"{datetime.now().astimezone().strftime('%Y-%m-%dT%H:%M:%S')}\n",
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


def plan_removal(groups: list[list[Path]], keep: str,
                 trash: bool = False) -> tuple[list[Path], int, int]:
    """What remove_extras() would do, without touching anything.

    Returns (extras, freed_bytes, trashed_bytes): extras is the list of
    paths that would be removed; with trash=True they count as trashed
    instead of freed, exactly like remove_extras(). A file that
    vanished between the scan and now is warned about and left out,
    mirroring remove_extras() skipping it. Used by --dry-run.
    """
    extras: list[Path] = []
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
            extras.append(path)
            if trash:
                trashed += size
            else:
                freed += size
    return extras, freed, trashed


def plan_empty_dirs(root: Path,
                    removed_files: list[Path]) -> list[Path]:
    """Directories remove_empty_dirs() would remove after deleting
    *removed_files*, without removing anything.

    Same rule as remove_empty_dirs(): deepest first, a directory counts
    when every entry left in it is a removed file or a subdirectory that
    would itself be removed; the scan root itself is never removed.
    Used by --dry-run with --delete-empty-dirs.
    """
    removed = set(removed_files)
    would_empty: set[Path] = set()
    result: list[Path] = []
    for dirpath, _dirnames, _filenames in os.walk(root, topdown=False):
        path = Path(dirpath)
        if path == root:
            continue
        try:
            entries = list(path.iterdir())
        except OSError as exc:
            print(f"warning: cannot list directory {path}: {exc}",
                  file=sys.stderr)
            continue
        if all(entry in removed or entry in would_empty
               for entry in entries):
            would_empty.add(path)
            result.append(path)
    return result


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


def _group_size(group: list[Path]) -> int:
    """Size of one copy in a duplicate group.

    All copies in a group are byte-identical, so they all have the same
    size — stat any member that still exists. A file can disappear
    between the scan and the report (deleted by another process, or by
    an earlier --delete step), and statting group[0] blindly used to
    crash the whole report with FileNotFoundError; trying each member
    in turn fixes that. Only if every member is gone is 0 returned,
    with a warning.
    """
    for path in group:
        try:
            return path.stat().st_size
        except OSError:
            continue
    print(f"warning: all files in duplicate group {group} are gone; "
          f"reporting size 0", file=sys.stderr)
    return 0


def remove_empty_dirs(root: Path) -> int:
    """Remove empty directories under root, deepest first.

    Used after a --delete run: deleting the last file in a directory
    leaves an empty folder behind, and a tree full of them is clutter.
    Walks bottom-up so a directory that only becomes empty once its
    empty subdirectories are gone is removed too. The scan root itself
    is never removed, even if it ends up empty, and a directory that
    cannot be removed (not empty, permission denied) is warned about
    and skipped, never fatal. Symlinked directories are never
    descended into by os.walk and never removed.

    Returns the number of directories removed.
    """
    removed = 0
    for dirpath, _dirnames, _filenames in os.walk(root, topdown=False):
        path = Path(dirpath)
        if path == root:
            continue
        try:
            if not any(path.iterdir()):
                path.rmdir()
                removed += 1
        except OSError as exc:
            print(f"warning: cannot remove empty directory {path}: {exc}",
                  file=sys.stderr)
    return removed


def wasted_bytes(group: list[Path]) -> int:
    """Bytes wasted by a group: (copies - 1) x file size."""
    return _group_size(group) * (len(group) - 1)


def total_bytes(group: list[Path]) -> int:
    """Total bytes of all copies in a group: copies x file size."""
    return _group_size(group) * len(group)


def report_text(groups: list[list[Path]], scanned: int, root: Path,
                skipped_below_min: int = 0,
                skipped_hardlinks: int = 0,
                skipped_excluded: int = 0,
                skipped_non_regular: int = 0,
                skipped_above_max: int = 0,
                human_readable: bool = False,
                keep: str = "first",
                min_count: int = 2,
                skipped_outside_time_window: int = 0,
                same_name: bool = False) -> str:
    """Human-readable report, including a per-group size report.

    Each group line shows the size of one copy, the group's total size
    (copies x size) and the bytes wasted ((copies - 1) x size). The
    Size report section at the end repeats the per-group numbers in a
    compact table and gives the grand totals.

    Each group also names the copy that would survive a --delete run
    under the *keep* policy ("kept: <path> (<reason>)"), so the report
    itself says which file is kept and why before anything is deleted.
    """
    if human_readable:
        fmt = format_bytes
    else:
        fmt = lambda n: f"{n} byte(s)"  # noqa: E731 - tiny local formatter
    lines = [f"Scanned {scanned} file(s) under {root}"]
    if skipped_below_min:
        lines.append(f"Skipped {skipped_below_min} file(s) below --min-size.")
    if skipped_above_max:
        lines.append(f"Skipped {skipped_above_max} file(s) above --max-size.")
    if skipped_outside_time_window:
        lines.append(f"Skipped {skipped_outside_time_window} file(s) "
                     f"outside the --newer-than/--older-than time window.")
    if skipped_hardlinks:
        lines.append(f"Skipped {skipped_hardlinks} hard link(s) (same file "
                     f"as a path already scanned).")
    if skipped_excluded:
        lines.append(f"Skipped {skipped_excluded} file(s) excluded by "
                     f"--exclude.")
    if skipped_non_regular:
        lines.append(f"Skipped {skipped_non_regular} non-regular file(s) "
                     f"(FIFOs, sockets, device files).")
    if min_count > 2:
        lines.append(f"Only groups with at least {min_count} copies "
                     f"are shown (--min-count {min_count}).")
    if same_name:
        lines.append("Only same-name duplicates are shown "
                     "(--same-name: identical basename, exact and "
                     "case-sensitive, plus identical content).")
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
        size = _group_size(group)
        lines.append(f"\nGroup {i}: {len(group)} files, {fmt(size)} each, "
                     f"{fmt(total_bytes(group))} total "
                     f"({fmt(wasted_bytes(group))} wasted)")
        for path in group:
            lines.append(f"  {path}")
        keeper, reason = keeper_info(group, keep)
        lines.append(f"  kept: {keeper} ({reason})")
    lines.append("\nSize report")
    for i, group in enumerate(groups, 1):
        size = _group_size(group)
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
                skipped_hardlinks: int = 0,
                skipped_excluded: int = 0,
                skipped_non_regular: int = 0,
                skipped_above_max: int = 0,
                hash_algo: str = "sha256",
                keep: str = "first",
                min_count: int = 2,
                skipped_outside_time_window: int = 0,
                newer_than: float | None = None,
                older_than: float | None = None,
                same_name: bool = False) -> str:
    json_groups = []
    for group in groups:
        keeper, reason = keeper_info(group, keep)
        json_groups.append({
            "size_bytes": _group_size(group),
            "size_human": format_bytes(_group_size(group)),
            "count": len(group),
            "total_bytes": total_bytes(group),
            "total_bytes_human": format_bytes(total_bytes(group)),
            "wasted_bytes": wasted_bytes(group),
            "wasted_bytes_human": format_bytes(wasted_bytes(group)),
            "files": [str(p) for p in group],
            # Which copy a --delete run would keep under the keep
            # policy, and why: "kept" is the surviving path,
            # "kept_policy" the policy name, "kept_reason" the
            # human-readable justification.
            "kept": str(keeper),
            "kept_policy": keep,
            "kept_reason": reason,
        })
    payload = {
        "root": str(root),
        "scanned": scanned,
        "hash_algo": hash_algo,
        "min_count": min_count,
        "same_name": same_name,
        "skipped_below_min_size": skipped_below_min,
        "skipped_above_max_size": skipped_above_max,
        "skipped_hardlinks": skipped_hardlinks,
        "skipped_excluded": skipped_excluded,
        "skipped_non_regular": skipped_non_regular,
        "skipped_outside_time_window": skipped_outside_time_window,
        "newer_than": format_time_filter(newer_than),
        "older_than": format_time_filter(older_than),
        "groups": json_groups,
        "total_wasted_bytes": sum(wasted_bytes(g) for g in groups),
        "total_wasted_bytes_human": format_bytes(
            sum(wasted_bytes(g) for g in groups)),
        "total_duplicate_bytes": sum(total_bytes(g) for g in groups),
        "total_duplicate_bytes_human": format_bytes(
            sum(total_bytes(g) for g in groups)),
    }
    return json.dumps(payload, indent=2) + "\n"


CSV_COLUMNS = ["group_id", "path", "size_bytes", "hash", "status"]


def build_csv_rows(groups: list[list[Path]], keep: str,
                   hash_algo: str = "sha256") -> list[dict]:
    """One row per duplicate file for --csv: group id, path, size, the
    content hash, and the file's status under the *keep* policy
    ("kept" for the surviving copy, "duplicate" for the rest).

    Files are hashed here, before any --delete run removes them, so
    the hash column survives deletion; that means a --csv run hashes
    each duplicate file a second time (once for the scan, once for the
    CSV) — only when --csv is used. A file that cannot be hashed gets
    an empty hash instead of breaking the export. The "path" value is
    kept as a Path so callers can re-check it after a delete run.
    """
    rows: list[dict] = []
    for group_id, group in enumerate(groups, 1):
        keeper = choose_keeper(group, keep)
        size = _group_size(group)
        for path in group:
            digest = hash_of(path, hash_algo) or ""
            rows.append({
                "group_id": group_id,
                "path": path,
                "size_bytes": size,
                "hash": digest,
                "status": "kept" if path == keeper else "duplicate",
            })
    return rows


def write_csv_report(csv_path, rows: list[dict]) -> bool:
    """Write *rows* (from build_csv_rows) to *csv_path* as CSV with the
    header group_id,path,size_bytes,hash,status. Returns True on
    success; on failure it prints the error and returns False instead
    of raising, so the caller can decide the exit code. An empty
    report (no duplicate groups) still writes the header row.
    """
    try:
        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(CSV_COLUMNS)
            for row in rows:
                writer.writerow([row["group_id"], str(row["path"]),
                                 row["size_bytes"], row["hash"],
                                 row["status"]])
    except OSError as exc:
        print(f"error: cannot write CSV report to {csv_path}: {exc}",
              file=sys.stderr)
        return False
    return True


def csv_path_collision(csv_path, groups: list[list[Path]]) -> Path | None:
    """The duplicate file *csv_path* would overwrite, or None.

    Writing the CSV report truncates its target, so pointing --csv at
    a file in a duplicate group destroys that copy — and with
    --delete, pointing it at the keeper used to delete every other
    copy first and then overwrite the survivor with the report,
    losing the content entirely while claiming it was "kept".
    Symlinks are resolved and hard links are caught by comparing
    (device, inode), so an alias of a group member collides too.
    """
    target = Path(csv_path)
    try:
        resolved = target.resolve()
    except OSError:
        resolved = target.absolute()
    target_inode = None
    try:
        st = target.stat()
        target_inode = (st.st_dev, st.st_ino)
    except OSError:
        pass
    for group in groups:
        for path in group:
            try:
                if path.resolve() == resolved:
                    return path
            except OSError:
                if path.absolute() == resolved:
                    return path
            if target_inode is not None:
                try:
                    st = path.stat()
                except OSError:
                    continue
                if (st.st_dev, st.st_ino) == target_inode:
                    return path
    return None


def csv_path_problem(csv_path) -> str | None:
    """Why --csv *csv_path* cannot be written, or None if it can.

    Checked BEFORE the scan and any --delete run. Writing the report
    happens after deletion (the status column records what the run
    did), so an unwritable --csv path — a missing parent directory,
    a directory as the target, a read-only location — used to be
    discovered only after the duplicates were already deleted: the
    run exited 2 with "cannot write CSV report" over a deletion it
    had already performed. This preflight refuses up front instead;
    it cannot catch every race (permissions can still change), so
    write_csv_report keeps its own error handling.
    """
    target = Path(csv_path)
    if target.is_dir():
        return f"--csv path {csv_path} is a directory"
    parent = target.parent
    if not parent.exists():
        return (f"--csv path {csv_path} cannot be written: "
                f"parent directory {parent} does not exist")
    if not parent.is_dir():
        return (f"--csv path {csv_path} cannot be written: "
                f"{parent} is not a directory")
    if target.exists() and not os.access(target, os.W_OK):
        return f"--csv path {csv_path} is not writable"
    if not os.access(parent, os.W_OK | os.X_OK):
        return (f"--csv path {csv_path} cannot be written: "
                f"directory {parent} is not writable")
    return None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Find duplicate files by content (SHA-256) and report "
                    "the disk space they waste, per group and in total. "
                    "Report-only by default; use --delete to remove extras."
    )
    parser.add_argument("path", type=Path, help="directory to scan")
    parser.add_argument(
        "--min-size", type=parse_size, default=0, metavar="SIZE",
        help="ignore files smaller than SIZE (default: 0, i.e. include "
             "empty files). SIZE is bytes, or a number with a B, KB, MB, "
             "GB or TB suffix, e.g. 1024, 1KB, 2.5MB.",
    )
    parser.add_argument(
        "--max-size", type=parse_size, default=None, metavar="SIZE",
        help="ignore files larger than SIZE. Same format as --min-size: "
             "bytes, or a number with a B, KB, MB, GB or TB suffix, "
             "e.g. 10MB. Useful to skip huge files (VM images, videos) "
             "and only dedupe the small stuff. Combine with --min-size "
             "to scan a size window; --max-size must be >= --min-size.",
    )
    parser.add_argument(
        "--min-count", type=int, default=2, metavar="N",
        help="only report duplicate groups with at least N copies "
             "(default: 2, i.e. every group). N must be >= 2. "
             "--min-count 3 ignores mere pairs: they are absent from "
             "the text, --json and --csv reports, and a --delete run "
             "leaves them completely untouched.",
    )
    parser.add_argument(
        "--same-name", action="store_true",
        help="only group files that also share the exact same "
             "basename (case-sensitive: Photo.jpg and photo.jpg are "
             "different names), on top of the same size and content "
             "hash. Identical content under different names is not "
             "grouped, reported, or deleted. Composes with --exclude, "
             "--min-size/--max-size, --hash-algo, --min-count, "
             "--newer-than/--older-than, --csv, --json and --delete "
             "(one keeper per group still survives under --keep).",
    )
    parser.add_argument(
        "--newer-than", type=parse_time_filter, default=None,
        metavar="WHEN",
        help="only scan files modified after WHEN; older files are "
             "skipped entirely (never grouped, reported, or deleted) "
             "and counted as outside the time window. WHEN is a date "
             "(2024-03-01, local midnight), a date-time "
             "(2024-03-01T12:30, optionally with seconds and a "
             "+07:00/Z offset), or a duration ago (30s, 15m, 24h, 7d, "
             "2w; m = minutes) — so --newer-than 7d scans only files "
             "modified within the last 7 days. A file exactly at the "
             "cutoff is outside the window. Combines with "
             "--older-than to select a window.",
    )
    parser.add_argument(
        "--older-than", type=parse_time_filter, default=None,
        metavar="WHEN",
        help="only scan files modified before WHEN; newer files are "
             "skipped entirely (never grouped, reported, or deleted) "
             "and counted as outside the time window. Same WHEN "
             "formats as --newer-than: a date (2024-03-01), a "
             "date-time (2024-03-01T12:30), or a duration ago (30s, "
             "15m, 24h, 7d, 2w; m = minutes) — so --older-than 7d "
             "scans only files modified more than 7 days ago. A file "
             "exactly at the cutoff is outside the window. Combines "
             "with --newer-than; --newer-than must be before "
             "--older-than or the window is empty (usage error).",
    )
    parser.add_argument(
        "--exclude", "-e", action="append", default=None,
        metavar="PATTERN",
        help="skip files matching this glob pattern (relative path or "
             "basename, e.g. '*.log', 'node_modules', 'sub/*.tmp'). "
             "Repeatable, and each value may hold several patterns "
             "separated by commas. Excluded files never appear in "
             "duplicate groups, size reports, or --delete runs. "
             "Matching is case-sensitive; '*' crosses directories.",
    )
    parser.add_argument(
        "--progress", action="store_true",
        help="print progress to stderr while scanning (every 200 files "
             "scanned, every 50 files hashed), so a large scan shows it "
             "is still working. Never affects stdout, so --json output "
             "stays parseable.",
    )
    parser.add_argument(
        "--hash-algo", choices=list(HASH_ALGOS), default="sha256",
        metavar="ALGO",
        help="content hash for comparing files: sha256 (default), "
             "sha1, md5 or blake2b. md5 is the fastest on very large "
             "scans and is safe here because files are grouped by size "
             "first — a false duplicate would need the same size AND "
             "the same digest. The --json report names the algorithm "
             "used.",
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
        "--csv", default=None, metavar="FILE",
        help="also write the duplicate report as CSV to FILE: one row "
             "per duplicate file with group_id, path, size_bytes, hash "
             "and status. In report mode the status is kept (the copy "
             "that would survive a --delete run under the keep policy) "
             "or duplicate; with --delete --dry-run it is kept or "
             "would_delete (would_trash with --trash); after a real "
             "--delete run it is kept, deleted / trashed, failed (the "
             "file could not be removed and is still there) or gone "
             "(it vanished before the run). Composes with --json, "
             "--human-readable and --delete; the text/JSON report still "
             "goes to stdout. Files are hashed once more for the CSV, "
             "so only use it when you need the export.",
    )
    parser.add_argument(
        "--delete", action="store_true",
        help="DANGER: delete all but one file per duplicate group. "
             "Requires --keep. Without this flag nothing is deleted.",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="with --delete, show what would be deleted (which files, "
             "how many bytes freed or trashed, which empty directories "
             "would be removed) without deleting anything. "
             "Requires --delete.",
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
        "--delete-empty-dirs", action="store_true",
        help="with --delete, also remove directories left empty after "
             "the duplicates are removed (deepest first, so a parent "
             "that only becomes empty once its subdirectories are gone "
             "is removed too). The scanned directory itself is never "
             "removed. Non-empty directories are left alone. "
             "Requires --delete.",
    )
    parser.add_argument(
        "--keep", choices=["first", "newest", "oldest"], default=None,
        metavar="POLICY",
        help="which copy survives a --delete run: 'first' (alphabetically "
             "first path, the default), 'newest' (latest mtime) or "
             "'oldest' (earliest mtime). The --keep-oldest / --keep-newest "
             "flags are shorthands for --keep oldest / --keep newest and "
             "cannot be combined with --keep or with each other.",
    )
    parser.add_argument(
        "--keep-oldest", action="store_true",
        help="shorthand for --keep oldest: keep the oldest copy (by "
             "modification time) in each group and delete the rest. "
             "Requires --delete; cannot be combined with --keep-newest "
             "or --keep.",
    )
    parser.add_argument(
        "--keep-newest", action="store_true",
        help="shorthand for --keep newest: keep the newest copy (by "
             "modification time) in each group and delete the rest. "
             "Requires --delete; cannot be combined with --keep-oldest "
             "or --keep.",
    )
    parser.add_argument(
        "--version", action="version",
        version=f"%(prog)s {__version__}",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.min_count < 2:
        print("error: --min-count must be >= 2 "
              "(a group of one is not a duplicate)", file=sys.stderr)
        return 2
    if args.min_size < 0:
        print("error: --min-size must be >= 0", file=sys.stderr)
        return 2
    if args.max_size is not None and args.max_size < 0:
        print("error: --max-size must be >= 0", file=sys.stderr)
        return 2
    if (args.max_size is not None
            and args.max_size < args.min_size):
        print("error: --max-size must be >= --min-size "
              f"({args.min_size} byte(s))", file=sys.stderr)
        return 2
    if (args.newer_than is not None and args.older_than is not None
            and args.newer_than >= args.older_than):
        print("error: --newer-than must be before --older-than "
              "(the time window would be empty)", file=sys.stderr)
        return 2
    if args.csv:
        problem = csv_path_problem(args.csv)
        if problem is not None:
            # Refuse before scanning or deleting anything: the CSV
            # is written after a --delete run, so discovering an
            # unwritable path then would report an error over a
            # deletion that already happened.
            print(f"error: {problem}", file=sys.stderr)
            return 2
    if args.trash and not args.delete:
        print("error: --trash requires --delete", file=sys.stderr)
        return 2
    if args.dry_run and not args.delete:
        print("error: --dry-run requires --delete "
              "(it previews a --delete run)", file=sys.stderr)
        return 2
    if args.delete_empty_dirs and not args.delete:
        print("error: --delete-empty-dirs requires --delete",
              file=sys.stderr)
        return 2
    if args.keep_oldest and args.keep_newest:
        print("error: --keep-oldest and --keep-newest cannot be used "
              "together", file=sys.stderr)
        return 2
    if (args.keep_oldest or args.keep_newest) and args.keep is not None:
        print("error: --keep-oldest/--keep-newest cannot be combined "
              "with --keep", file=sys.stderr)
        return 2
    if (args.keep_oldest or args.keep_newest) and not args.delete:
        which = "--keep-oldest" if args.keep_oldest else "--keep-newest"
        print(f"error: {which} requires --delete", file=sys.stderr)
        return 2
    if args.delete and args.keep is None \
            and not args.keep_oldest and not args.keep_newest:
        # The --delete help and the README both say --delete requires
        # --keep, but the old code silently defaulted to 'first' here,
        # so `--delete` with no keep policy at all permanently deleted
        # files under a policy the user never chose. Deletion is the
        # one irreversible action this tool does, so it now refuses
        # instead of guessing which copy survives.
        print("error: --delete requires --keep, --keep-oldest or "
              "--keep-newest (choose which copy survives)",
              file=sys.stderr)
        return 2

    # Effective keeper policy: the flags are shorthands for --keep
    # oldest / --keep newest; --keep on its own wins when no flag is
    # given; otherwise the default is 'first'.
    if args.keep_oldest:
        keep = "oldest"
    elif args.keep_newest:
        keep = "newest"
    else:
        keep = args.keep or "first"

    try:
        (groups, scanned, skipped, skipped_links, skipped_excluded,
         skipped_non_regular, skipped_above_max,
         skipped_outside_time_window) = find_duplicates(
            args.path, args.min_size, max_size=args.max_size,
            exclude=args.exclude, progress=args.progress,
            hash_algo=args.hash_algo, min_count=args.min_count,
            newer_than=args.newer_than, older_than=args.older_than,
            same_name=args.same_name)
    except OSError as exc:
        # FileNotFoundError / NotADirectoryError from a bad path, and
        # PermissionError from an unreadable scan root (see the
        # scandir probe in find_duplicates): all are input errors,
        # reported cleanly instead of a traceback.
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.csv:
        collision = csv_path_collision(args.csv, groups)
        if collision is not None:
            # Refuse before anything is reported, deleted or written:
            # the CSV would truncate a duplicate file (see
            # csv_path_collision), possibly the only surviving copy.
            print(f"error: --csv path {args.csv} is the duplicate file "
                  f"{collision}; writing the report there would "
                  f"overwrite it. Choose a different --csv path.",
                  file=sys.stderr)
            return 2

    # Build the --csv rows now, before any --delete run removes files:
    # the hashes are taken while the files still exist, and the
    # delete/dry-run branches below only update the status column.
    csv_rows = build_csv_rows(groups, keep, args.hash_algo) \
        if args.csv else None

    def report():
        if args.json:
            return report_json(
                groups, scanned, args.path, skipped,
                skipped_links, skipped_excluded,
                skipped_non_regular, skipped_above_max,
                hash_algo=args.hash_algo, keep=keep,
                min_count=args.min_count,
                skipped_outside_time_window=skipped_outside_time_window,
                newer_than=args.newer_than, older_than=args.older_than,
                same_name=args.same_name)
        return report_text(
            groups, scanned, args.path, skipped,
            skipped_links, skipped_excluded,
            skipped_non_regular, skipped_above_max,
            human_readable=args.human_readable, keep=keep,
            min_count=args.min_count,
            skipped_outside_time_window=skipped_outside_time_window,
            same_name=args.same_name)

    if args.delete:
        if not groups:
            print(report(), end="")
            if csv_rows is not None \
                    and not write_csv_report(args.csv, csv_rows):
                return 2
            return 0
        # Decide the keepers once, before anything is deleted, so the
        # preview, the real run and the summaries all name the same
        # surviving copies.
        keepers = [keeper_info(group, keep) for group in groups]
        if args.dry_run:
            # Preview only: same keepers, sizes and empty-dir math as
            # the real run, but nothing is deleted, trashed, or
            # removed — so a --delete can be eyeballed first.
            extras, freed, trashed = plan_removal(
                groups, keep, trash=args.trash)
            removed_dirs = plan_empty_dirs(args.path, extras) \
                if args.delete_empty_dirs else []
            if args.json:
                print(json.dumps({
                    "root": str(args.path),
                    "dry_run": True,
                    "would_remove": len(extras),
                    "freed_bytes": freed,
                    "trashed_bytes": trashed,
                    "would_remove_empty_dirs": len(removed_dirs),
                    "keep": keep,
                    "kept_policy": keep,
                    "min_count": args.min_count,
                    "same_name": args.same_name,
                    "newer_than": format_time_filter(args.newer_than),
                    "older_than": format_time_filter(args.older_than),
                    "skipped_outside_time_window":
                        skipped_outside_time_window,
                    "kept_files": [str(k) for k, _ in keepers],
                    "destination": "trash" if args.trash else "permanent",
                    "files": [str(p) for p in extras],
                }, indent=2))
            else:
                verb = "move to trash" if args.trash else "delete"
                print("DRY RUN — nothing will be deleted.")
                for path in extras:
                    print(f"  would {verb} {path}")
                if args.trash:
                    print(f"Would move {len(extras)} duplicate file(s) "
                          f"to trash ({trashed} byte(s) held in trash; "
                          f"disk space is freed only when the trash is "
                          f"emptied) (kept: {keep})."
                          + (f" Would remove "
                             f"{len(removed_dirs)} empty directorie(s)."
                             if removed_dirs else ""))
                else:
                    print(f"Would delete {len(extras)} duplicate file(s), "
                          f"freeing {freed} byte(s) (kept: {keep})."
                          + (f" Would remove "
                             f"{len(removed_dirs)} empty directorie(s)."
                             if removed_dirs else ""))
                for keeper, reason in keepers:
                    print(f"  kept: {keeper} ({reason})")
            if csv_rows is not None:
                for row in csv_rows:
                    if row["status"] == "duplicate":
                        row["status"] = ("would_trash" if args.trash
                                         else "would_delete")
                if not write_csv_report(args.csv, csv_rows):
                    return 2
            return 0
        # Which extras existed before the run, so the CSV can tell
        # "deleted"/"trashed" from "gone" (already vanished before the
        # run) and "failed" (still there afterwards).
        existed_before: dict[Path, bool] = {}
        if csv_rows is not None:
            for row in csv_rows:
                if row["status"] == "duplicate":
                    existed_before[row["path"]] = row["path"].exists()
        removed, freed, trashed = remove_extras(
            groups, keep, trash=args.trash)
        if csv_rows is not None:
            for row in csv_rows:
                if row["status"] != "duplicate":
                    continue
                if not existed_before[row["path"]]:
                    row["status"] = "gone"
                elif row["path"].exists():
                    row["status"] = "failed"
                else:
                    row["status"] = ("trashed" if args.trash
                                     else "deleted")
        removed_dirs = 0
        if args.delete_empty_dirs:
            removed_dirs = remove_empty_dirs(args.path)
        if args.json:
            print(json.dumps({
                "root": str(args.path),
                "removed": removed,
                "freed_bytes": freed,
                "trashed_bytes": trashed,
                "removed_empty_dirs": removed_dirs,
                "keep": keep,
                "kept_policy": keep,
                "min_count": args.min_count,
                "same_name": args.same_name,
                "newer_than": format_time_filter(args.newer_than),
                "older_than": format_time_filter(args.older_than),
                "skipped_outside_time_window":
                    skipped_outside_time_window,
                "kept_files": [str(k) for k, _ in keepers],
                "destination": "trash" if args.trash else "permanent",
            }, indent=2))
        elif args.trash:
            # Moving to trash frees no space until the trash is emptied.
            print(f"Moved {removed} duplicate file(s) to trash "
                  f"({trashed} byte(s) held in trash; disk space is freed "
                  f"only when the trash is emptied) (kept: {keep})."
                  + (f" Removed {removed_dirs} empty directorie(s)."
                     if removed_dirs else ""))
            for keeper, reason in keepers:
                print(f"  kept: {keeper} ({reason})")
        else:
            print(f"Deleted {removed} duplicate file(s), freed {freed} "
                  f"byte(s) (kept: {keep})."
                  + (f" Removed {removed_dirs} empty directorie(s)."
                     if removed_dirs else ""))
            for keeper, reason in keepers:
                print(f"  kept: {keeper} ({reason})")
        if csv_rows is not None and not write_csv_report(args.csv,
                                                         csv_rows):
            return 2
        return 0

    print(report(), end="")
    if csv_rows is not None and not write_csv_report(args.csv, csv_rows):
        return 2
    return 1 if groups else 0


if __name__ == "__main__":
    raise SystemExit(main())
