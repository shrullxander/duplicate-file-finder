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
    python find_duplicates.py PATH --similar-name
    python find_duplicates.py PATH --report-html report.html
    python find_duplicates.py PATH --delete --keep-shortest-path
    python find_duplicates.py PATH --report-json-pretty
    python find_duplicates.py PATH --delete --keep-largest
    python find_duplicates.py PATH --report-csv-pretty
    python find_duplicates.py PATH --report-csv-pretty report.txt
    python find_duplicates.py PATH --delete --keep-exact-path PATH/keep.txt
    python find_duplicates.py PATH --report-tsv
    python find_duplicates.py PATH --report-tsv report.tsv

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

--similar-name additionally reports groups of files whose names
look like copies of each other and that share a size: names are
normalized by lower-casing, unifying separators (space, '-', '_',
'.' in the stem), and stripping copy suffixes/prefixes such as
" (1)", " copy", "-copy" or "Copy of ", so photo.jpg,
Photo (1).jpg and photo-copy.jpg land in one similar-name group
(the extension must still match). Similar-name groups are
REPORT ONLY: name similarity never makes a file deletable. Each
group is hashed and labelled identical / different / unknown, but
--delete only ever removes members of exact content-duplicate
groups — a similar-name file whose content differs from its
namesakes always survives a delete run. It cannot be combined
with --same-name (the opposite name policy). In report mode,
similar-name groups alone still exit 1 (candidates found).

--report-html FILE additionally writes a standalone HTML report
(inline CSS, no external assets, no JavaScript; every path is
HTML-escaped) with the exact groups, their keepers/statuses, and
any similar-name section. Like --csv it is preflight-checked
before scanning/deleting, and a path that is one of the duplicate
or similar-name files (including via symlink/hard link) is
refused with exit 2 instead of truncating that copy. It composes
with --json, --csv (a different file), --similar-name and
--delete/--dry-run (statuses then record what the run did).

--keep-shortest-path keeps, in each group, the surviving copy with
the shortest path string (character count; ties broken
lexicographically, so the choice is deterministic), deleting or
trashing the rest. It is shorthand for --keep shortest-path, needs
--delete like --keep-oldest/--keep-newest, and cannot be combined
with --keep or the other keep flags; --keep shortest-path on its
own (report mode) previews its keepers. A member that vanished or
was replaced by a directory/symlink since the scan can never be
the keeper, so a group never loses its last real copy.

--keep-largest keeps, in each group, the surviving copy with the
largest allocated on-disk size (st_blocks x 512 where the platform
reports it). Exact duplicates all have the same logical size by
definition, so "largest" cannot mean logical size; allocated size
is the one size that can honestly differ between copies (a sparse
copy allocates fewer blocks than a fully written one). Ties --
the common case, when every copy allocates the same -- are broken
lexicographically by path, so the choice is deterministic. Where
st_blocks is unavailable (e.g. Windows) allocated size falls back
to the logical size, every copy ties, and the lexicographic
tie-break decides. It is shorthand for --keep largest, needs
--delete like the other keep flags, and cannot be combined with
--keep or the other keep flags; --keep largest on its own (report
mode) previews its keepers. A member that vanished or was
replaced by a directory/symlink since the scan can never be the
keeper, so a group never loses its last real copy.

--report-csv-pretty prints the --csv rows (group_id, path,
size_bytes, hash, status) as a human-readable aligned table
instead of comma-separated lines: columns padded to a common
width, " | " between them, numeric columns right-aligned, and
newlines/pipes in paths escaped so one row stays one line. With
no value it writes the table to stdout instead of the text
report (redirect it to save it; it cannot be combined with
--json/--report-json-pretty, which also own stdout -- usage
error, exit 2). With a FILE value (--report-csv-pretty FILE,
after PATH) it writes the table to that file like --csv and
--report-html -- same preflight, duplicate-file collision and
must-differ-from-the-other-reports guards, statuses recording
what a --delete/--dry-run did -- and the text/JSON report still
goes to stdout. In --delete/--dry-run text mode the stdout form
prints the usual summary first, then the table with the final
statuses. Exit codes are unchanged.

--keep-exact-path PATH is a keeper policy naming the exact copy
to protect: in each duplicate group that contains that path
(compared after resolving relative/./.. components and symlinked
directories, so spelling the same file differently still matches)
that copy is the keeper and the other copies are deleted/trashed.
The final component is literal: a symlinked --keep-exact-path
is refused (name the real copy, not an alias).
The flag is repeatable to protect several paths; if a group
contains more than one protected path, every protected copy in
it is kept and only the unprotected copies are removed. A group
containing NONE of the protected paths is SKIPPED entirely --
nothing in it is deleted -- because the user named the copy
they trust and no such copy exists in that group; guessing a
different keeper there could delete the copy they meant to
protect elsewhere. A protected path is never deleted, and a
protected member that vanished or was replaced by a
directory/symlink since the scan cannot be the keeper (so its
group is skipped unless another protected copy survives). Like
--keep-oldest/--keep-newest it requires --delete (use
--delete --dry-run to preview) and cannot be combined with
--keep or the other keep flags. Each protected path must exist
and be a regular file when the run starts, or the run is a
usage error (exit 2) before anything is scanned or deleted --
a typo must not silently protect nothing. A protected path
that ends up in no duplicate group (not a duplicate, excluded,
or outside the filters) protects nothing and is warned about.
In --csv/--report-tsv/--report-csv-pretty/--report-html rows,
protected copies are "kept", unprotected copies in a group with
a keeper are "duplicate" (then would_delete/deleted/...), and
every copy in a skipped group is "skipped".

--report-tsv prints the --csv rows (group_id, path, size_bytes,
hash, status) as tab-separated values, for tools that prefer
TSV over CSV. With no value it writes to stdout instead of the
text report (redirect it to save it; it cannot be combined
with --json/--report-json-pretty or a stdout
--report-csv-pretty, which also own stdout -- usage error,
exit 2). With a FILE value (--report-tsv FILE, after PATH) it
writes there like --csv -- same preflight, duplicate-file
collision (including a --keep-exact-path target) and
must-differ-from-the-other-reports guards, statuses recording
what a --delete/--dry-run did -- and the text/JSON report
still goes to stdout. Backslashes, tabs, carriage returns and
newlines inside a path are escaped visibly (\\\\, \\t, \\r,
\\n), so one file always stays one row with exactly five
fields; unescape those sequences to recover the real path.
In --delete/--dry-run text mode the stdout form prints the
usual summary first, then the TSV with the final statuses.
Exit codes are unchanged.

--report-json-pretty prints the JSON report pretty-printed with
2-space indent and sorted (stable) keys, so diffs of saved
reports are meaningful. It implies --json (the flag alone is
enough), composes with --json (same output), and also formats
the --delete / --dry-run JSON summaries. Plain --json keeps its
existing format (2-space indent, documented key order).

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
import html as html_lib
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

__version__ = "1.17.0"

KEEP_POLICIES = ("first", "newest", "oldest", "shortest-path",
                 "largest")
# The --keep-exact-path policy is not a --keep choice (it needs
# the protected paths, not just a name), so it lives outside
# KEEP_POLICIES; choose_keeper/choose_keepers accept it when
# keep_exact_paths are supplied.
EXACT_PATH_POLICY = "exact-path"
_ALL_KEEP_POLICIES = KEEP_POLICIES + (EXACT_PATH_POLICY,)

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


_COPY_PREFIX_RE = re.compile(r"^copy[\s_-]+of[\s_-]+", re.IGNORECASE)
_COPY_SUFFIX_RES = (
    re.compile(r"\s*\(\d+\)$"),                      # " (1)", "(2)"
    re.compile(r"\s*\(copy\)$", re.IGNORECASE),      # " (copy)"
    re.compile(r"[\s_.-]+copy(?:[\s_-]*\d+)?$",
               re.IGNORECASE),                       # " copy", "-copy 2"
)
_SEPARATOR_RE = re.compile(r"[\s_.-]+")


def normalize_similar_name(name: str) -> str:
    """Normalized form of a basename for --similar-name grouping.

    Lower-cases, strips copy markers ("Copy of " prefix; " (1)",
    " (copy)", " copy" / "-copy" / "_copy" suffixes, repeatedly so
    "photo copy (1).jpg" also reduces), and unifies separators
    (space, '-', '_', '.' inside the stem) to single spaces. The
    extension is kept (lower-cased), so photo.jpg never groups
    with photo.png. A marker is never stripped if it would leave
    an empty stem ("copy.jpg" and "(1).jpg" stay themselves), and
    a bare trailing number is not a copy marker ("photo2.jpg"
    stays "photo2.jpg"). This is a reporting heuristic only; it
    never decides deletability (see find_similar_name_groups).
    """
    stem, ext = os.path.splitext(name)
    changed = True
    while changed:
        changed = False
        stripped = _COPY_PREFIX_RE.sub("", stem, count=1)
        if stripped and stripped != stem:
            stem, changed = stripped, True
        for pattern in _COPY_SUFFIX_RES:
            stripped = pattern.sub("", stem, count=1)
            if stripped.strip() and stripped != stem:
                stem, changed = stripped, True
                break
    stem = _SEPARATOR_RE.sub(" ", stem).strip().lower()
    return stem + ext.lower()


def find_similar_name_groups(root: Path, min_size: int = 0,
                             max_size: int | None = None,
                             exclude=None, hash_algo: str = "sha256",
                             min_count: int = 2,
                             newer_than: float | None = None,
                             older_than: float | None = None) -> list[dict]:
    """Report-only similar-name groups under *root* (--similar-name).

    Files are grouped by (size, normalize_similar_name(basename))
    under the same scan filters as find_duplicates (exclude,
    size window, time window, hard links and non-regular files
    skipped, symlinks not followed). Each candidate group of at
    least *min_count* files is then hashed so the report can say
    whether the content is actually identical, different, or could
    not be fully hashed ("unknown").

    SAFETY: these groups are for reporting only. Nothing here is
    ever passed to remove_extras/plan_removal; --delete acts
    solely on exact content-duplicate groups from
    find_duplicates, so a similar-name file with different
    content can never be deleted for looking like a copy.

    Returns a list of dicts {normalized_name, size_bytes, files,
    hashes (Path -> digest or None), content_status
    ("identical"/"different"/"unknown"), content_identical,
    exact_duplicate_subgroups}, ordered by size x (count - 1)
    descending, then normalized name.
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
    with os.scandir(root):
        pass
    exclude_patterns = _normalize_exclude(exclude)
    buckets: dict[tuple[int, str], list[Path]] = defaultdict(list)
    seen_inodes: set[tuple[int, int]] = set()
    for path in iter_files(root):
        if exclude_patterns:
            try:
                rel = path.relative_to(root)
            except ValueError:
                rel = path
            if _is_excluded(rel, exclude_patterns):
                continue
        try:
            st = path.stat()
        except OSError as exc:
            print(f"warning: cannot stat {path}: {exc}", file=sys.stderr)
            continue
        if not stat.S_ISREG(st.st_mode):
            continue
        if ((newer_than is not None and st.st_mtime <= newer_than)
                or (older_than is not None
                    and st.st_mtime >= older_than)):
            continue
        inode_key = (st.st_dev, st.st_ino)
        if inode_key in seen_inodes:
            continue
        seen_inodes.add(inode_key)
        if st.st_size < min_size:
            continue
        if max_size is not None and st.st_size > max_size:
            continue
        buckets[(st.st_size,
                  normalize_similar_name(path.name))].append(path)
    groups: list[dict] = []
    for (size, normalized), paths in buckets.items():
        if len(paths) < min_count:
            continue
        paths = sorted(paths)
        hashes = {p: hash_of(p, hash_algo) for p in paths}
        digests = [d for d in hashes.values() if d is not None]
        distinct = set(digests)
        if len(digests) < len(paths):
            content_status = "unknown"
        elif len(distinct) == 1:
            content_status = "identical"
        else:
            content_status = "different"
        groups.append({
            "normalized_name": normalized,
            "size_bytes": size,
            "files": paths,
            "hashes": hashes,
            "content_status": content_status,
            "content_identical": content_status == "identical",
            "exact_duplicate_subgroups": sum(
                1 for d in distinct if digests.count(d) >= 2),
        })
    groups.sort(key=lambda g: (-g["size_bytes"] * (len(g["files"]) - 1),
                               g["normalized_name"]))
    return groups


def _similar_group_json(group: dict) -> dict:
    """JSON-serializable form of one similar-name group."""
    return {
        "normalized_name": group["normalized_name"],
        "size_bytes": group["size_bytes"],
        "size_human": format_bytes(group["size_bytes"]),
        "count": len(group["files"]),
        "content_status": group["content_status"],
        "content_identical": group["content_identical"],
        "exact_duplicate_subgroups":
            group["exact_duplicate_subgroups"],
        "report_only": True,
        "files": [str(p) for p in group["files"]],
        "file_hashes": [
            {"path": str(p), "hash": group["hashes"].get(p)}
            for p in group["files"]],
    }


def _similar_section_lines(similar_groups, fmt) -> list[str]:
    """Text-report section for similar-name groups (report only)."""
    if not similar_groups:
        return []
    lines = ["",
             "Similar-name groups (report only — never deleted by "
             "--delete; only exact content duplicates above are):"]
    for i, group in enumerate(similar_groups, 1):
        if group["content_status"] == "identical":
            note = ("content: identical (exact duplicates; any "
                    "deletion is via the exact group, not the name)")
        elif group["content_status"] == "different":
            note = ("content: different — NOT exact duplicates, "
                    "these files are never auto-deleted")
        else:
            note = ("content: unknown (a file could not be hashed) "
                    "— never auto-deleted on name alone")
        lines.append(
            f"Similar group {i}: {len(group['files'])} files, "
            f"{fmt(group['size_bytes'])} each, normalized name "
            f"{group['normalized_name']!r}, {note}")
        for path in group["files"]:
            lines.append(f"  {path}")
    return lines


def _allocated_bytes(st) -> int:
    """Allocated on-disk bytes for a stat result: st_blocks x 512
    where the platform reports st_blocks (POSIX), else the logical
    size. Exact duplicates share a logical size, so allocated size
    is the only size that can differ between copies (sparse vs
    fully written); see the 'largest' keep policy."""
    blocks = getattr(st, "st_blocks", None)
    if blocks is None:
        return st.st_size
    return blocks * 512


def _surviving_copies(group: list[Path]):
    """(path, stat result) for members that are still regular, non-symlink
    files, in group order. A member deleted since the scan, or
    replaced by a directory/symlink/FIFO/..., is not a surviving
    copy and is left out (see choose_keeper)."""
    survivors = []
    for path in group:
        if path.is_symlink():
            continue  # replaced by a symlink; not a surviving copy
        try:
            st = path.stat()
        except OSError:
            continue  # member deleted mid-run; ignore it
        if not stat.S_ISREG(st.st_mode):
            continue  # replaced by a directory/FIFO/...; not a copy
        survivors.append((path, st))
    return survivors


def _resolved(path) -> Path:
    """*path* resolved for exact-path comparison: relative, ./..
    components and symlinked directories normalized away, so
    different spellings of the same file compare equal. A
    symlink loop / unresolvable path falls back to the absolute
    spelling instead of raising."""
    try:
        return Path(path).resolve()
    except (OSError, RuntimeError):
        return Path(path).absolute()


def _normalized_exact_paths(keep_exact_paths) -> list[Path]:
    """--keep-exact-path values normalized for comparison,
    de-duplicated, order preserved. Accepts None, one path, or
    an iterable of paths.

    The parent directory is resolved (relative, ./.. spellings
    and symlinked directories all normalize to the same path),
    but the final component is kept literal and a final symlink
    is NOT followed: the policy protects exactly the named
    path, so a symlink alias of a copy does not protect the
    copy (name the real copy; the CLI refuses a symlinked
    --keep-exact-path), and a protected path replaced by a
    symlink to another member cannot turn that member into
    the keeper."""
    if keep_exact_paths is None:
        return []
    if isinstance(keep_exact_paths, (str, Path)):
        keep_exact_paths = [keep_exact_paths]
    normalized: list[Path] = []
    seen: set[str] = set()
    for value in keep_exact_paths:
        absolute = Path(value).absolute()
        candidate = _resolved(absolute.parent) / absolute.name
        if str(candidate) not in seen:
            seen.add(str(candidate))
            normalized.append(candidate)
    return normalized


def _is_exact_path(path: Path, normalized: list[Path]) -> bool:
    """True when *path* is one of the protected exact paths."""
    return bool(normalized) and _resolved(path) in normalized


def _is_surviving_copy(path: Path) -> bool:
    """True when *path* is still a regular, non-symlink file
    (not vanished, not replaced by a directory/symlink/FIFO)."""
    if path.is_symlink():
        return False
    try:
        return stat.S_ISREG(path.stat().st_mode)
    except OSError:
        return False


EXACT_PATH_SKIP_REASON = (
    "no --keep-exact-path copy in this group; group skipped, "
    "nothing deleted from it")


def choose_keepers(group: list[Path], keep: str,
                   keep_exact_paths=None) -> list[Path]:
    """Every copy of *group* that survives under policy *keep*.

    Normally exactly one (choose_keeper's pick). Under
    'exact-path' it is every surviving protected copy in the
    group -- possibly several, when --keep-exact-path was
    repeated -- and an EMPTY list when the group contains no
    surviving protected copy, meaning the group must be
    skipped entirely: nothing in it may be deleted.
    """
    if keep == EXACT_PATH_POLICY:
        normalized = _normalized_exact_paths(keep_exact_paths)
        return [path for path, _st in _surviving_copies(group)
                if _is_exact_path(path, normalized)]
    return [choose_keeper(group, keep)]


def choose_keeper(group: list[Path], keep: str,
                  keep_exact_paths=None) -> Path | None:
    """Pick the one file in a group that survives a --delete run.

    Policies: 'first' (first surviving member in group order, i.e.
    alphabetically first for scanned groups), 'newest' / 'oldest'
    (latest / earliest mtime), 'shortest-path' (shortest path
    string, in characters; ties broken lexicographically), and
    'largest' (largest allocated on-disk size -- logical size is
    identical within an exact-duplicate group, so allocated blocks
    are the only honest "largest"; ties, the common case, broken
    lexicographically by path). Both tie-breaks make the choice
    deterministic regardless of group order.

    Members that disappeared between the scan and the delete run
    (deleted by another process, or by an earlier --delete step) are
    ignored instead of crashing the run. A member replaced by a
    directory or a symlink counts as disappeared too: it exists, so
    the old exists()-only check happily picked it as the keeper and
    remove_extras then deleted every real remaining copy, leaving a
    directory (or a link to somewhere else) as the group's only
    "survivor". Only a regular, non-symlink file can be the keeper,
    under every policy. Only when no member survives at all is
    group[0] returned, and then remove_extras finds no real copy
    left to delete. An unknown policy raises ValueError.

    Under 'exact-path' (*keep_exact_paths* required) the keeper
    is the first surviving protected copy in the group, or None
    when the group contains no surviving protected copy -- the
    group is then skipped, never deleted from (see
    choose_keepers for every protected copy in the group).
    """
    if keep not in _ALL_KEEP_POLICIES:
        raise ValueError(f"unknown --keep policy: {keep!r}")
    if keep == EXACT_PATH_POLICY:
        keepers = choose_keepers(group, keep, keep_exact_paths)
        return keepers[0] if keepers else None
    survivors = _surviving_copies(group)
    if not survivors:
        return group[0]
    if keep == "first":
        return survivors[0][0]
    if keep == "shortest-path":
        return min((path for path, _st in survivors),
                   key=lambda path: (len(str(path)), str(path)))
    if keep == "largest":
        return min(survivors,
                   key=lambda item: (-_allocated_bytes(item[1]),
                                     str(item[0])))[0]
    if keep == "newest":
        return max(survivors, key=lambda item: item[1].st_mtime)[0]
    return min(survivors, key=lambda item: item[1].st_mtime)[0]  # oldest


def keeper_info(group: list[Path], keep: str,
                keep_exact_paths=None) -> tuple[Path | None, str]:
    """Return (keeper, reason) for a group under policy *keep*.

    The keeper is the file choose_keeper() picks; the reason says why
    it survived, so reports can show which copy is kept and why:
    "first path alphabetically" for 'first', "shortest path (N
    characters, lexicographic tie-break)" for 'shortest-path',
    "largest allocated size (N byte(s) on disk; logical size is
    identical for exact duplicates, lexicographic tie-break)" for
    'largest', or
    "newest/oldest by modification time (YYYY-MM-DDTHH:MM:SS)" with
    the keeper's local mtime for the time-based policies. A keeper
    that vanished between the scan and now (choose_keeper falls
    back to group[0] when no member survives) still gets a reason,
    without a timestamp it cannot supply. Under 'exact-path'
    the reason is "protected by --keep-exact-path (exact
    path)", and a group with no surviving protected copy
    returns (None, EXACT_PATH_SKIP_REASON).
    """
    if keep == EXACT_PATH_POLICY:
        keeper = choose_keeper(group, keep, keep_exact_paths)
        if keeper is None:
            return None, EXACT_PATH_SKIP_REASON
        return keeper, "protected by --keep-exact-path (exact path)"
    keeper = choose_keeper(group, keep)
    if keep == "first":
        return keeper, "first path alphabetically"
    if keep == "shortest-path":
        return keeper, (f"shortest path ({len(str(keeper))} characters, "
                        f"lexicographic tie-break)")
    if keep == "largest":
        try:
            st = keeper.stat()
        except OSError:
            return keeper, ("largest allocated size (file is gone; "
                            "logical size is identical for exact "
                            "duplicates, lexicographic tie-break)")
        if getattr(st, "st_blocks", None) is None:
            return keeper, (f"largest size ({st.st_size} byte(s); "
                            f"allocated size unavailable on this "
                            f"platform and logical size is identical "
                            f"for exact duplicates, lexicographic "
                            f"tie-break)")
        return keeper, (f"largest allocated size "
                        f"({_allocated_bytes(st)} byte(s) on disk; "
                        f"logical size is identical for exact "
                        f"duplicates, lexicographic tie-break)")
    try:
        mtime = keeper.stat().st_mtime
    except OSError:
        return keeper, f"{keep} by modification time (file is gone)"
    when = datetime.fromtimestamp(mtime).strftime("%Y-%m-%dT%H:%M:%S")
    return keeper, f"{keep} by modification time ({when})"


def keeper_infos(group: list[Path], keep: str,
                 keep_exact_paths=None) -> list[tuple[Path, str]]:
    """(keeper, reason) for EVERY surviving copy of *group*:
    one entry under the usual policies, one per protected copy
    under 'exact-path', and an empty list for an exact-path
    group with no surviving protected copy (skipped group)."""
    if keep == EXACT_PATH_POLICY:
        return [(keeper,
                 "protected by --keep-exact-path (exact path)")
                for keeper in choose_keepers(group, keep,
                                             keep_exact_paths)]
    keeper, reason = keeper_info(group, keep)
    return [(keeper, reason)]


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


def _extra_size(path: Path) -> int | None:
    """Size of a to-be-removed extra, or None if it must be skipped.

    Only a regular, non-symlink file may be removed. The scan never
    groups symlinks or non-regular files, so one sitting at an
    extra's path was put there after the scan (the copy was
    replaced): the old code statted through the symlink, unlinked
    the link (or a FIFO/socket) itself, and counted the *target's*
    size as freed/trashed bytes that were never freed. Such a path
    is now warned about and left in place, exactly like a vanished
    one. Used by remove_extras and plan_removal so the --dry-run
    preview and the real run agree.
    """
    if path.is_symlink():
        print(f"warning: skipping {path}: replaced by a symlink "
              f"since the scan, not a duplicate copy", file=sys.stderr)
        return None
    try:
        st = path.stat()
    except OSError as exc:
        print(f"warning: cannot stat {path}: {exc}", file=sys.stderr)
        return None
    if not stat.S_ISREG(st.st_mode):
        print(f"warning: skipping {path}: no longer a regular file "
              f"since the scan, not a duplicate copy", file=sys.stderr)
        return None
    return st.st_size


def remove_extras(groups: list[list[Path]], keep: str,
                  trash: bool = False,
                  keep_exact_paths=None) -> tuple[int, int, int]:
    """Remove every file in each group except the keeper(s).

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

    Under 'exact-path' every surviving protected copy in a group
    is a keeper and a protected path is never removed; a group
    with no surviving protected copy is skipped entirely.

    Before EACH removal the keeper(s) are re-checked: a keeper
    that vanished or was replaced since the group started (e.g.
    deleted by another process while an earlier extra was being
    trashed) used to go unnoticed, so the remaining extras were
    still removed and the group was left with no copy at all.
    Now removal stops for that group as soon as no keeper
    survives as a regular, non-symlink file.

    A file that cannot be removed is reported and skipped, never fatal.
    """
    removed = 0
    freed = 0
    trashed = 0
    normalized = _normalized_exact_paths(keep_exact_paths)
    for group in groups:
        keepers = choose_keepers(group, keep, keep_exact_paths)
        if not keepers:
            print(f"warning: skipping duplicate group {group}: "
                  f"{EXACT_PATH_SKIP_REASON}", file=sys.stderr)
            continue
        for path in group:
            if path in keepers or _is_exact_path(path, normalized):
                continue  # a keeper / protected path: never removed
            if not any(_is_surviving_copy(k) for k in keepers):
                print(f"warning: keeper(s) {keepers} no longer "
                      f"exist as regular files; keeping the "
                      f"remaining copies in group {group}",
                      file=sys.stderr)
                break
            size = _extra_size(path)
            if size is None:
                continue
            # Re-check after _extra_size too: it is the last
            # moment before the unlink/trash.
            if not any(_is_surviving_copy(k) for k in keepers):
                print(f"warning: keeper(s) {keepers} no longer "
                      f"exist as regular files; keeping {path}",
                      file=sys.stderr)
                break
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
                 trash: bool = False,
                 keep_exact_paths=None) -> tuple[list[Path], int, int]:
    """What remove_extras() would do, without touching anything.

    Returns (extras, freed_bytes, trashed_bytes): extras is the list of
    paths that would be removed; with trash=True they count as trashed
    instead of freed, exactly like remove_extras(). A file that
    vanished between the scan and now, or was replaced by a
    symlink / non-regular file, is warned about and left out,
    mirroring remove_extras() skipping it. Under 'exact-path' a
    group with no surviving protected copy contributes no
    extras (skipped group), and protected paths are never
    extras. Used by --dry-run.
    """
    extras: list[Path] = []
    freed = 0
    trashed = 0
    normalized = _normalized_exact_paths(keep_exact_paths)
    for group in groups:
        keepers = choose_keepers(group, keep, keep_exact_paths)
        if not keepers:
            print(f"warning: skipping duplicate group {group}: "
                  f"{EXACT_PATH_SKIP_REASON}", file=sys.stderr)
            continue
        for path in group:
            if path in keepers or _is_exact_path(path, normalized):
                continue
            size = _extra_size(path)
            if size is None:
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
                same_name: bool = False,
                similar_groups=None,
                similar_name: bool = False,
                keep_exact_paths=None) -> str:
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
    if similar_name:
        lines.append("Similar-name groups are report only "
                     "(--similar-name: similar normalized name and "
                     "same size; never auto-deleted).")
    if not groups:
        if similar_groups:
            lines.append("No exact duplicate files found.")
            lines.extend(_similar_section_lines(similar_groups, fmt))
        else:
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
        infos = keeper_infos(group, keep, keep_exact_paths)
        if infos:
            for keeper, reason in infos:
                lines.append(f"  kept: {keeper} ({reason})")
        else:
            lines.append(f"  kept: none ({EXACT_PATH_SKIP_REASON})")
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
    lines.extend(_similar_section_lines(similar_groups, fmt))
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
                same_name: bool = False,
                similar_groups=None,
                similar_name: bool = False,
                pretty: bool = False,
                keep_exact_paths=None) -> str:
    """JSON report. With pretty=True (--report-json-pretty) the
    output is pretty-printed with 2-space indent and sorted keys,
    so saved reports diff cleanly; the default keeps the existing
    2-space indent in documented key order. The payload is the
    same either way."""
    json_groups = []
    for group in groups:
        infos = keeper_infos(group, keep, keep_exact_paths)
        keeper = infos[0][0] if infos else None
        reason = (infos[0][1] if infos
                  else EXACT_PATH_SKIP_REASON)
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
            # policy, and why: "kept" is the first surviving path
            # (null for an exact-path group with no protected
            # copy, which is skipped), "kept_files" every
            # surviving path, "kept_policy" the policy name,
            # "kept_reason" the human-readable justification.
            "kept": str(keeper) if keeper is not None else None,
            "kept_files": [str(k) for k, _r in infos],
            "kept_policy": keep,
            "kept_reason": reason,
        })
    payload = {
        "root": str(root),
        "scanned": scanned,
        "hash_algo": hash_algo,
        "min_count": min_count,
        "same_name": same_name,
        "similar_name": similar_name,
        "similar_name_groups": [
            _similar_group_json(g) for g in (similar_groups or [])],
        "skipped_below_min_size": skipped_below_min,
        "skipped_above_max_size": skipped_above_max,
        "skipped_hardlinks": skipped_hardlinks,
        "skipped_excluded": skipped_excluded,
        "skipped_non_regular": skipped_non_regular,
        "skipped_outside_time_window": skipped_outside_time_window,
        "newer_than": format_time_filter(newer_than),
        "older_than": format_time_filter(older_than),
        "keep_exact_paths": [str(x) for x in
                             _normalized_exact_paths(
                                 keep_exact_paths)],
        "groups": json_groups,
        "total_wasted_bytes": sum(wasted_bytes(g) for g in groups),
        "total_wasted_bytes_human": format_bytes(
            sum(wasted_bytes(g) for g in groups)),
        "total_duplicate_bytes": sum(total_bytes(g) for g in groups),
        "total_duplicate_bytes_human": format_bytes(
            sum(total_bytes(g) for g in groups)),
    }
    return _json_dumps(payload, pretty=pretty) + "\n"


def _json_dumps(payload, pretty: bool = False) -> str:
    """json.dumps for stdout reports: always 2-space indent;
    pretty=True additionally sorts keys (stable output for
    --report-json-pretty)."""
    return json.dumps(payload, indent=2, sort_keys=pretty)


CSV_COLUMNS = ["group_id", "path", "size_bytes", "hash", "status"]


def build_csv_rows(groups: list[list[Path]], keep: str,
                   hash_algo: str = "sha256",
                   keep_exact_paths=None) -> list[dict]:
    """One row per duplicate file for --csv: group id, path, size, the
    content hash, and the file's status under the *keep* policy
    ("kept" for every surviving copy, "duplicate" for the rest,
    or "skipped" for every copy of an exact-path group with no
    surviving protected copy -- nothing in it is deleted).

    Files are hashed here, before any --delete run removes them, so
    the hash column survives deletion; that means a --csv run hashes
    each duplicate file a second time (once for the scan, once for the
    CSV) — only when --csv is used. A file that cannot be hashed gets
    an empty hash instead of breaking the export. The "path" value is
    kept as a Path so callers can re-check it after a delete run.
    """
    rows: list[dict] = []
    for group_id, group in enumerate(groups, 1):
        keepers = choose_keepers(group, keep, keep_exact_paths)
        size = _group_size(group)
        for path in group:
            digest = hash_of(path, hash_algo) or ""
            if path in keepers:
                status = "kept"
            elif not keepers:
                status = "skipped"
            else:
                status = "duplicate"
            rows.append({
                "group_id": group_id,
                "path": path,
                "size_bytes": size,
                "hash": digest,
                "status": status,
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


def _pretty_cell(value) -> str:
    """One cell of the aligned --report-csv-pretty table: newlines,
    carriage returns, tabs and the "|" column separator in a path
    are escaped visibly, so one duplicate always stays one line
    and columns stay aligned."""
    return (str(value).replace("\\", "\\\\")
            .replace("\r", "\\r").replace("\n", "\\n")
            .replace("\t", "\\t").replace("|", "\\|"))


def render_csv_pretty(rows: list[dict]) -> str:
    """The --csv rows as a human-readable aligned table
    (--report-csv-pretty): same columns (group_id, path,
    size_bytes, hash, status) and same statuses as --csv, but
    padded to common column widths with " | " between columns
    and the numeric columns right-aligned, for reading in a
    terminal instead of parsing. This is a display format, not
    CSV: paths are escaped (see _pretty_cell), not quoted, so
    use --csv for machine consumption. An empty report is just
    the header and separator lines."""
    table = [CSV_COLUMNS] + [
        [str(row["group_id"]), _pretty_cell(row["path"]),
         str(row["size_bytes"]), row["hash"], row["status"]]
        for row in rows]
    widths = [max(len(row[i]) for row in table)
              for i in range(len(CSV_COLUMNS))]
    right_aligned = {0, 2}  # group_id, size_bytes
    lines = []
    for row in table:
        cells = [cell.rjust(widths[i]) if i in right_aligned
                 else cell.ljust(widths[i])
                 for i, cell in enumerate(row)]
        lines.append(" | ".join(cells).rstrip())
        if row is table[0]:
            lines.append("-+-".join("-" * w for w in widths))
    return "\n".join(lines) + "\n"


def write_csv_pretty_report(report_path, rows: list[dict]) -> bool:
    """Write render_csv_pretty(rows) to *report_path*; True on
    success, else warn + False (same contract as
    write_csv_report)."""
    try:
        with open(report_path, "w", encoding="utf-8") as f:
            f.write(render_csv_pretty(rows))
    except OSError as exc:
        print(f"error: cannot write pretty CSV report to "
              f"{report_path}: {exc}", file=sys.stderr)
        return False
    return True


def _tsv_cell(value) -> str:
    """One cell of the --report-tsv output: backslashes, tabs,
    carriage returns and newlines are escaped visibly (\\\\,
    \\t, \\r, \\n -- backslash first, so the escapes
    themselves are unambiguous), keeping one file on one row
    with exactly five tab-separated fields even when a filename
    contains a literal tab or newline."""
    return (str(value).replace("\\", "\\\\")
            .replace("\r", "\\r").replace("\n", "\\n")
            .replace("\t", "\\t"))


def render_tsv(rows: list[dict]) -> str:
    """The --csv rows as tab-separated values (--report-tsv):
    same columns (group_id, path, size_bytes, hash, status)
    and same statuses as --csv, one row per file, header first.
    Cells are escaped with _tsv_cell, never quoted, so splitting
    a line on tabs always yields exactly five fields; unescape
    \\\\, \\t, \\r, \\n to recover a path verbatim. An empty
    report is just the header line."""
    lines = ["\t".join(CSV_COLUMNS)]
    for row in rows:
        lines.append("\t".join([
            str(row["group_id"]), _tsv_cell(row["path"]),
            str(row["size_bytes"]), _tsv_cell(row["hash"]),
            _tsv_cell(row["status"])]))
    return "\n".join(lines) + "\n"


def write_tsv_report(report_path, rows: list[dict]) -> bool:
    """Write render_tsv(rows) to *report_path*; True on
    success, else warn + False (same contract as
    write_csv_report)."""
    try:
        with open(report_path, "w", encoding="utf-8",
                  newline="") as f:
            f.write(render_tsv(rows))
    except OSError as exc:
        print(f"error: cannot write TSV report to "
              f"{report_path}: {exc}", file=sys.stderr)
        return False
    return True


def report_path_collision(report_path, groups, similar_groups=None):
    """The scanned file *report_path* would overwrite, or None.

    Writing a report truncates its target, so pointing --csv or
    --report-html at a file in a duplicate group destroys that
    copy — and with --delete, pointing it at the keeper used to
    delete every other copy first and then overwrite the survivor
    with the report, losing the content entirely while claiming
    it was "kept". Similar-name group members are protected the
    same way. Symlinks are resolved and hard links are caught by
    comparing (device, inode), so an alias of a member collides
    too. A symlink loop resolves to a RuntimeError, not OSError;
    that is treated as "no resolvable target" here and refused
    earlier by report_path_problem.
    """
    target = Path(report_path)
    try:
        resolved = target.resolve()
    except (OSError, RuntimeError):
        resolved = target.absolute()
    target_inode = None
    try:
        st = target.stat()
        target_inode = (st.st_dev, st.st_ino)
    except OSError:
        pass
    members: list[Path] = []
    seen: set[str] = set()
    for group in groups or []:
        members.extend(group)
    for group in similar_groups or []:
        members.extend(group["files"])
    for path in members:
        if str(path) in seen:
            continue
        seen.add(str(path))
        try:
            if path.resolve() == resolved:
                return path
        except (OSError, RuntimeError):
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


def csv_path_collision(csv_path, groups: list[list[Path]]) -> Path | None:
    """The duplicate file *csv_path* would overwrite, or None.
    See report_path_collision."""
    return report_path_collision(csv_path, groups)


def report_path_problem(report_path, flag: str = "--csv") -> str | None:
    """Why report *report_path* cannot be written, or None if it can.

    Checked BEFORE the scan and any --delete run. Writing the
    report happens after deletion (the status column records what
    the run did), so an unwritable path — a missing parent
    directory, a directory as the target, a read-only location —
    used to be discovered only after the duplicates were already
    deleted: the run exited 2 over a deletion it had already
    performed. This preflight refuses up front instead; it cannot
    catch every race (permissions can still change), so the
    writers keep their own error handling.

    The destination a symlink points at is what gets checked:
    a broken symlink into a missing directory used to pass this
    preflight (its own parent exists and is writable, and
    exists() is False for the link itself), so --delete removed
    the duplicates and only then did writing the report fail.
    A symlink loop is refused here too instead of crashing the
    collision check's resolve() with a RuntimeError traceback.

    An existing target that is not a regular file (FIFO, device,
    socket) is refused too: it used to pass this preflight
    (exists() and W_OK both hold), so --delete removed the
    duplicates first and only then did opening the report block
    forever on a FIFO with no reader, discard the report into
    /dev/null, or fail on /dev/full -- an error, or a hang, over
    a deletion that had already happened.
    """
    target = Path(report_path)
    if target.is_dir():
        return f"{flag} path {report_path} is a directory"
    effective = target
    if target.is_symlink():
        try:
            effective = target.resolve()
        except (OSError, RuntimeError):
            return (f"{flag} path {report_path} cannot be written: "
                    f"symlink loop or unresolvable symlink")
        if effective.is_dir():
            return f"{flag} path {report_path} is a directory"
    if effective.exists():
        try:
            effective_st = effective.stat()
        except OSError as exc:
            return (f"{flag} path {report_path} cannot be written: "
                    f"{exc}")
        if not stat.S_ISREG(effective_st.st_mode):
            return (f"{flag} path {report_path} is not a regular "
                    f"file (a FIFO, device or socket report target "
                    f"would block, discard the report, or fail "
                    f"after a --delete run)")
        if not os.access(effective, os.W_OK):
            return f"{flag} path {report_path} is not writable"
        return None
    parent = effective.parent
    if not parent.exists():
        return (f"{flag} path {report_path} cannot be written: "
                f"parent directory {parent} does not exist")
    if not parent.is_dir():
        return (f"{flag} path {report_path} cannot be written: "
                f"{parent} is not a directory")
    if not os.access(parent, os.W_OK | os.X_OK):
        return (f"{flag} path {report_path} cannot be written: "
                f"directory {parent} is not writable")
    return None


def csv_path_problem(csv_path) -> str | None:
    """Why --csv *csv_path* cannot be written, or None if it can.
    See report_path_problem."""
    return report_path_problem(csv_path, "--csv")


_HTML_STATUS_LABELS = {
    "kept": "kept",
    "duplicate": "duplicate",
    "would_delete": "would delete",
    "would_trash": "would trash",
    "deleted": "deleted",
    "trashed": "trashed",
    "failed": "failed (still present)",
    "gone": "gone before the run",
    "skipped": "skipped (no --keep-exact-path copy in group)",
}


def render_html_report(groups, scanned: int, root: Path,
                       keep: str = "first",
                       hash_algo: str = "sha256",
                       similar_groups=None,
                       similar_name: bool = False,
                       exact_rows=None,
                       min_count: int = 2,
                       same_name: bool = False,
                       keep_exact_paths=None) -> str:
    """Standalone HTML report: inline CSS only, no external
    assets, no JavaScript, and every dynamic value (paths above
    all — a file may literally be named '<script>.txt') passed
    through html.escape, so a crafted filename cannot inject
    markup into the report.

    *exact_rows* are build_csv_rows() rows (built before any
    --delete run, statuses updated by it); when omitted they are
    built here, which hashes each duplicate once more.
    Similar-name groups get their own clearly-labelled
    report-only section; a member that was also an exact
    duplicate shows its exact-group status.
    """
    esc = html_lib.escape
    if exact_rows is None:
        exact_rows = build_csv_rows(groups, keep, hash_algo,
                                    keep_exact_paths)
    status_by_path = {str(r["path"]): r["status"] for r in exact_rows}
    rows_by_group: dict[int, list[dict]] = defaultdict(list)
    for row in exact_rows:
        rows_by_group[row["group_id"]].append(row)
    total_wasted = sum(wasted_bytes(g) for g in groups)
    total_dup = sum(total_bytes(g) for g in groups)
    out = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        "<title>Duplicate files report</title>",
        "<style>"
        "body{font-family:system-ui,sans-serif;margin:2rem;"
        "color:#1a1a1a;background:#fff}"
        "table{border-collapse:collapse;margin:.5rem 0 1.5rem}"
        "th,td{border:1px solid #ccc;padding:.3rem .6rem;"
        "text-align:left;vertical-align:top}"
        "code{word-break:break-all}"
        ".warn{background:#fff4e5;border:1px solid #e0a800;"
        "padding:.6rem 1rem}"
        "</style>",
        "</head>",
        "<body>",
        "<h1>Duplicate files report</h1>",
        f"<p>Scanned {scanned} file(s) under "
        f"<code>{esc(str(root))}</code>. Hash: {esc(hash_algo)}. "
        f"Keep policy: {esc(keep)}."
        + (f" Only groups with at least {min_count} copies."
           if min_count > 2 else "")
        + (" Same-name grouping only." if same_name else "")
        + "</p>",
    ]
    if not groups:
        out.append("<p>No exact duplicate files found.</p>")
    else:
        out.append(
            f"<p>Found {len(groups)} duplicate group(s), "
            f"{sum(len(g) for g in groups)} files, "
            f"{esc(format_bytes(total_wasted))} wasted of "
            f"{esc(format_bytes(total_dup))} in duplicate files.</p>")
        for group_id, group in enumerate(groups, 1):
            infos = keeper_infos(group, keep, keep_exact_paths)
            size = _group_size(group)
            out.append(
                f"<h2>Group {group_id}: {len(group)} files, "
                f"{esc(format_bytes(size))} each, "
                f"{esc(format_bytes(total_bytes(group)))} total "
                f"({esc(format_bytes(wasted_bytes(group)))} "
                f"wasted)</h2>")
            if infos:
                for keeper, reason in infos:
                    out.append(
                        f"<p>Kept: <code>{esc(str(keeper))}</code> "
                        f"({esc(reason)})</p>")
            else:
                out.append(
                    f"<p>Kept: none "
                    f"({esc(EXACT_PATH_SKIP_REASON)})</p>")
            out.append("<table><tr><th>Path</th><th>Size</th>"
                       "<th>Hash</th><th>Status</th></tr>")
            for row in rows_by_group.get(group_id, []):
                status = _HTML_STATUS_LABELS.get(
                    row["status"], row["status"])
                out.append(
                    f"<tr><td><code>{esc(str(row['path']))}</code>"
                    f"</td><td>{row['size_bytes']} byte(s)</td>"
                    f"<td><code>{esc(row['hash'])}</code></td>"
                    f"<td>{esc(status)}</td></tr>")
            out.append("</table>")
    if similar_name or similar_groups:
        out.append("<h2>Similar-name groups (report only)</h2>")
        out.append(
            '<p class="warn">These files share a similar '
            "normalized name and the same size. They are "
            "<strong>never auto-deleted</strong>: --delete only "
            "removes exact content duplicates above, so a "
            "similar-name file whose content differs always "
            "survives.</p>")
        if not similar_groups:
            out.append("<p>No similar-name groups found.</p>")
        for i, group in enumerate(similar_groups or [], 1):
            out.append(
                f"<h3>Similar group {i}: {len(group['files'])} "
                f"files, {esc(format_bytes(group['size_bytes']))} "
                f"each, normalized name "
                f"<code>{esc(group['normalized_name'])}</code>, "
                f"content: {esc(group['content_status'])}</h3>")
            out.append("<table><tr><th>Path</th><th>Hash</th>"
                       "<th>Status</th></tr>")
            for path in group["files"]:
                digest = group["hashes"].get(path) or ""
                status = _HTML_STATUS_LABELS.get(
                    status_by_path.get(str(path), ""),
                    "report only")
                out.append(
                    f"<tr><td><code>{esc(str(path))}</code></td>"
                    f"<td><code>{esc(digest)}</code></td>"
                    f"<td>{esc(status)}</td></tr>")
            out.append("</table>")
    out.extend(["</body>", "</html>", ""])
    return "\n".join(out)


def write_html_report(html_path, text: str) -> bool:
    """Write the HTML report; True on success, else warn + False
    (same contract as write_csv_report)."""
    try:
        with open(html_path, "w", encoding="utf-8") as f:
            f.write(text)
    except OSError as exc:
        print(f"error: cannot write HTML report to {html_path}: "
              f"{exc}", file=sys.stderr)
        return False
    return True


# --report-csv-pretty with no FILE value: the aligned table goes
# to stdout. A distinct sentinel (not None / "") so "flag absent",
# "flag alone" and "flag with a file" stay three different states.
_CSV_PRETTY_STDOUT = object()
# Same three-state sentinel for --report-tsv.
_TSV_STDOUT = object()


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
        "--similar-name", action="store_true",
        help="additionally report similar-name groups: files with "
             "the same size whose basenames normalize to the same "
             "name (case-insensitive, separators unified, copy "
             "markers like ' (1)', ' copy', '-copy' or 'Copy of ' "
             "stripped; extension must match), each labelled by "
             "whether the content is identical, different or "
             "unknown. REPORT ONLY: similar-name files are never "
             "deleted by --delete unless they are also exact "
             "content duplicates. Cannot be combined with "
             "--same-name. Composes with the scan filters, --json, "
             "--csv, --report-html and --delete (exact groups "
             "only). In report mode similar-name groups alone "
             "exit 1.",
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
        help="print the report as JSON instead of human-readable text "
             "(2-space indent, documented key order; see "
             "--report-json-pretty for sorted keys)",
    )
    parser.add_argument(
        "--report-json-pretty", action="store_true",
        help="print the report as pretty-printed JSON: 2-space "
             "indent and sorted (stable) keys, so saved reports "
             "diff cleanly. Implies --json (this flag alone is "
             "enough) and composes with it (same output); the "
             "--delete / --dry-run JSON summaries are formatted "
             "the same way. The payload is identical to --json.",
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
        "--report-csv-pretty", nargs="?", const=_CSV_PRETTY_STDOUT,
        default=None, metavar="FILE",
        help="the --csv rows (group_id, path, size_bytes, hash, "
             "status) as a human-readable aligned table instead of "
             "comma-separated lines. With no FILE (put the flag "
             "after PATH) the table goes to stdout instead of the "
             "text report -- redirect it to save it; it cannot be "
             "combined with --json/--report-json-pretty (both own "
             "stdout). With a FILE it writes the table there like "
             "--csv/--report-html (same preflight and collision "
             "guards, must differ from the --csv/--report-html "
             "files) and the text/JSON report still goes to "
             "stdout. Statuses match --csv, including after "
             "--delete/--dry-run. Display format only; use --csv "
             "for machine consumption.",
    )
    parser.add_argument(
        "--report-tsv", nargs="?", const=_TSV_STDOUT,
        default=None, metavar="FILE",
        help="the --csv rows (group_id, path, size_bytes, hash, "
             "status) as tab-separated values. With no FILE (put "
             "the flag after PATH) the TSV goes to stdout "
             "instead of the text report -- redirect it to save "
             "it; it cannot be combined with "
             "--json/--report-json-pretty or a stdout "
             "--report-csv-pretty (all own stdout). With a FILE "
             "it writes there like --csv/--report-html (same "
             "preflight and collision guards, must differ from "
             "the --csv/--report-html/--report-csv-pretty "
             "files) and the text/JSON report still goes to "
             "stdout. Backslashes, tabs, carriage returns and "
             "newlines in paths are escaped (\\\\, \\t, "
             "\\r, \\n) so one file stays one row with five "
             "fields. Statuses match --csv, including after "
             "--delete/--dry-run (skipped for an exact-path "
             "group with no protected copy).",
    )
    parser.add_argument(
        "--report-html", default=None, metavar="FILE",
        help="also write a standalone HTML report to FILE (inline "
             "CSS, no external assets or JavaScript, paths "
             "HTML-escaped): exact groups with sizes, hashes, "
             "keepers and statuses, plus the --similar-name "
             "section when enabled. Statuses match --csv (kept / "
             "duplicate, would_delete / would_trash on --dry-run, "
             "deleted / trashed / failed / gone after --delete). "
             "An unwritable path, or one that is a duplicate or "
             "similar-name file (also via symlink/hard link), is "
             "refused with exit 2 before anything is deleted; it "
             "must differ from the --csv file. Composes with "
             "--json, --csv, --similar-name and --delete; the "
             "text/JSON report still goes to stdout.",
    )
    parser.add_argument(
        "--delete", action="store_true",
        help="DANGER: delete all but one file per duplicate group. "
             "Requires --keep (or --keep-oldest / --keep-newest / "
             "--keep-shortest-path / --keep-largest / "
             "--keep-exact-path). Without this "
             "flag nothing is "
             "deleted.",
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
        "--keep", choices=list(KEEP_POLICIES), default=None,
        metavar="POLICY",
        help="which copy survives a --delete run: 'first' (alphabetically "
             "first path, the default), 'newest' (latest mtime), "
             "'oldest' (earliest mtime), 'shortest-path' (shortest "
             "path string; ties broken lexicographically) or "
             "'largest' (largest allocated on-disk size -- logical "
             "size is identical for exact duplicates; ties broken "
             "lexicographically). Without --delete it previews "
             "that policy's keepers in the report. The "
             "--keep-oldest / --keep-newest / "
             "--keep-shortest-path / --keep-largest flags are "
             "shorthands for the matching --keep policy and cannot "
             "be combined with --keep, with each other, or with "
             "--keep-exact-path.",
    )
    parser.add_argument(
        "--keep-oldest", action="store_true",
        help="shorthand for --keep oldest: keep the oldest copy (by "
             "modification time) in each group and delete the rest. "
             "Requires --delete; cannot be combined with --keep-newest, "
             "--keep-shortest-path, --keep-largest or --keep/--keep-exact-path.",
    )
    parser.add_argument(
        "--keep-newest", action="store_true",
        help="shorthand for --keep newest: keep the newest copy (by "
             "modification time) in each group and delete the rest. "
             "Requires --delete; cannot be combined with --keep-oldest, "
             "--keep-shortest-path, --keep-largest or --keep/--keep-exact-path.",
    )
    parser.add_argument(
        "--keep-shortest-path", action="store_true",
        help="shorthand for --keep shortest-path: keep the copy with "
             "the shortest path (character count; ties broken "
             "lexicographically) in each group and delete the rest. "
             "Requires --delete; cannot be combined with --keep-oldest, "
             "--keep-newest, --keep-largest or --keep/--keep-exact-path.",
    )
    parser.add_argument(
        "--keep-largest", action="store_true",
        help="shorthand for --keep largest: keep the copy with the "
             "largest allocated on-disk size (st_blocks x 512) in "
             "each group and delete the rest. Exact duplicates "
             "have identical logical size, so allocated size is "
             "the only size that can differ (sparse vs fully "
             "written); ties are broken lexicographically by "
             "path. Requires --delete; cannot be combined with "
             "--keep-oldest, --keep-newest, --keep-shortest-path "
             "or --keep/--keep-exact-path.",
    )
    parser.add_argument(
        "--keep-exact-path", action="append", default=None,
        metavar="PATH",
        help="keeper policy naming the exact copy to protect: "
             "in each duplicate group containing PATH (compared "
             "after resolving relative/./.. components and "
             "symlinked directories) that copy is kept and the "
             "other copies are deleted/trashed. Repeatable to "
             "protect several paths; a group containing several "
             "protected copies keeps them all. A group "
             "containing NONE of the protected paths is skipped "
             "entirely -- nothing in it is deleted -- rather "
             "than guessing a different keeper. A protected "
             "path is never deleted. Requires --delete (use "
             "--delete --dry-run to preview); cannot be "
             "combined with --keep, --keep-oldest, "
             "--keep-newest, --keep-shortest-path or "
             "--keep-largest. PATH must exist and be a regular "
             "file when the run starts (usage error otherwise); "
             "a protected path in no duplicate group protects "
             "nothing and is warned about.",
    )
    parser.add_argument(
        "--version", action="version",
        version=f"%(prog)s {__version__}",
    )
    return parser


def _same_report_target(a, b) -> bool:
    """True when two report paths name the same file (resolved
    path, or same device/inode via hard link), so one report
    would overwrite the other."""
    try:
        if Path(a).resolve() == Path(b).resolve():
            return True
    except (OSError, RuntimeError):
        pass
    try:
        st_a, st_b = Path(a).stat(), Path(b).stat()
    except OSError:
        return False
    return (st_a.st_dev, st_a.st_ino) == (st_b.st_dev, st_b.st_ino)


def keep_exact_path_problem(value) -> str | None:
    """Why --keep-exact-path *value* cannot protect anything, or
    None if it can. Checked before scanning/deleting: the path
    must exist and be a regular file, and must not itself be
    a symlink (the policy protects exactly the named path;
    name the real copy, not an alias), so a typo, a directory,
    a FIFO/device or a symlink is a usage error instead of
    silently protecting nothing while other copies are
    deleted."""
    if not str(value).strip():
        return "--keep-exact-path path must not be empty"
    if Path(value).is_symlink():
        return (f"--keep-exact-path {value} is a symlink; "
                f"name the real copy to protect")
    try:
        resolved = Path(value).resolve()
    except (OSError, RuntimeError):
        return (f"--keep-exact-path {value} cannot be resolved "
                f"(symlink loop or unresolvable symlink)")
    if not resolved.exists():
        return f"--keep-exact-path {value} does not exist"
    try:
        st = resolved.stat()
    except OSError as exc:
        return f"--keep-exact-path {value} cannot be checked: {exc}"
    if not stat.S_ISREG(st.st_mode):
        return (f"--keep-exact-path {value} is not a regular "
                f"file")
    return None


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
    if args.similar_name and args.same_name:
        print("error: --similar-name and --same-name cannot be used "
              "together (opposite name policies)", file=sys.stderr)
        return 2
    if args.report_html:
        problem = report_path_problem(args.report_html,
                                      "--report-html")
        if problem is not None:
            # Same preflight as --csv: refuse before scanning or
            # deleting, not after a --delete run already happened.
            print(f"error: {problem}", file=sys.stderr)
            return 2
    # --report-csv-pretty: no value = aligned table on stdout,
    # a FILE value = aligned table written there like --csv.
    csv_pretty_stdout = args.report_csv_pretty is _CSV_PRETTY_STDOUT
    csv_pretty_file = (None if csv_pretty_stdout
                       else args.report_csv_pretty)
    if csv_pretty_stdout and (args.json or args.report_json_pretty):
        print("error: --report-csv-pretty without a FILE writes "
              "the table to stdout and cannot be combined with "
              "--json/--report-json-pretty (both own stdout); "
              "give --report-csv-pretty a FILE or drop the JSON "
              "flag", file=sys.stderr)
        return 2
    if csv_pretty_file is not None:
        problem = report_path_problem(csv_pretty_file,
                                      "--report-csv-pretty")
        if problem is not None:
            print(f"error: {problem}", file=sys.stderr)
            return 2
    # --report-tsv: same three states as --report-csv-pretty.
    tsv_stdout = args.report_tsv is _TSV_STDOUT
    tsv_file = None if tsv_stdout else args.report_tsv
    if tsv_stdout and (args.json or args.report_json_pretty):
        print("error: --report-tsv without a FILE writes "
              "the TSV to stdout and cannot be combined with "
              "--json/--report-json-pretty (both own stdout); "
              "give --report-tsv a FILE or drop the JSON "
              "flag", file=sys.stderr)
        return 2
    if tsv_stdout and csv_pretty_stdout:
        print("error: --report-tsv and --report-csv-pretty "
              "without a FILE both write to stdout and cannot "
              "be combined; give one of them a FILE",
              file=sys.stderr)
        return 2
    if tsv_file is not None:
        problem = report_path_problem(tsv_file, "--report-tsv")
        if problem is not None:
            print(f"error: {problem}", file=sys.stderr)
            return 2
    report_files = [(flag, path) for flag, path in (
        ("--csv", args.csv), ("--report-html", args.report_html),
        ("--report-csv-pretty", csv_pretty_file),
        ("--report-tsv", tsv_file)) if path]
    for i, (flag_a, path_a) in enumerate(report_files):
        for flag_b, path_b in report_files[i + 1:]:
            if _same_report_target(path_a, path_b):
                print(f"error: {flag_a} and {flag_b} must be "
                      f"different files (each report would "
                      f"overwrite the other)", file=sys.stderr)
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
    keep_flags = [flag for flag, chosen in (
        ("--keep-oldest", args.keep_oldest),
        ("--keep-newest", args.keep_newest),
        ("--keep-shortest-path", args.keep_shortest_path),
        ("--keep-largest", args.keep_largest)) if chosen]
    if len(keep_flags) > 1:
        print(f"error: {' and '.join(keep_flags)} cannot be used "
              f"together", file=sys.stderr)
        return 2
    if keep_flags and args.keep is not None:
        print("error: --keep-oldest/--keep-newest/"
              "--keep-shortest-path/--keep-largest cannot be "
              "combined with --keep",
              file=sys.stderr)
        return 2
    if keep_flags and not args.delete:
        print(f"error: {keep_flags[0]} requires --delete",
              file=sys.stderr)
        return 2
    keep_exact_paths = args.keep_exact_path or []
    if keep_exact_paths and (keep_flags or args.keep is not None):
        print("error: --keep-exact-path cannot be combined with "
              "--keep, --keep-oldest, --keep-newest, "
              "--keep-shortest-path or --keep-largest",
              file=sys.stderr)
        return 2
    if keep_exact_paths and not args.delete:
        print("error: --keep-exact-path requires --delete "
              "(use --delete --dry-run to preview)",
              file=sys.stderr)
        return 2
    for value in keep_exact_paths:
        problem = keep_exact_path_problem(value)
        if problem is not None:
            print(f"error: {problem}", file=sys.stderr)
            return 2
    for flag, report_path in report_files:
        for value in keep_exact_paths:
            if _same_report_target(report_path, value):
                # Even when the protected file is in no group,
                # a report must never truncate it.
                print(f"error: {flag} path {report_path} is the "
                      f"--keep-exact-path file {value}; writing "
                      f"the report there would overwrite the "
                      f"protected copy. Choose a different "
                      f"{flag} path.", file=sys.stderr)
                return 2
    if (args.delete and args.keep is None and not keep_flags
            and not keep_exact_paths):
        # The --delete help and the README both say --delete requires
        # --keep, but the old code silently defaulted to 'first' here,
        # so `--delete` with no keep policy at all permanently deleted
        # files under a policy the user never chose. Deletion is the
        # one irreversible action this tool does, so it now refuses
        # instead of guessing which copy survives.
        print("error: --delete requires --keep, --keep-oldest, "
              "--keep-newest, --keep-shortest-path, "
              "--keep-largest or --keep-exact-path "
              "(choose which copy survives)", file=sys.stderr)
        return 2

    # Effective keeper policy: the flags are shorthands for the
    # matching --keep policy; --keep on its own wins when no flag
    # is given; otherwise the default is 'first'.
    if keep_exact_paths:
        keep = EXACT_PATH_POLICY
    elif args.keep_oldest:
        keep = "oldest"
    elif args.keep_newest:
        keep = "newest"
    elif args.keep_shortest_path:
        keep = "shortest-path"
    elif args.keep_largest:
        keep = "largest"
    else:
        keep = args.keep or "first"
    # --report-json-pretty implies --json; both together are the
    # same pretty output.
    json_output = args.json or args.report_json_pretty

    try:
        (groups, scanned, skipped, skipped_links, skipped_excluded,
         skipped_non_regular, skipped_above_max,
         skipped_outside_time_window) = find_duplicates(
            args.path, args.min_size, max_size=args.max_size,
            exclude=args.exclude, progress=args.progress,
            hash_algo=args.hash_algo, min_count=args.min_count,
            newer_than=args.newer_than, older_than=args.older_than,
            same_name=args.same_name)
        # Report-only: similar-name groups are computed for the
        # reports and are never handed to the delete paths below.
        similar_groups = find_similar_name_groups(
            args.path, args.min_size, max_size=args.max_size,
            exclude=args.exclude, hash_algo=args.hash_algo,
            min_count=args.min_count, newer_than=args.newer_than,
            older_than=args.older_than) if args.similar_name else []
    except OSError as exc:
        # FileNotFoundError / NotADirectoryError from a bad path, and
        # PermissionError from an unreadable scan root (see the
        # scandir probe in find_duplicates): all are input errors,
        # reported cleanly instead of a traceback.
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if keep_exact_paths:
        grouped = {_resolved(path) for group in groups
                   for path in group}
        for value in _normalized_exact_paths(keep_exact_paths):
            if value not in grouped:
                print(f"warning: --keep-exact-path {value} is "
                      f"not in any duplicate group; it protects "
                      f"nothing in this run", file=sys.stderr)
    for flag, report_path in (("--csv", args.csv),
                              ("--report-html", args.report_html),
                              ("--report-csv-pretty",
                               csv_pretty_file),
                              ("--report-tsv", tsv_file)):
        if not report_path:
            continue
        collision = report_path_collision(report_path, groups,
                                          similar_groups)
        if collision is not None:
            # Refuse before anything is reported, deleted or
            # written: the report would truncate a scanned file
            # (see report_path_collision), possibly the keeper —
            # the only surviving copy after a --delete run.
            print(f"error: {flag} path {report_path} is the "
                  f"duplicate file {collision}; writing the report "
                  f"there would overwrite it. Choose a different "
                  f"{flag} path.", file=sys.stderr)
            return 2

    # Build the --csv rows now, before any --delete run removes files:
    # the hashes are taken while the files still exist, and the
    # delete/dry-run branches below only update the status column.
    csv_rows = build_csv_rows(groups, keep, args.hash_algo,
                              keep_exact_paths) \
        if args.csv else None
    # The HTML and pretty-CSV reports share the same
    # rows/statuses; build them even without --csv so hashes
    # survive a --delete run.
    exact_rows = csv_rows if csv_rows is not None else (
        build_csv_rows(groups, keep, args.hash_algo,
                       keep_exact_paths)
        if (args.report_html or args.report_csv_pretty is not None
                or args.report_tsv is not None)
        else None)

    def write_reports() -> bool:
        ok = True
        if csv_rows is not None \
                and not write_csv_report(args.csv, csv_rows):
            ok = False
        if args.report_html and not write_html_report(
                args.report_html,
                render_html_report(
                    groups, scanned, args.path, keep=keep,
                    hash_algo=args.hash_algo,
                    similar_groups=similar_groups,
                    similar_name=args.similar_name,
                    exact_rows=exact_rows,
                    min_count=args.min_count,
                    same_name=args.same_name,
                    keep_exact_paths=keep_exact_paths)):
            ok = False
        if csv_pretty_file is not None and not \
                write_csv_pretty_report(csv_pretty_file, exact_rows):
            ok = False
        if tsv_file is not None and not \
                write_tsv_report(tsv_file, exact_rows):
            ok = False
        return ok

    def print_csv_pretty(include_similar: bool = True) -> None:
        # Stdout form: the aligned table, then any similar-name
        # section (report only) so that information is not lost
        # (the --delete/--dry-run summaries print that section
        # themselves, so they pass include_similar=False).
        print(render_csv_pretty(exact_rows), end="")
        if include_similar:
            for line in _similar_section_lines(
                    similar_groups, lambda n: f"{n} byte(s)"):
                print(line)

    def print_tsv(include_similar: bool = True) -> None:
        # Stdout form, mirroring print_csv_pretty.
        print(render_tsv(exact_rows), end="")
        if include_similar:
            for line in _similar_section_lines(
                    similar_groups, lambda n: f"{n} byte(s)"):
                print(line)

    def report():
        if json_output:
            return report_json(
                groups, scanned, args.path, skipped,
                skipped_links, skipped_excluded,
                skipped_non_regular, skipped_above_max,
                hash_algo=args.hash_algo, keep=keep,
                min_count=args.min_count,
                skipped_outside_time_window=skipped_outside_time_window,
                newer_than=args.newer_than, older_than=args.older_than,
                same_name=args.same_name,
                similar_groups=similar_groups,
                similar_name=args.similar_name,
                pretty=args.report_json_pretty,
                keep_exact_paths=keep_exact_paths)
        return report_text(
            groups, scanned, args.path, skipped,
            skipped_links, skipped_excluded,
            skipped_non_regular, skipped_above_max,
            human_readable=args.human_readable, keep=keep,
            min_count=args.min_count,
            skipped_outside_time_window=skipped_outside_time_window,
            same_name=args.same_name, similar_groups=similar_groups,
            similar_name=args.similar_name,
            keep_exact_paths=keep_exact_paths)

    if args.delete:
        if not groups:
            # Similar-name groups alone delete nothing, ever.
            if csv_pretty_stdout:
                print_csv_pretty()
            elif tsv_stdout:
                print_tsv()
            else:
                print(report(), end="")
            if not write_reports():
                return 2
            return 0
        # Decide the keepers once, before anything is deleted, so the
        # preview, the real run and the summaries all name the same
        # surviving copies.
        keeper_groups = [keeper_infos(group, keep,
                                      keep_exact_paths)
                         for group in groups]
        keepers = [info for infos in keeper_groups
                   for info in infos]
        skipped_groups = sum(1 for infos in keeper_groups
                             if not infos)

        def print_kept_lines() -> None:
            for infos in keeper_groups:
                if infos:
                    for keeper, reason in infos:
                        print(f"  kept: {keeper} ({reason})")
                else:
                    print(f"  kept: none "
                          f"({EXACT_PATH_SKIP_REASON})")
        if args.dry_run:
            # Preview only: same keepers, sizes and empty-dir math as
            # the real run, but nothing is deleted, trashed, or
            # removed — so a --delete can be eyeballed first.
            extras, freed, trashed = plan_removal(
                groups, keep, trash=args.trash,
                keep_exact_paths=keep_exact_paths)
            removed_dirs = plan_empty_dirs(args.path, extras) \
                if args.delete_empty_dirs else []
            if json_output:
                print(_json_dumps({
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
                    "similar_name": args.similar_name,
                    "similar_name_groups": [
                        _similar_group_json(g)
                        for g in similar_groups],
                    "newer_than": format_time_filter(args.newer_than),
                    "older_than": format_time_filter(args.older_than),
                    "skipped_outside_time_window":
                        skipped_outside_time_window,
                    "kept_files": [str(k) for k, _ in keepers],
                    "keep_exact_paths": [str(x) for x in
                                         _normalized_exact_paths(
                                             keep_exact_paths)],
                    "skipped_groups": skipped_groups,
                    "destination": "trash" if args.trash else "permanent",
                    "files": [str(p) for p in extras],
                }, pretty=args.report_json_pretty))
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
                print_kept_lines()
                for line in _similar_section_lines(
                        similar_groups, lambda n: f"{n} byte(s)"):
                    print(line)
            if exact_rows is not None:
                for row in exact_rows:
                    if row["status"] == "duplicate":
                        row["status"] = ("would_trash" if args.trash
                                         else "would_delete")
            if csv_pretty_stdout:
                # After the summary, with would_delete statuses.
                print_csv_pretty(include_similar=False)
            elif tsv_stdout:
                print_tsv(include_similar=False)
            if not write_reports():
                return 2
            return 0
        # Which extras existed before the run, so the CSV can tell
        # "deleted"/"trashed" from "gone" (already vanished before the
        # run) and "failed" (still there afterwards).
        existed_before: dict[Path, bool] = {}
        if exact_rows is not None:
            for row in exact_rows:
                if row["status"] == "duplicate":
                    existed_before[row["path"]] = row["path"].exists()
        removed, freed, trashed = remove_extras(
            groups, keep, trash=args.trash,
            keep_exact_paths=keep_exact_paths)
        if exact_rows is not None:
            for row in exact_rows:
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
        if json_output:
            print(_json_dumps({
                "root": str(args.path),
                "removed": removed,
                "freed_bytes": freed,
                "trashed_bytes": trashed,
                "removed_empty_dirs": removed_dirs,
                "keep": keep,
                "kept_policy": keep,
                "min_count": args.min_count,
                "same_name": args.same_name,
                "similar_name": args.similar_name,
                "similar_name_groups": [
                    _similar_group_json(g) for g in similar_groups],
                "newer_than": format_time_filter(args.newer_than),
                "older_than": format_time_filter(args.older_than),
                "skipped_outside_time_window":
                    skipped_outside_time_window,
                "kept_files": [str(k) for k, _ in keepers],
                "keep_exact_paths": [str(x) for x in
                                     _normalized_exact_paths(
                                         keep_exact_paths)],
                "skipped_groups": skipped_groups,
                "destination": "trash" if args.trash else "permanent",
            }, pretty=args.report_json_pretty))
        elif args.trash:
            # Moving to trash frees no space until the trash is emptied.
            print(f"Moved {removed} duplicate file(s) to trash "
                  f"({trashed} byte(s) held in trash; disk space is freed "
                  f"only when the trash is emptied) (kept: {keep})."
                  + (f" Removed {removed_dirs} empty directorie(s)."
                     if removed_dirs else ""))
            print_kept_lines()
        else:
            print(f"Deleted {removed} duplicate file(s), freed {freed} "
                  f"byte(s) (kept: {keep})."
                  + (f" Removed {removed_dirs} empty directorie(s)."
                     if removed_dirs else ""))
            print_kept_lines()
        if not json_output:
            for line in _similar_section_lines(
                    similar_groups, lambda n: f"{n} byte(s)"):
                print(line)
        if csv_pretty_stdout:
            # After the summary, with deleted/trashed statuses.
            print_csv_pretty(include_similar=False)
        elif tsv_stdout:
            print_tsv(include_similar=False)
        if not write_reports():
            return 2
        return 0

    if csv_pretty_stdout:
        print_csv_pretty()
    elif tsv_stdout:
        print_tsv()
    else:
        print(report(), end="")
    if not write_reports():
        return 2
    return 1 if groups or similar_groups else 0


if __name__ == "__main__":
    raise SystemExit(main())
