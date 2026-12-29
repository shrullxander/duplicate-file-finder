#!/usr/bin/env python3
"""Tests for find_duplicates.py — size report, trash accounting, regressions,
progress output, --delete-empty-dirs, --max-size / size suffixes, the
deleted-keeper fix, and the group-sort fix (groups sort by the size already
known from the scan, instead of re-statting a group member), --dry-run
(preview a --delete run without deleting anything), and the parse_size
fix (non-finite sizes like inf/nan are a clean usage error, not an
uncaught OverflowError traceback), --hash-algo (pick the content hash),
and the .trashinfo fix (DeletionDate is local time, not UTC),
--keep-oldest / --keep-newest keeper-policy flags (v1.9.0) with the
per-group "kept" field in text and JSON reports, and the unreadable-root
fix (a root that cannot be listed is an error, not an empty report),
--csv export of the duplicate report (v1.10.0), and the --delete
fix (v1.10.0): --delete with no keep policy used to silently delete
under 'first' although its help and the README say it requires --keep,
--min-count (v1.11.0: only groups with N+ copies are reported or
deleted), and the --csv collision fix (v1.11.0): --csv pointing at a
duplicate file (worst case the keeper, after --delete removed every
other copy) used to truncate it with the report, losing the content,
--newer-than / --older-than mtime filters (v1.12.0: date, date-time,
or duration-ago cutoffs), and the --csv preflight fix (v1.12.0): an
unwritable --csv path used to be discovered only after --delete had
already removed the duplicates, --same-name (v1.13.0: group only
identical basenames, exact/case-sensitive, plus identical content),
and the keeper-replaced fix (v1.13.0): a group member replaced by a
directory or symlink used to be picked as keeper, so --delete
removed every real remaining copy, --similar-name (v1.14.0:
report-only fuzzy-name groups, never auto-deleted) and
--report-html (v1.14.0: standalone escaped HTML report), and the
report-path symlink fix (v1.14.0): a --csv symlink into a missing
directory passed preflight, so --delete ran before the write
failed (a symlink loop crashed with a traceback),
--keep-shortest-path (v1.15.0: keeper = shortest path string,
lexicographic tie-break) and --report-json-pretty (v1.15.0:
pretty JSON, 2-space indent, sorted keys, implies --json), and
the replaced-extra fix (v1.15.0): an extra replaced by a symlink
or non-regular file after the scan used to be unlinked/trashed
and counted as freed at the symlink target's size,
--keep-largest (v1.16.0: keeper = largest allocated on-disk
size, since logical size is identical within a group;
lexicographic tie-break) and --report-csv-pretty (v1.16.0:
aligned table of the --csv rows, to stdout or a FILE), and the
report-target fix (v1.16.0): a FIFO/device --csv target passed
preflight, so --delete ran before the report write blocked,
was discarded, or failed,
--keep-exact-path (v1.17.0: keeper = the exact protected
path(s), repeatable; groups with no protected copy are
skipped, never deleted from) and --report-tsv (v1.17.0:
tab-separated --csv rows to stdout or a FILE, tabs/newlines
in paths escaped), and the keeper-vanishes fix (v1.17.0):
a keeper deleted/replaced while an earlier extra was being
removed used to go unnoticed, so the remaining extras were
still removed and the group lost every copy.

Run:  python -m unittest test_find_duplicates -v
All fixtures use files of known sizes so the wasted-bytes arithmetic can
be checked exactly:

    group A: 3 files x 100 bytes, same content  -> wasted 200, total 300
    group B: 2 files x 1000 bytes, same content -> wasted 1000, total 2000
    group E: 2 empty files                     -> wasted 0, total 0
    unique : 1 file x 50 bytes, unique content -> not grouped

    total wasted = 1200, total duplicate bytes = 2300,
    wasted share = 1200 / 2300 = 52.2%
"""

import contextlib
import csv
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import find_duplicates as fd

SCRIPT = Path(__file__).resolve().parent / "find_duplicates.py"


def build_fixture(root: Path) -> None:
    (root / "a1.txt").write_bytes(b"A" * 100)
    (root / "a2.txt").write_bytes(b"A" * 100)
    (root / "a3.txt").write_bytes(b"A" * 100)
    (root / "b1.bin").write_bytes(b"B" * 1000)
    (root / "b2.bin").write_bytes(b"B" * 1000)
    (root / "c.txt").write_bytes(b"C" * 50)
    (root / "e1.txt").write_bytes(b"")
    (root / "e2.txt").write_bytes(b"")


class SizeReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        build_fixture(self.root)
        (self.groups, self.scanned, self.skipped, self.links,
         self.excluded, self.nonreg,
         self.skipped_max, self.skipped_time) = fd.find_duplicates(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_groups_found_and_ordered_by_waste_desc(self):
        # Group B (1000 wasted) sorts before group A (200 wasted);
        # empty group E (0 wasted) sorts last.
        self.assertEqual(self.scanned, 8)
        self.assertEqual(len(self.groups), 3)
        self.assertEqual([len(g) for g in self.groups], [2, 3, 2])
        self.assertEqual([fd.wasted_bytes(g) for g in self.groups],
                         [1000, 200, 0])

    def test_wasted_and_total_bytes_arithmetic(self):
        by_waste = sorted(self.groups, key=fd.wasted_bytes)
        empty, a, b = by_waste
        self.assertEqual((fd.wasted_bytes(a), fd.total_bytes(a)), (200, 300))
        self.assertEqual((fd.wasted_bytes(b), fd.total_bytes(b)),
                         (1000, 2000))
        self.assertEqual((fd.wasted_bytes(empty), fd.total_bytes(empty)),
                         (0, 0))

    def test_text_report_size_numbers(self):
        text = fd.report_text(self.groups, self.scanned, self.root,
                              self.skipped, self.links)
        self.assertIn("3 files, 100 byte(s) each, 300 byte(s) total "
                      "(200 byte(s) wasted)", text)
        self.assertIn("2 files, 1000 byte(s) each, 2000 byte(s) total "
                      "(1000 byte(s) wasted)", text)
        self.assertIn("Size report", text)
        self.assertIn("Total wasted: 1200 byte(s)", text)
        self.assertIn("Total in duplicate files: 2300 byte(s)", text)
        self.assertIn("Wasted share: 52.2% of duplicate bytes", text)

    def test_json_report_size_numbers(self):
        payload = json.loads(fd.report_json(
            self.groups, self.scanned, self.root, self.skipped, self.links))
        self.assertEqual(payload["total_wasted_bytes"], 1200)
        self.assertEqual(payload["total_duplicate_bytes"], 2300)
        self.assertEqual(payload["total_wasted_bytes_human"], "1.17 KiB")
        by_waste = {g["wasted_bytes"]: g for g in payload["groups"]}
        self.assertEqual(by_waste[200]["total_bytes"], 300)
        self.assertEqual(by_waste[1000]["total_bytes"], 2000)
        self.assertEqual(by_waste[1000]["total_bytes_human"], "1.95 KiB")
        self.assertEqual(by_waste[1000]["wasted_bytes_human"], "1000 B")

    def test_human_readable_text_report(self):
        text = fd.report_text(self.groups, self.scanned, self.root,
                              self.skipped, self.links, human_readable=True)
        self.assertIn("100 B each, 300 B total (200 B wasted)", text)
        self.assertIn("1000 B each, 1.95 KiB total (1000 B wasted)", text)
        self.assertIn("Total wasted: 1.17 KiB", text)
        self.assertIn("Total in duplicate files: 2.25 KiB", text)

    def test_format_bytes(self):
        cases = {0: "0 B", 512: "512 B", 1024: "1 KiB", 1536: "1.5 KiB",
                 1200: "1.17 KiB", 1048576: "1 MiB",
                 1835008: "1.75 MiB", 1073741824: "1 GiB"}
        for n, expected in cases.items():
            with self.subTest(n=n):
                self.assertEqual(fd.format_bytes(n), expected)


class CLITests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        build_fixture(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args, env_extra=None):
        env = dict(os.environ)
        env.update(env_extra or {})
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root), *args],
            capture_output=True, text=True, env=env)

    def test_cli_text_report_exit_1_and_totals(self):
        proc = self.run_cli()
        self.assertEqual(proc.returncode, 1)
        self.assertIn("Total wasted: 1200 byte(s)", proc.stdout)
        self.assertIn("Total in duplicate files: 2300 byte(s)", proc.stdout)

    def test_cli_human_readable_flag(self):
        proc = self.run_cli("--human-readable")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("Total wasted: 1.17 KiB", proc.stdout)
        proc = self.run_cli("-H")
        self.assertIn("Total wasted: 1.17 KiB", proc.stdout)

    def test_cli_json_totals(self):
        proc = self.run_cli("--json")
        self.assertEqual(proc.returncode, 1)  # duplicates found, report mode
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["total_wasted_bytes"], 1200)
        self.assertEqual(payload["total_duplicate_bytes"], 2300)

    def test_cli_trash_requires_delete(self):
        proc = self.run_cli("--trash")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--trash requires --delete", proc.stderr)

    def test_cli_no_duplicates_exit_0(self):
        empty = self.root / "only-unique"
        empty.mkdir()
        (empty / "x.txt").write_bytes(b"unique")
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), str(empty)],
            capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("No duplicate files found.", proc.stdout)


class RegressionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_hard_link_is_not_a_duplicate(self):
        (self.root / "orig.txt").write_bytes(b"X" * 64)
        os.link(self.root / "orig.txt", self.root / "link.txt")
        groups, scanned, _, skipped_links, _, _, _, _ = fd.find_duplicates(
            self.root)
        self.assertEqual(groups, [])
        self.assertEqual(scanned, 2)
        self.assertEqual(skipped_links, 1)

    def test_hard_link_plus_real_copy_groups_only_real_copy(self):
        (self.root / "orig.txt").write_bytes(b"X" * 64)
        os.link(self.root / "orig.txt", self.root / "link.txt")
        (self.root / "copy.txt").write_bytes(b"X" * 64)
        groups, _, _, skipped_links, _, _, _, _ = fd.find_duplicates(self.root)
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0]), 2)  # orig + copy, not the hard link
        self.assertEqual(skipped_links, 1)

    def test_same_size_different_content_not_grouped(self):
        (self.root / "a.bin").write_bytes(b"A" * 100)
        (self.root / "b.bin").write_bytes(b"B" * 100)
        groups, _, _, _, _, _, _, _ = fd.find_duplicates(self.root)
        self.assertEqual(groups, [])

    def test_min_size_excludes_empty_group(self):
        (self.root / "e1.txt").write_bytes(b"")
        (self.root / "e2.txt").write_bytes(b"")
        groups, _, skipped, _, _, _, _, _ = fd.find_duplicates(
            self.root, min_size=1)
        self.assertEqual(groups, [])
        self.assertEqual(skipped, 2)
        groups, _, _, _, _, _, _, _ = fd.find_duplicates(self.root, min_size=0)
        self.assertEqual(len(groups), 1)

    def test_unreadable_directory_warns(self):
        import io
        from contextlib import redirect_stderr
        err = io.StringIO()
        exc = OSError(13, "Permission denied", "/nope")
        with redirect_stderr(err):
            fd._walk_error(exc)
        self.assertIn("warning: cannot list directory", err.getvalue())


class TrashAccountingTests(unittest.TestCase):
    """Regression: moving to trash must never be reported as freed space."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        build_fixture(self.root)
        self.groups, _, _, _, _, _, _, _ = fd.find_duplicates(self.root)
        # Force the freedesktop fallback (send2trash is not installed in
        # this environment, but be explicit) and point HOME at a temp dir
        # so the test never touches the real trash.
        self._send2trash = fd.send2trash
        fd.send2trash = None
        self.home = tempfile.TemporaryDirectory()
        self._home = os.environ.get("HOME")
        os.environ["HOME"] = self.home.name

    def tearDown(self):
        fd.send2trash = self._send2trash
        if self._home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self._home
        self.home.cleanup()
        self.tmp.cleanup()

    def _group_a(self):
        for g in self.groups:
            if len(g) == 3:
                return g
        raise AssertionError("group A not found")

    def test_trash_counts_trashed_not_freed(self):
        group = self._group_a()
        removed, freed, trashed = fd.remove_extras(
            [group], "first", trash=True)
        self.assertEqual((removed, freed, trashed), (2, 0, 200))
        self.assertTrue(group[0].exists())  # keeper survives
        self.assertFalse(group[1].exists())
        self.assertFalse(group[2].exists())
        trash_files = list(
            (Path(self.home.name) / ".local" / "share" / "Trash"
             / "files").iterdir())
        self.assertEqual(len(trash_files), 2)
        self.assertEqual(sum(p.stat().st_size for p in trash_files), 200)

    def test_permanent_delete_counts_freed(self):
        group = self._group_a()
        removed, freed, trashed = fd.remove_extras(
            [group], "first", trash=False)
        self.assertEqual((removed, freed, trashed), (2, 200, 0))

    def test_failed_trash_never_deletes(self):
        group = self._group_a()
        real_trash = fd.move_to_trash
        fd.move_to_trash = lambda p: False  # noqa: ARG005 - simulate failure
        try:
            removed, freed, trashed = fd.remove_extras(
                [group], "first", trash=True)
        finally:
            fd.move_to_trash = real_trash
        self.assertEqual((removed, freed, trashed), (0, 0, 0))
        for p in group:
            self.assertTrue(p.exists())

    def test_cli_trash_reports_trashed_not_freed(self):
        env = dict(os.environ)
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root),
             "--delete", "--keep", "first", "--trash", "--json"],
            capture_output=True, text=True, env=env)
        self.assertEqual(proc.returncode, 0)
        payload = json.loads(proc.stdout)
        # Group A: 2 trashed x 100, group B: 1 trashed x 1000,
        # group E: 1 trashed x 0  -> 4 removed, 0 freed, 1200 trashed.
        self.assertEqual(payload["removed"], 4)
        self.assertEqual(payload["freed_bytes"], 0)
        self.assertEqual(payload["trashed_bytes"], 1200)
        self.assertEqual(payload["destination"], "trash")


class ExcludeTests(unittest.TestCase):
    """--exclude: matching files never reach groups, reports or deletes."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        # log group, top level and nested (same content + size -> 1 group)
        (self.root / "a1.log").write_bytes(b"L" * 100)
        (self.root / "a2.log").write_bytes(b"L" * 100)
        (self.root / "sub").mkdir()
        (self.root / "sub" / "c1.log").write_bytes(b"L" * 100)
        (self.root / "sub" / "c2.log").write_bytes(b"L" * 100)
        # surviving group
        (self.root / "b1.txt").write_bytes(b"T" * 100)
        (self.root / "b2.txt").write_bytes(b"T" * 100)
        # directory-name group
        (self.root / "node_modules").mkdir()
        (self.root / "node_modules" / "d1.txt").write_bytes(b"N" * 100)
        (self.root / "node_modules" / "d2.txt").write_bytes(b"N" * 100)
        # relative-path group
        (self.root / "sub" / "x.tmp").write_bytes(b"P" * 100)
        (self.root / "sub" / "y.tmp").write_bytes(b"P" * 100)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root), *args],
            capture_output=True, text=True)

    def _scan(self, *exclude):
        return fd.find_duplicates(self.root, exclude=list(exclude))

    def test_exclude_by_extension_at_any_depth(self):
        groups, scanned, _, _, excluded, _, _, _ = self._scan("*.log")
        self.assertEqual(excluded, 4)   # a1, a2, sub/c1, sub/c2
        self.assertEqual(scanned, 6)    # b1, b2, d1, d2, x, y
        self.assertEqual(len(groups), 3)  # b, node_modules, tmp groups
        self.assertFalse(any(p.suffix == ".log" for g in groups for p in g))

    def test_exclude_comma_separated_and_repeatable(self):
        groups, scanned, _, _, excluded, _, _, _ = self._scan(
            "*.log,*.tmp", "node_modules")
        self.assertEqual(excluded, 8)
        self.assertEqual(scanned, 2)  # only b1, b2
        self.assertEqual(len(groups), 1)
        self.assertEqual([p.name for p in groups[0]], ["b1.txt", "b2.txt"])

    def test_exclude_directory_name_skips_whole_tree(self):
        groups, _, _, _, excluded, _, _, _ = self._scan("node_modules")
        self.assertEqual(excluded, 2)
        self.assertEqual(len(groups), 3)  # log (4 files), b, tmp groups
        self.assertFalse(any("node_modules" in p.parts
                             for g in groups for p in g))

    def test_exclude_relative_path_pattern(self):
        groups, _, _, _, excluded, _, _, _ = self._scan("sub/*.tmp")
        self.assertEqual(excluded, 2)
        self.assertEqual(len(groups), 3)  # log (4 files), b, node_modules
        self.assertFalse(any(p.suffix == ".tmp" for g in groups for p in g))

    def test_excluded_files_absent_from_reports(self):
        groups, scanned, skipped, links, excluded, nonreg, skipped_max, _ = self._scan(
            "*.log")
        text = fd.report_text(groups, scanned, self.root, skipped, links,
                              excluded, nonreg)
        self.assertIn("Skipped 4 file(s) excluded by --exclude.", text)
        self.assertNotIn("a1.log", text)
        self.assertNotIn("c1.log", text)
        # Only b (100) + node_modules (100) + tmp (100) wasted remain.
        self.assertIn("Total wasted: 300 byte(s)", text)
        payload = json.loads(fd.report_json(
            groups, scanned, self.root, skipped, links, excluded, nonreg))
        self.assertEqual(payload["skipped_excluded"], 4)
        self.assertEqual(payload["total_wasted_bytes"], 300)
        self.assertNotIn("a1.log", json.dumps(payload))

    def test_cli_exclude_flag(self):
        proc = self.run_cli("--exclude", "*.log")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("Skipped 4 file(s) excluded by --exclude.",
                      proc.stdout)
        self.assertIn("Total wasted: 300 byte(s)", proc.stdout)
        self.assertNotIn("a1.log", proc.stdout)

    def test_cli_exclude_comma_separated(self):
        proc = self.run_cli("--exclude", "*.log,*.tmp",
                            "--exclude", "node_modules")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("Skipped 8 file(s) excluded by --exclude.",
                      proc.stdout)
        self.assertIn("Total wasted: 100 byte(s)", proc.stdout)

    def test_cli_exclude_keeps_excluded_files_on_delete(self):
        proc = self.run_cli("--delete", "--keep", "first",
                            "--exclude", "*.log")
        self.assertEqual(proc.returncode, 0)
        for name in ("a1.log", "a2.log", "sub/c1.log", "sub/c2.log"):
            self.assertTrue((self.root / name).exists(),
                            f"excluded {name} must survive --delete")
        self.assertTrue((self.root / "b1.txt").exists())
        self.assertFalse((self.root / "b2.txt").exists())


class NonRegularFileTests(unittest.TestCase):
    """Regression: a FIFO in the tree used to hang the scan forever.

    A FIFO and an empty regular file share size 0, so the FIFO was a
    hash candidate and opening it for reading blocked until a writer
    appeared — i.e. forever. The scan runs in a subprocess with a
    timeout so a regression fails the test instead of hanging the suite.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _scan_in_subprocess(self):
        code = (
            "import sys, json\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "import find_duplicates as fd\n"
            "from pathlib import Path\n"
            "r = fd.find_duplicates(Path(sys.argv[2]))\n"
            "print(json.dumps({'groups': [[str(p) for p in g] for g in r[0]],"
            " 'scanned': r[1], 'skipped_non_regular': r[5]}))\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code, str(SCRIPT.parent), str(self.root)],
            capture_output=True, text=True, timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_fifo_does_not_hang_scan(self):
        if not hasattr(os, "mkfifo"):
            self.skipTest("os.mkfifo not available")
        (self.root / "empty.txt").write_bytes(b"")
        os.mkfifo(self.root / "myfifo")
        result = self._scan_in_subprocess()
        self.assertEqual(result["groups"], [])  # only one regular file
        self.assertEqual(result["scanned"], 2)
        self.assertEqual(result["skipped_non_regular"], 1)

    def test_unix_socket_is_skipped_but_real_dupes_still_found(self):
        import socket
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.bind(str(self.root / "sock"))
            (self.root / "a.txt").write_bytes(b"data")
            (self.root / "b.txt").write_bytes(b"data")
            result = self._scan_in_subprocess()
        finally:
            sock.close()
        self.assertEqual(result["skipped_non_regular"], 1)
        self.assertEqual(len(result["groups"]), 1)
        self.assertEqual(len(result["groups"][0]), 2)


class ProgressTests(unittest.TestCase):
    """--progress: periodic stderr lines while a large scan runs."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        # 250 identical files: same size and content, so all are hashed.
        for i in range(250):
            (self.root / f"dup-{i:03d}.txt").write_bytes(b"D" * 100)

    def tearDown(self):
        self.tmp.cleanup()

    def test_progress_lines_during_scan_and_hash(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            groups, scanned, *_ = fd.find_duplicates(self.root, progress=True)
        self.assertEqual(len(groups), 1)
        self.assertEqual(scanned, 250)
        output = err.getvalue()
        self.assertIn("progress: scanned 200 files...", output)
        self.assertIn("progress: hashed 50 files...", output)
        self.assertIn("progress: hashed 250 files...", output)

    def test_progress_off_by_default(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            fd.find_duplicates(self.root)
        self.assertEqual(err.getvalue(), "")

    def test_cli_progress_flag(self):
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root), "--progress"],
            capture_output=True, text=True)
        self.assertEqual(proc.returncode, 1)  # duplicates found
        self.assertIn("progress: scanned 200 files...", proc.stderr)
        self.assertIn("progress: hashed 50 files...", proc.stderr)
        # Progress never leaks into stdout, so --json stays parseable
        # and the text report stays clean.
        self.assertNotIn("progress:", proc.stdout)


class DeleteEmptyDirsTests(unittest.TestCase):
    """--delete-empty-dirs: prune directories left empty by a --delete run."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        # 3 copies of the same 100-byte content: keeper in aaa/, the
        # other two in zzz/ and zzz/inner/ (both dirs empty after delete).
        (self.root / "aaa").mkdir()
        (self.root / "aaa" / "x.txt").write_bytes(b"D" * 100)
        (self.root / "zzz" / "inner").mkdir(parents=True)
        (self.root / "zzz" / "y.txt").write_bytes(b"D" * 100)
        (self.root / "zzz" / "inner" / "w.txt").write_bytes(b"D" * 100)
        # A directory that stays non-empty, and one already empty.
        (self.root / "keep2").mkdir()
        (self.root / "keep2" / "unique.txt").write_bytes(b"U" * 50)
        (self.root / "old-empty").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root), *args],
            capture_output=True, text=True)

    def test_remove_empty_dirs_deepest_first(self):
        groups, *_ = fd.find_duplicates(self.root)
        fd.remove_extras(groups, "first")
        self.assertFalse((self.root / "zzz" / "y.txt").exists())
        self.assertFalse((self.root / "zzz" / "inner" / "w.txt").exists())
        removed = fd.remove_empty_dirs(self.root)
        # zzz/inner, zzz, and the pre-existing old-empty: 3 dirs.
        self.assertEqual(removed, 3)
        self.assertFalse((self.root / "zzz").exists())
        self.assertFalse((self.root / "old-empty").exists())
        self.assertTrue((self.root / "aaa" / "x.txt").exists())
        self.assertTrue((self.root / "keep2" / "unique.txt").exists())
        self.assertTrue(self.root.exists())  # root itself never removed

    def test_remove_empty_dirs_keeps_nonempty_and_is_idempotent(self):
        self.assertEqual(fd.remove_empty_dirs(self.root), 1)  # old-empty
        self.assertEqual(fd.remove_empty_dirs(self.root), 0)
        self.assertTrue((self.root / "zzz").exists())
        self.assertTrue((self.root / "keep2").exists())

    def test_cli_delete_with_flag_removes_dirs(self):
        proc = self.run_cli("--delete", "--keep", "first",
                            "--delete-empty-dirs")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("Removed 3 empty directorie(s).", proc.stdout)
        self.assertFalse((self.root / "zzz").exists())
        self.assertTrue((self.root / "aaa" / "x.txt").exists())

    def test_cli_delete_without_flag_keeps_dirs(self):
        proc = self.run_cli("--delete", "--keep", "first")
        self.assertEqual(proc.returncode, 0)
        self.assertNotIn("empty directorie(s)", proc.stdout)
        self.assertTrue((self.root / "zzz").exists())
        self.assertTrue((self.root / "old-empty").exists())

    def test_cli_delete_empty_dirs_requires_delete(self):
        proc = self.run_cli("--delete-empty-dirs")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--delete-empty-dirs requires --delete", proc.stderr)

    def test_cli_json_reports_removed_empty_dirs(self):
        proc = self.run_cli("--delete", "--keep", "first",
                            "--delete-empty-dirs", "--json")
        self.assertEqual(proc.returncode, 0)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["removed"], 2)
        self.assertEqual(payload["removed_empty_dirs"], 3)


class DeletedGroupMemberTests(unittest.TestCase):
    """Regression: a group member deleted between scan and report used
    to crash report_text/report_json with FileNotFoundError, because
    they statted group[0] blindly (same TOCTOU class as the group-sort
    fix). All copies share one size, so any surviving member gives the
    right number; only a group with no members left reports 0."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        build_fixture(self.root)
        (self.groups, self.scanned, self.skipped, self.links,
         self.excluded, self.nonreg,
         self.skipped_max, self.skipped_time) = fd.find_duplicates(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def _group_b(self):
        for g in self.groups:
            if len(g) == 2 and g[0].name.startswith("b"):
                return g
        raise AssertionError("group B not found")

    def test_report_survives_deleted_first_member(self):
        group_b = self._group_b()
        group_b[0].unlink()  # the member the old code statted
        self.assertEqual(fd.wasted_bytes(group_b), 1000)
        self.assertEqual(fd.total_bytes(group_b), 2000)
        text = fd.report_text(self.groups, self.scanned, self.root,
                              self.skipped, self.links)
        self.assertIn("2 files, 1000 byte(s) each, 2000 byte(s) total "
                      "(1000 byte(s) wasted)", text)
        self.assertIn("Total wasted: 1200 byte(s)", text)
        payload = json.loads(fd.report_json(
            self.groups, self.scanned, self.root, self.skipped, self.links))
        by_waste = {g["wasted_bytes"]: g for g in payload["groups"]}
        self.assertEqual(by_waste[1000]["size_bytes"], 1000)
        self.assertEqual(payload["total_wasted_bytes"], 1200)

    def test_report_survives_all_members_deleted(self):
        group_b = self._group_b()
        for p in group_b:
            p.unlink()
        self.assertEqual(fd.wasted_bytes(group_b), 0)
        self.assertEqual(fd.total_bytes(group_b), 0)
        text = fd.report_text(self.groups, self.scanned, self.root,
                              self.skipped, self.links)
        self.assertIn("Total wasted: 200 byte(s)", text)  # only group A left
        payload = json.loads(fd.report_json(
            self.groups, self.scanned, self.root, self.skipped, self.links))
        self.assertEqual(payload["total_wasted_bytes"], 200)


class ParseSizeTests(unittest.TestCase):
    """parse_size: plain bytes and B/KB/MB/GB/TB suffixes, shared by
    --min-size and --max-size."""

    def test_plain_bytes(self):
        self.assertEqual(fd.parse_size("1024"), 1024)
        self.assertEqual(fd.parse_size("0"), 0)
        self.assertEqual(fd.parse_size(512), 512)

    def test_suffixes(self):
        self.assertEqual(fd.parse_size("1B"), 1)
        self.assertEqual(fd.parse_size("1KB"), 1024)
        self.assertEqual(fd.parse_size("1kb"), 1024)  # case-insensitive
        self.assertEqual(fd.parse_size("1MB"), 1024 ** 2)
        self.assertEqual(fd.parse_size("1GB"), 1024 ** 3)
        self.assertEqual(fd.parse_size("1TB"), 1024 ** 4)
        self.assertEqual(fd.parse_size(" 1KB "), 1024)  # surrounding space

    def test_fractional_suffix(self):
        self.assertEqual(fd.parse_size("1.5KB"), 1536)
        self.assertEqual(fd.parse_size("2.5MB"), 2621440)

    def test_invalid_sizes_raise(self):
        import argparse
        for bad in ("", "KB", "10XB", "-5", "-1KB", "1.5.2KB", "abc",
                    "1K"):
            with self.subTest(bad=bad):
                with self.assertRaises(argparse.ArgumentTypeError):
                    fd.parse_size(bad)


class MaxSizeTests(unittest.TestCase):
    """--max-size: skip files above the given size (same suffix format
    as --min-size); combine both flags to scan a size window."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        build_fixture(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root), *args],
            capture_output=True, text=True)

    def test_max_size_excludes_large_group(self):
        # Group B (1000 bytes) is above 500; groups A (100) and E (0)
        # survive, and the two B files are counted separately.
        groups, scanned, _, _, _, _, skipped_max, _ = fd.find_duplicates(
            self.root, max_size=500)
        self.assertEqual(scanned, 8)
        self.assertEqual(skipped_max, 2)
        self.assertEqual(len(groups), 2)
        self.assertEqual([fd.wasted_bytes(g) for g in groups], [200, 0])

    def test_max_size_zero_keeps_only_empty_files(self):
        groups, _, _, _, _, _, skipped_max, _ = fd.find_duplicates(
            self.root, max_size=0)
        self.assertEqual(len(groups), 1)  # only the empty group E
        self.assertEqual(fd.wasted_bytes(groups[0]), 0)
        self.assertEqual(skipped_max, 6)

    def test_min_and_max_form_a_size_window(self):
        # min 50 drops the empty group, max 500 drops group B;
        # only group A (100 bytes) remains.
        groups, _, skipped_min, _, _, _, skipped_max, _ = fd.find_duplicates(
            self.root, min_size=50, max_size=500)
        self.assertEqual(len(groups), 1)
        self.assertEqual(fd.wasted_bytes(groups[0]), 200)
        self.assertEqual(skipped_min, 2)   # e1, e2
        self.assertEqual(skipped_max, 2)   # b1, b2

    def test_max_size_accepts_suffix_string(self):
        groups, _, _, _, _, _, skipped_max, _ = fd.find_duplicates(
            self.root, max_size=fd.parse_size("1KB"))
        self.assertEqual(len(groups), 3)  # 1000-byte group B fits in 1KB
        self.assertEqual(skipped_max, 0)

    def test_skipped_above_max_in_reports(self):
        groups, scanned, skipped, links, excluded, nonreg, skipped_max, _ = (
            fd.find_duplicates(self.root, max_size=500))
        text = fd.report_text(groups, scanned, self.root, skipped, links,
                              excluded, nonreg, skipped_max)
        self.assertIn("Skipped 2 file(s) above --max-size.", text)
        self.assertIn("Total wasted: 200 byte(s)", text)
        payload = json.loads(fd.report_json(
            groups, scanned, self.root, skipped, links, excluded, nonreg,
            skipped_max))
        self.assertEqual(payload["skipped_above_max_size"], 2)
        self.assertEqual(payload["total_wasted_bytes"], 200)

    def test_cli_max_size_flag(self):
        proc = self.run_cli("--max-size", "500")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("Skipped 2 file(s) above --max-size.", proc.stdout)
        self.assertIn("Total wasted: 200 byte(s)", proc.stdout)
        self.assertNotIn("b1.bin", proc.stdout)

    def test_cli_max_size_suffix_and_min_size_suffix(self):
        proc = self.run_cli("--max-size", "1KB")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("Total wasted: 1200 byte(s)", proc.stdout)
        # 500B keeps only group B (1000-byte files); group A (100 bytes)
        # and the empty group are below the minimum.
        proc = self.run_cli("--min-size", "500B")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("Total wasted: 1000 byte(s)", proc.stdout)
        self.assertNotIn("a1.txt", proc.stdout)

    def test_cli_max_below_min_is_usage_error(self):
        proc = self.run_cli("--min-size", "200", "--max-size", "100")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--max-size must be >= --min-size", proc.stderr)

    def test_cli_bad_max_size_is_usage_error(self):
        proc = self.run_cli("--max-size", "10XB")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("invalid size", proc.stderr)


class DeletedKeeperTests(unittest.TestCase):
    """Regression: a group member deleted between the scan and a
    --delete run used to break remove_extras. With --keep newest /
    oldest the old choose_keeper statted every member blindly, so one
    deleted copy crashed the whole run with a FileNotFoundError
    traceback; with --keep first it returned the deleted group[0] as
    keeper, so no surviving file matched it and every remaining copy
    was deleted."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "a.txt").write_bytes(b"D" * 100)
        (self.root / "b.txt").write_bytes(b"D" * 100)
        # Distinct mtimes so newest/oldest are unambiguous.
        os.utime(self.root / "a.txt", (1_000_000_000, 1_000_000_000))
        os.utime(self.root / "b.txt", (1_000_000_100, 1_000_000_100))
        (self.groups, *_rest) = fd.find_duplicates(self.root)
        self.assertEqual(len(self.groups), 1)

    def tearDown(self):
        self.tmp.cleanup()

    def test_newest_keeper_deleted_survivor_is_kept(self):
        (self.root / "b.txt").unlink()  # the newest copy is gone
        self.assertEqual(fd.choose_keeper(self.groups[0], "newest"),
                         self.root / "a.txt")
        removed, freed, trashed = fd.remove_extras(
            self.groups, "newest")
        self.assertEqual((removed, freed, trashed), (0, 0, 0))
        self.assertTrue((self.root / "a.txt").exists())

    def test_oldest_keeper_deleted_survivor_is_kept(self):
        (self.root / "a.txt").unlink()  # the oldest copy is gone
        self.assertEqual(fd.choose_keeper(self.groups[0], "oldest"),
                         self.root / "b.txt")
        removed, freed, trashed = fd.remove_extras(
            self.groups, "oldest")
        self.assertEqual((removed, freed, trashed), (0, 0, 0))
        self.assertTrue((self.root / "b.txt").exists())

    def test_first_keeper_deleted_survivor_is_not_deleted(self):
        (self.root / "a.txt").unlink()  # group[0], the 'first' keeper
        self.assertEqual(fd.choose_keeper(self.groups[0], "first"),
                         self.root / "b.txt")
        removed, freed, trashed = fd.remove_extras(self.groups, "first")
        self.assertEqual((removed, freed, trashed), (0, 0, 0))
        self.assertTrue((self.root / "b.txt").exists())

    def test_all_members_deleted_is_a_noop_not_a_crash(self):
        (self.root / "a.txt").unlink()
        (self.root / "b.txt").unlink()
        for keep in ("first", "newest", "oldest"):
            removed, freed, trashed = fd.remove_extras(self.groups, keep)
            self.assertEqual((removed, freed, trashed), (0, 0, 0))


class DryRunTests(unittest.TestCase):
    """--dry-run: preview a --delete run without deleting anything."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        build_fixture(self.root)
        (self.groups, *_rest) = fd.find_duplicates(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root), *args],
            capture_output=True, text=True)

    def test_plan_removal_matches_remove_extras(self):
        # Same keepers, same byte counts as the real delete — the
        # preview must describe exactly what --delete would do.
        extras, freed, trashed = fd.plan_removal(self.groups, "first")
        self.assertEqual(len(extras), 4)  # 2 from A, 1 from B, 1 from E
        self.assertEqual(freed, 1200)
        self.assertEqual(trashed, 0)
        extras_t, freed_t, trashed_t = fd.plan_removal(
            self.groups, "first", trash=True)
        self.assertEqual((len(extras_t), freed_t, trashed_t),
                         (4, 0, 1200))
        removed, freed_r, trashed_r = fd.remove_extras(self.groups, "first")
        self.assertEqual((removed, freed_r, trashed_r), (4, 1200, 0))

    def test_plan_empty_dirs_matches_remove_empty_dirs(self):
        (self.root / "sub").mkdir()
        (self.root / "sub" / "d1.txt").write_bytes(b"A" * 100)
        (self.root / "sub" / "d2.txt").write_bytes(b"A" * 100)
        groups, *_ = fd.find_duplicates(self.root)
        extras, _, _ = fd.plan_removal(groups, "first")
        planned = fd.plan_empty_dirs(self.root, extras)
        self.assertEqual([str(p.relative_to(self.root)) for p in planned],
                         ["sub"])
        fd.remove_extras(groups, "first")
        self.assertEqual(fd.remove_empty_dirs(self.root), 1)

    def test_cli_dry_run_deletes_nothing(self):
        proc = self.run_cli("--delete", "--keep", "first", "--dry-run")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("DRY RUN", proc.stdout)
        self.assertIn("Would delete 4 duplicate file(s)", proc.stdout)
        self.assertIn("freeing 1200 byte(s)", proc.stdout)
        # Nothing was touched: every fixture file is still there.
        for name in ("a1.txt", "a2.txt", "a3.txt", "b1.bin", "b2.bin",
                     "c.txt", "e1.txt", "e2.txt"):
            self.assertTrue((self.root / name).exists(), name)

    def test_cli_dry_run_json(self):
        proc = self.run_cli("--delete", "--keep", "first", "--dry-run",
                            "--json")
        self.assertEqual(proc.returncode, 0)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["dry_run"])
        self.assertEqual(payload["would_remove"], 4)
        self.assertEqual(payload["freed_bytes"], 1200)
        self.assertEqual(len(payload["files"]), 4)
        for name in ("a1.txt", "a2.txt", "a3.txt", "b1.bin", "b2.bin"):
            self.assertTrue((self.root / name).exists(), name)

    def test_cli_dry_run_trash_wording(self):
        proc = self.run_cli("--delete", "--keep", "first", "--trash",
                            "--dry-run")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("Would move 4 duplicate file(s) to trash", proc.stdout)
        self.assertTrue((self.root / "a2.txt").exists())

    def test_cli_dry_run_requires_delete(self):
        proc = self.run_cli("--dry-run")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--dry-run requires --delete", proc.stderr)

    def test_cli_dry_run_no_duplicates_is_report(self):
        (self.root / "a2.txt").unlink()
        (self.root / "a3.txt").unlink()
        (self.root / "b2.bin").unlink()
        (self.root / "e2.txt").unlink()
        proc = self.run_cli("--delete", "--keep", "first", "--dry-run")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("No duplicate files found.", proc.stdout)


class ParseSizeFiniteTests(unittest.TestCase):
    """parse_size() must reject non-finite numbers with a clean usage
    error: float("inf") parses fine, but int(inf) raises OverflowError,
    which argparse does NOT convert into an error — so --min-size inf
    used to crash with an uncaught traceback."""

    def test_inf_and_nan_rejected(self):
        import argparse
        for bad in ("inf", "-inf", "infKB", "nan", "1e999", "1e300TB"):
            with self.subTest(bad=bad):
                with self.assertRaises(argparse.ArgumentTypeError):
                    fd.parse_size(bad)

    def test_cli_inf_is_usage_error_not_traceback(self):
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), ".", "--min-size", "inf"],
            capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("invalid size", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)

    def test_large_finite_sizes_still_work(self):
        self.assertEqual(fd.parse_size("1e6"), 1_000_000)
        self.assertEqual(fd.parse_size("1e6KB"), 1_000_000 * 1024)


class HashAlgoTests(unittest.TestCase):
    """--hash-algo (v1.8.0): pick the content hash for comparison."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        build_fixture(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_hash_of_matches_hashlib(self):
        import hashlib
        path = self.root / "a1.txt"
        self.assertEqual(fd.hash_of(path, "sha256"),
                         hashlib.sha256(b"A" * 100).hexdigest())
        self.assertEqual(fd.hash_of(path, "md5"),
                         hashlib.md5(b"A" * 100).hexdigest())
        self.assertEqual(fd.hash_of(path, "sha1"),
                         hashlib.sha1(b"A" * 100).hexdigest())
        self.assertEqual(fd.hash_of(path, "blake2b"),
                         hashlib.blake2b(b"A" * 100).hexdigest())
        # Same file, different algorithms: different digests.
        digests = {fd.hash_of(path, algo) for algo in fd.HASH_ALGOS}
        self.assertEqual(len(digests), len(fd.HASH_ALGOS))

    def test_sha256_of_is_hash_of_sha256(self):
        path = self.root / "a1.txt"
        self.assertEqual(fd.sha256_of(path), fd.hash_of(path, "sha256"))

    def test_hash_of_unreadable_file_returns_none(self):
        missing = self.root / "nope.txt"
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertIsNone(fd.hash_of(missing, "md5"))

    def test_unknown_algo_is_clean_error(self):
        with self.assertRaisesRegex(ValueError, "unknown hash algorithm"):
            fd.hash_of(self.root / "a1.txt", "crc32")

    def test_find_duplicates_agrees_across_algos(self):
        # Every algorithm must find the same groups on the fixture:
        # group A (3 x 100 B), group B (2 x 1000 B), group E (2 empty).
        expected = sorted(
            (sorted(str(p) for p in g) for g in
             fd.find_duplicates(self.root)[0]))
        for algo in fd.HASH_ALGOS:
            groups, *_ = fd.find_duplicates(self.root, hash_algo=algo)
            found = sorted(sorted(str(p) for p in g) for g in groups)
            self.assertEqual(found, expected, msg=algo)

    def test_cli_hash_algo_md5(self):
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root),
             "--hash-algo", "md5", "--json"],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 1)  # duplicates found
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["hash_algo"], "md5")
        self.assertEqual(payload["total_wasted_bytes"], 1200)
        self.assertEqual(len(payload["groups"]), 3)

    def test_cli_hash_algo_default_is_sha256(self):
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root), "--json"],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(json.loads(proc.stdout)["hash_algo"], "sha256")

    def test_cli_hash_algo_bogus_is_usage_error(self):
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root),
             "--hash-algo", "crc32"],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("invalid choice", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)


class TrashInfoDateTests(unittest.TestCase):
    """freedesktop .trashinfo DeletionDate (v1.8.0 fix): it used to be
    written in UTC, which readers interpret as local time — on a WIB
    machine the recorded deletion showed 7 hours in the past."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        build_fixture(self.root)
        self._send2trash = fd.send2trash
        fd.send2trash = None
        self.home = tempfile.TemporaryDirectory()
        self._home = os.environ.get("HOME")
        os.environ["HOME"] = self.home.name

    def tearDown(self):
        fd.send2trash = self._send2trash
        if self._home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self._home
        self.home.cleanup()
        self.tmp.cleanup()

    def test_trashinfo_date_is_local_time(self):
        from datetime import datetime
        target = self.root / "a1.txt"
        self.assertTrue(fd.move_to_trash(target))
        info = (Path(self.home.name) / ".local" / "share" / "Trash"
                / "info" / "a1.txt.trashinfo")
        text = info.read_text(encoding="utf-8")
        self.assertIn("Path=" + str(target.resolve()), text)
        line = [ln for ln in text.splitlines()
                if ln.startswith("DeletionDate=")][0]
        written = datetime.strptime(line.split("=", 1)[1],
                                    "%Y-%m-%dT%H:%M:%S")
        # The written time must be local time, within a minute of now:
        # UTC would be hours off wherever the local zone is not UTC.
        local_now = datetime.now().astimezone().replace(tzinfo=None)
        self.assertLess(abs((local_now - written).total_seconds()), 60)


class KeeperFlagTests(unittest.TestCase):
    """--keep-oldest / --keep-newest (v1.9.0): keeper-policy flags that
    are shorthands for --keep oldest / --keep newest, plus the per-group
    "kept" field (which copy survives, and why) in the text and JSON
    reports.

    Fixture: two groups with distinct mtimes so the keeper is
    unambiguous under every policy — trio a/b/c (100 bytes, a oldest,
    c newest) and pair x/y (50 bytes, x oldest, y newest).
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._write("a.txt", b"D" * 100, 1_000_000_000)
        self._write("b.txt", b"D" * 100, 1_000_000_100)
        self._write("c.txt", b"D" * 100, 1_000_000_200)
        self._write("x.bin", b"E" * 50, 1_000_000_050)
        self._write("y.bin", b"E" * 50, 1_000_000_150)

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, name, content, mtime):
        path = self.root / name
        path.write_bytes(content)
        os.utime(path, (mtime, mtime))
        return path

    def run_cli(self, *args, env_extra=None):
        env = dict(os.environ)
        env.update(env_extra or {})
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root), *args],
            capture_output=True, text=True, env=env)

    def test_keep_oldest_deletes_newer_copies(self):
        proc = self.run_cli("--delete", "--keep-oldest")
        self.assertEqual(proc.returncode, 0)
        self.assertTrue((self.root / "a.txt").exists())   # oldest kept
        self.assertFalse((self.root / "b.txt").exists())
        self.assertFalse((self.root / "c.txt").exists())
        self.assertTrue((self.root / "x.bin").exists())   # oldest kept
        self.assertFalse((self.root / "y.bin").exists())

    def test_keep_newest_deletes_older_copies(self):
        proc = self.run_cli("--delete", "--keep-newest")
        self.assertEqual(proc.returncode, 0)
        self.assertFalse((self.root / "a.txt").exists())
        self.assertFalse((self.root / "b.txt").exists())
        self.assertTrue((self.root / "c.txt").exists())   # newest kept
        self.assertFalse((self.root / "x.bin").exists())
        self.assertTrue((self.root / "y.bin").exists())   # newest kept

    def test_keep_oldest_with_trash(self):
        # Trashed copies go to the trash; the oldest copy stays.
        home = tempfile.TemporaryDirectory()
        proc = self.run_cli("--delete", "--keep-oldest", "--trash",
                            env_extra={"HOME": home.name})
        self.assertEqual(proc.returncode, 0)
        self.assertTrue((self.root / "a.txt").exists())
        self.assertTrue((self.root / "x.bin").exists())
        self.assertFalse((self.root / "b.txt").exists())
        self.assertFalse((self.root / "c.txt").exists())
        self.assertFalse((self.root / "y.bin").exists())
        trash_files = list(
            (Path(home.name) / ".local" / "share" / "Trash"
             / "files").iterdir())
        self.assertEqual(len(trash_files), 3)  # b, c, y
        home.cleanup()

    def test_both_flags_is_usage_error(self):
        proc = self.run_cli("--delete", "--keep-oldest", "--keep-newest")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--keep-oldest and --keep-newest cannot be used "
                      "together", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)

    def test_flag_without_delete_is_usage_error(self):
        for flag in ("--keep-oldest", "--keep-newest"):
            with self.subTest(flag=flag):
                proc = self.run_cli(flag)
                self.assertEqual(proc.returncode, 2)
                self.assertIn(f"{flag} requires --delete", proc.stderr)
                self.assertNotIn("Traceback", proc.stderr)

    def test_flag_with_trash_but_no_delete_is_usage_error(self):
        proc = self.run_cli("--keep-oldest", "--trash")
        self.assertEqual(proc.returncode, 2)
        # --trash itself requires --delete, so either guard may fire;
        # what matters is exit 2, not a delete run.
        self.assertTrue((self.root / "a.txt").exists())
        self.assertTrue((self.root / "b.txt").exists())

    def test_flag_with_keep_is_usage_error(self):
        proc = self.run_cli("--delete", "--keep-oldest", "--keep", "newest")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("cannot be combined with --keep", proc.stderr)
        proc = self.run_cli("--delete", "--keep-newest", "--keep", "first")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("cannot be combined with --keep", proc.stderr)

    def test_json_report_kept_field(self):
        proc = self.run_cli("--json", "--keep", "oldest")
        self.assertEqual(proc.returncode, 1)  # report mode
        payload = json.loads(proc.stdout)
        by_count = {g["count"]: g for g in payload["groups"]}
        trio = by_count[3]
        self.assertEqual(trio["kept"], str(self.root / "a.txt"))
        self.assertEqual(trio["kept_policy"], "oldest")
        self.assertTrue(
            trio["kept_reason"].startswith(
                "oldest by modification time ("))
        pair = by_count[2]
        self.assertEqual(pair["kept"], str(self.root / "x.bin"))
        self.assertEqual(pair["kept_policy"], "oldest")
        # Default policy is 'first': alphabetically-first path wins.
        proc = self.run_cli("--json")
        payload = json.loads(proc.stdout)
        by_count = {g["count"]: g for g in payload["groups"]}
        self.assertEqual(by_count[3]["kept"], str(self.root / "a.txt"))
        self.assertEqual(by_count[3]["kept_policy"], "first")
        self.assertEqual(by_count[3]["kept_reason"],
                         "first path alphabetically")

    def test_text_report_kept_line(self):
        proc = self.run_cli("--keep", "newest")
        self.assertEqual(proc.returncode, 1)  # report mode
        self.assertIn(f"kept: {self.root / 'c.txt'} "
                      f"(newest by modification time (", proc.stdout)
        self.assertIn(f"kept: {self.root / 'y.bin'} "
                      f"(newest by modification time (", proc.stdout)
        proc = self.run_cli("--keep", "oldest")
        self.assertIn(f"kept: {self.root / 'a.txt'} "
                      f"(oldest by modification time (", proc.stdout)

    def test_delete_text_summary_names_keepers(self):
        proc = self.run_cli("--delete", "--keep-newest")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("Deleted 3 duplicate file(s)", proc.stdout)
        self.assertIn(f"kept: {self.root / 'c.txt'} "
                      f"(newest by modification time (", proc.stdout)
        self.assertIn(f"kept: {self.root / 'y.bin'} "
                      f"(newest by modification time (", proc.stdout)

    def test_delete_json_summary_lists_kept_files(self):
        proc = self.run_cli("--delete", "--keep-newest", "--json")
        self.assertEqual(proc.returncode, 0)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["removed"], 3)
        self.assertEqual(payload["freed_bytes"], 250)
        self.assertEqual(payload["kept_policy"], "newest")
        self.assertEqual(sorted(payload["kept_files"]),
                         sorted([str(self.root / "c.txt"),
                                 str(self.root / "y.bin")]))

    def test_dry_run_previews_keepers_without_deleting(self):
        proc = self.run_cli("--delete", "--keep-oldest", "--dry-run")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("DRY RUN", proc.stdout)
        self.assertIn("Would delete 3 duplicate file(s)", proc.stdout)
        self.assertIn("freeing 250 byte(s)", proc.stdout)
        self.assertIn(f"kept: {self.root / 'a.txt'} "
                      f"(oldest by modification time (", proc.stdout)
        self.assertIn(f"kept: {self.root / 'x.bin'} "
                      f"(oldest by modification time (", proc.stdout)
        for name in ("a.txt", "b.txt", "c.txt", "x.bin", "y.bin"):
            self.assertTrue((self.root / name).exists(), name)
        proc = self.run_cli("--delete", "--keep-oldest", "--dry-run",
                            "--json")
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["dry_run"])
        self.assertEqual(payload["would_remove"], 3)
        self.assertEqual(payload["freed_bytes"], 250)
        self.assertEqual(payload["kept_policy"], "oldest")
        self.assertEqual(sorted(payload["kept_files"]),
                         sorted([str(self.root / "a.txt"),
                                 str(self.root / "x.bin")]))

    def test_flag_composes_with_exclude(self):
        self._write("l1.log", b"L" * 100, 1_000_000_000)
        self._write("l2.log", b"L" * 100, 1_000_000_100)
        proc = self.run_cli("--delete", "--keep-oldest",
                            "--exclude", "*.log")
        self.assertEqual(proc.returncode, 0)
        # Excluded log pair survives whole; oldest of the rest kept.
        self.assertTrue((self.root / "l1.log").exists())
        self.assertTrue((self.root / "l2.log").exists())
        self.assertTrue((self.root / "a.txt").exists())
        self.assertFalse((self.root / "b.txt").exists())
        self.assertFalse((self.root / "c.txt").exists())

    def test_flag_composes_with_size_window_and_hash_algo(self):
        # --min-size 60 drops the 50-byte pair; md5 still groups the
        # 100-byte trio, whose oldest copy is kept.
        proc = self.run_cli("--delete", "--keep-oldest",
                            "--hash-algo", "md5", "--min-size", "60")
        self.assertEqual(proc.returncode, 0)
        self.assertTrue((self.root / "a.txt").exists())
        self.assertFalse((self.root / "b.txt").exists())
        self.assertFalse((self.root / "c.txt").exists())
        self.assertTrue((self.root / "x.bin").exists())
        self.assertTrue((self.root / "y.bin").exists())

    def test_flag_composes_with_max_size(self):
        self._write("big1.bin", b"G" * 1000, 1_000_000_000)
        self._write("big2.bin", b"G" * 1000, 1_000_000_100)
        proc = self.run_cli("--delete", "--keep-newest",
                            "--max-size", "500")
        self.assertEqual(proc.returncode, 0)
        # 1000-byte pair is above --max-size: untouched.
        self.assertTrue((self.root / "big1.bin").exists())
        self.assertTrue((self.root / "big2.bin").exists())
        # Trio processed: newest kept.
        self.assertTrue((self.root / "c.txt").exists())
        self.assertFalse((self.root / "a.txt").exists())
        self.assertFalse((self.root / "b.txt").exists())


class UnreadableRootTests(unittest.TestCase):
    """Regression (v1.9.0 fix): a scan root that cannot be listed used
    to report "No duplicate files found." with exit 0 — a clean bill
    of health for a tree the scan never looked at, because os.walk
    reports the listing failure through onerror and then yields
    nothing. find_duplicates now probes the root listing up front and
    raises, and main() turns that into a clean exit 2."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "a.txt").write_bytes(b"D" * 100)

    def tearDown(self):
        self.tmp.cleanup()

    def _flaky_scandir(self):
        real_scandir = os.scandir
        calls = {"n": 0}

        def flaky(path, *args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                # The first scandir call is find_duplicates' probe of
                # the root itself; fail it like an unreadable root.
                raise PermissionError(13, "Permission denied", str(path))
            return real_scandir(path, *args, **kwargs)

        return flaky

    def test_find_duplicates_raises_on_unreadable_root(self):
        with mock.patch.object(os, "scandir", self._flaky_scandir()):
            with self.assertRaises(PermissionError):
                fd.find_duplicates(self.root)

    def test_main_exits_2_not_empty_report(self):
        with mock.patch.object(os, "scandir", self._flaky_scandir()):
            out = io.StringIO()
            err = io.StringIO()
            with contextlib.redirect_stdout(out), \
                    contextlib.redirect_stderr(err):
                code = fd.main([str(self.root)])
        self.assertEqual(code, 2)
        self.assertIn("error:", err.getvalue())
        self.assertIn("Permission denied", err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())
        self.assertNotIn("No duplicate files found.", out.getvalue())

    def test_readable_root_still_scans(self):
        # The probe must not break a normal scan.
        groups, scanned, *_ = fd.find_duplicates(self.root)
        self.assertEqual(scanned, 1)
        self.assertEqual(groups, [])


class CsvReportTests(unittest.TestCase):
    """--csv (v1.10.0): one row per duplicate file with group id, path,
    size, content hash and kept/deleted status. Fixture groups order by
    wasted bytes, so group 1 is B (1000 wasted), group 2 is A (200),
    group 3 is E (0)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        build_fixture(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root), *args],
            capture_output=True, text=True)

    def read_csv(self, path):
        with open(path, newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))

    def test_report_mode_csv_rows(self):
        csv_path = self.root / "report.csv"
        proc = self.run_cli("--csv", str(csv_path))
        self.assertEqual(proc.returncode, 1)  # duplicates found
        rows = self.read_csv(csv_path)
        self.assertEqual(len(rows), 7)  # 2 from B, 3 from A, 2 from E
        self.assertEqual([r["group_id"] for r in rows],
                         ["1", "1", "2", "2", "2", "3", "3"])
        by_group = {}
        for row in rows:
            by_group.setdefault(row["group_id"], []).append(row)
        self.assertEqual(by_group["1"][0]["size_bytes"], "1000")
        self.assertEqual(by_group["2"][0]["size_bytes"], "100")
        self.assertEqual(by_group["3"][0]["size_bytes"], "0")
        # One kept copy per group, the rest duplicate.
        for gid, grows in by_group.items():
            self.assertEqual(
                [r["status"] for r in grows].count("kept"), 1, gid)
            self.assertTrue(all(r["status"] in ("kept", "duplicate")
                              for r in grows))
        # The kept copy is the alphabetically-first path (the default
        # 'first' policy) and the hash is the real content hash.
        b_rows = by_group["1"]
        kept = [r for r in b_rows if r["status"] == "kept"][0]
        self.assertEqual(kept["path"], str(self.root / "b1.bin"))
        self.assertEqual(kept["hash"],
                         hashlib.sha256(b"B" * 1000).hexdigest())
        self.assertEqual({r["hash"] for r in b_rows}, {kept["hash"]})
        self.assertEqual(
            {r["path"] for r in rows},
            {str(self.root / n) for n in
             ("a1.txt", "a2.txt", "a3.txt", "b1.bin", "b2.bin",
              "e1.txt", "e2.txt")})

    def test_csv_composes_with_json(self):
        csv_path = self.root / "report.csv"
        proc = self.run_cli("--json", "--csv", str(csv_path))
        self.assertEqual(proc.returncode, 1)
        payload = json.loads(proc.stdout)  # stdout stays pure JSON
        self.assertEqual(len(payload["groups"]), 3)
        self.assertEqual(len(self.read_csv(csv_path)), 7)

    def test_csv_hash_algo_md5(self):
        groups, *_ = fd.find_duplicates(self.root)
        rows = fd.build_csv_rows(groups, "first", "md5")
        # Group 1 is B; its hash must be the md5 of the file content.
        self.assertEqual(rows[0]["hash"],
                         hashlib.md5(b"B" * 1000).hexdigest())
        self.assertEqual(rows[0]["status"], "kept")
        self.assertEqual(rows[1]["status"], "duplicate")

    def test_csv_no_duplicates_is_header_only(self):
        for name in ("a2.txt", "a3.txt", "b2.bin", "e2.txt"):
            (self.root / name).unlink()
        csv_path = self.root / "report.csv"
        proc = self.run_cli("--csv", str(csv_path))
        self.assertEqual(proc.returncode, 0)
        self.assertIn("No duplicate files found.", proc.stdout)
        with open(csv_path, newline="", encoding="utf-8") as f:
            self.assertEqual(list(csv.reader(f)),
                             [["group_id", "path", "size_bytes", "hash",
                               "status"]])

    def test_csv_dry_run_statuses(self):
        csv_path = self.root / "report.csv"
        proc = self.run_cli("--delete", "--keep", "first", "--dry-run",
                            "--csv", str(csv_path))
        self.assertEqual(proc.returncode, 0)
        rows = self.read_csv(csv_path)
        statuses = sorted(r["status"] for r in rows)
        self.assertEqual(statuses.count("kept"), 3)
        self.assertEqual(statuses.count("would_delete"), 4)
        # A dry run deletes nothing.
        for name in ("a2.txt", "a3.txt", "b2.bin", "e2.txt"):
            self.assertTrue((self.root / name).exists(), name)

    def test_csv_dry_run_trash_statuses(self):
        csv_path = self.root / "report.csv"
        proc = self.run_cli("--delete", "--keep", "first", "--dry-run",
                            "--trash", "--csv", str(csv_path))
        self.assertEqual(proc.returncode, 0)
        rows = self.read_csv(csv_path)
        statuses = sorted(r["status"] for r in rows)
        self.assertEqual(statuses.count("kept"), 3)
        self.assertEqual(statuses.count("would_trash"), 4)

    def test_csv_delete_statuses(self):
        csv_path = self.root / "report.csv"
        proc = self.run_cli("--delete", "--keep", "first",
                            "--csv", str(csv_path))
        self.assertEqual(proc.returncode, 0)
        rows = self.read_csv(csv_path)
        statuses = sorted(r["status"] for r in rows)
        self.assertEqual(statuses.count("kept"), 3)
        self.assertEqual(statuses.count("deleted"), 4)
        # The deleted files are really gone, the keepers remain.
        for name in ("a2.txt", "a3.txt", "b2.bin", "e2.txt"):
            self.assertFalse((self.root / name).exists(), name)
        for name in ("a1.txt", "b1.bin", "e1.txt"):
            self.assertTrue((self.root / name).exists(), name)

    def test_csv_trash_statuses(self):
        home = Path(self.tmp.name) / "fakehome"
        home.mkdir()
        csv_path = self.root / "report.csv"
        env = dict(os.environ, HOME=str(home))
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root),
             "--delete", "--keep", "first", "--trash",
             "--csv", str(csv_path)],
            capture_output=True, text=True, env=env)
        self.assertEqual(proc.returncode, 0)
        rows = self.read_csv(csv_path)
        statuses = sorted(r["status"] for r in rows)
        self.assertEqual(statuses.count("kept"), 3)
        self.assertEqual(statuses.count("trashed"), 4)
        # The trashed files left the scanned tree.
        for name in ("a2.txt", "a3.txt", "b2.bin", "e2.txt"):
            self.assertFalse((self.root / name).exists(), name)

    def test_csv_unwritable_path_is_exit_2(self):
        proc = self.run_cli("--csv", str(self.root / "nope" / "r.csv"))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("cannot be written", proc.stderr)

    def test_version_is_1_17_0(self):
        self.assertEqual(fd.__version__, "1.17.0")
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--version"],
            capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("1.17.0", proc.stdout)


class DeleteRequiresKeepTests(unittest.TestCase):
    """Regression (v1.10.0 fix): --delete's help and the README both
    say it requires --keep, but the old code silently defaulted to
    'first' — so `--delete` with no keep policy at all permanently
    deleted files under a policy the user never chose."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        build_fixture(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root), *args],
            capture_output=True, text=True)

    def test_delete_without_keep_is_usage_error(self):
        proc = self.run_cli("--delete")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--delete requires --keep", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        # Nothing was deleted.
        for name in ("a1.txt", "a2.txt", "a3.txt", "b1.bin", "b2.bin",
                     "e1.txt", "e2.txt"):
            self.assertTrue((self.root / name).exists(), name)

    def test_dry_run_without_keep_is_usage_error(self):
        proc = self.run_cli("--delete", "--dry-run")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--delete requires --keep", proc.stderr)
        for name in ("a2.txt", "b2.bin", "e2.txt"):
            self.assertTrue((self.root / name).exists(), name)

    def test_delete_with_keep_still_works(self):
        proc = self.run_cli("--delete", "--keep", "first")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("Deleted 4 duplicate file(s)", proc.stdout)
        self.assertFalse((self.root / "a2.txt").exists())
        self.assertTrue((self.root / "a1.txt").exists())

    def test_delete_with_flag_shorthand_still_works(self):
        proc = self.run_cli("--delete", "--keep-oldest")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("Deleted 4 duplicate file(s)", proc.stdout)


class MinCountTests(unittest.TestCase):
    """--min-count N (v1.11.0): only groups with N+ copies are
    reported (text/--json/--csv) or touched by --delete. Fixture:
    A = 3 copies, B and E = 2 copies each."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        build_fixture(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root), *args],
            capture_output=True, text=True)

    def test_api_default_and_min_count_3(self):
        groups, *_ = fd.find_duplicates(self.root)
        self.assertEqual(len(groups), 3)
        groups, *_ = fd.find_duplicates(self.root, min_count=2)
        self.assertEqual(len(groups), 3)
        groups, *_ = fd.find_duplicates(self.root, min_count=3)
        self.assertEqual(len(groups), 1)
        self.assertEqual([p.name for p in groups[0]],
                         ["a1.txt", "a2.txt", "a3.txt"])
        groups, *_ = fd.find_duplicates(self.root, min_count=4)
        self.assertEqual(groups, [])

    def test_api_min_count_below_2_raises(self):
        for bad in (1, 0, -3):
            with self.assertRaises(ValueError):
                fd.find_duplicates(self.root, min_count=bad)

    def test_cli_text_min_count_3(self):
        proc = self.run_cli("--min-count", "3")
        self.assertEqual(proc.returncode, 1)  # duplicates found
        self.assertIn("Only groups with at least 3 copies", proc.stdout)
        self.assertIn("Found 1 duplicate group(s), 3 files", proc.stdout)
        self.assertIn("a1.txt", proc.stdout)
        self.assertNotIn("b1.bin", proc.stdout)
        self.assertNotIn("e1.txt", proc.stdout)
        self.assertIn("Total wasted: 200 byte(s)", proc.stdout)

    def test_cli_json_min_count_3(self):
        proc = self.run_cli("--min-count", "3", "--json")
        self.assertEqual(proc.returncode, 1)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["min_count"], 3)
        self.assertEqual(len(payload["groups"]), 1)
        self.assertEqual(payload["groups"][0]["count"], 3)
        self.assertEqual(payload["total_wasted_bytes"], 200)

    def test_cli_csv_min_count_3(self):
        csv_path = self.root / "report.csv"
        proc = self.run_cli("--min-count", "3", "--csv", str(csv_path))
        self.assertEqual(proc.returncode, 1)
        with open(csv_path, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 3)
        self.assertEqual({Path(r["path"]).name for r in rows},
                         {"a1.txt", "a2.txt", "a3.txt"})

    def test_cli_min_count_above_all_groups_exit_0(self):
        proc = self.run_cli("--min-count", "4")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("No duplicate files found.", proc.stdout)
        self.assertIn("Only groups with at least 4 copies", proc.stdout)
        proc = self.run_cli("--min-count", "4", "--json")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(json.loads(proc.stdout)["groups"], [])

    def test_cli_invalid_min_count_is_usage_error(self):
        for bad in ("1", "0", "-2", "abc", "2.5"):
            proc = self.run_cli("--min-count", bad)
            self.assertEqual(proc.returncode, 2, bad)
            self.assertNotIn("Traceback", proc.stderr)

    def test_cli_invalid_min_count_deletes_nothing(self):
        proc = self.run_cli("--min-count", "1", "--delete",
                            "--keep", "first")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--min-count must be >= 2", proc.stderr)
        for name in ("a2.txt", "a3.txt", "b2.bin", "e2.txt"):
            self.assertTrue((self.root / name).exists(), name)

    def test_delete_min_count_3_leaves_pairs_untouched(self):
        proc = self.run_cli("--min-count", "3", "--delete",
                            "--keep", "first")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("Deleted 2 duplicate file(s)", proc.stdout)
        self.assertTrue((self.root / "a1.txt").exists())
        self.assertFalse((self.root / "a2.txt").exists())
        self.assertFalse((self.root / "a3.txt").exists())
        # Groups below N are not touched at all.
        for name in ("b1.bin", "b2.bin", "e1.txt", "e2.txt"):
            self.assertTrue((self.root / name).exists(), name)

    def test_delete_json_min_count_field(self):
        proc = self.run_cli("--min-count", "3", "--delete",
                            "--keep", "first", "--json")
        self.assertEqual(proc.returncode, 0)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["min_count"], 3)
        self.assertEqual(payload["removed"], 2)

    def test_dry_run_min_count_3(self):
        proc = self.run_cli("--min-count", "3", "--delete",
                            "--keep", "first", "--dry-run", "--json")
        self.assertEqual(proc.returncode, 0)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["min_count"], 3)
        self.assertEqual(payload["would_remove"], 2)
        for name in ("a2.txt", "a3.txt", "b2.bin", "e2.txt"):
            self.assertTrue((self.root / name).exists(), name)


class CsvCollisionTests(unittest.TestCase):
    """Regression (v1.11.0 fix): --csv pointing at a duplicate file
    used to truncate it with the report. With --delete --keep first
    and --csv at the keeper, every other copy was deleted first and
    then the survivor was overwritten — the content was lost entirely
    while the summary claimed it was kept. Now it is a usage error
    (exit 2) before anything is deleted or written, including via a
    symlink or hard link alias of a group member."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        build_fixture(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root), *args],
            capture_output=True, text=True)

    def assert_all_intact(self):
        self.assertEqual((self.root / "a1.txt").read_bytes(), b"A" * 100)
        for name in ("a2.txt", "a3.txt", "b1.bin", "b2.bin",
                     "e1.txt", "e2.txt"):
            self.assertTrue((self.root / name).exists(), name)

    def test_csv_at_keeper_report_mode_refused(self):
        proc = self.run_cli("--csv", str(self.root / "a1.txt"))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("would overwrite it", proc.stderr)
        self.assert_all_intact()

    def test_csv_at_keeper_delete_refused_nothing_deleted(self):
        proc = self.run_cli("--delete", "--keep", "first",
                            "--csv", str(self.root / "a1.txt"))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("would overwrite it", proc.stderr)
        self.assert_all_intact()

    def test_csv_at_duplicate_delete_refused(self):
        proc = self.run_cli("--delete", "--keep", "first",
                            "--csv", str(self.root / "a2.txt"))
        self.assertEqual(proc.returncode, 2)
        self.assert_all_intact()

    def test_csv_symlink_to_keeper_refused(self):
        link = self.root / "report.csv"
        try:
            link.symlink_to(self.root / "a1.txt")
        except OSError:
            self.skipTest("symlinks not available")
        proc = self.run_cli("--delete", "--keep", "first",
                            "--csv", str(link))
        self.assertEqual(proc.returncode, 2)
        self.assert_all_intact()

    def test_csv_hardlink_to_keeper_refused(self):
        link = self.root / "report.csv"
        try:
            os.link(self.root / "a1.txt", link)
        except OSError:
            self.skipTest("hard links not available")
        proc = self.run_cli("--delete", "--keep", "first",
                            "--csv", str(link))
        self.assertEqual(proc.returncode, 2)
        self.assert_all_intact()

    def test_csv_path_collision_helper(self):
        groups, *_ = fd.find_duplicates(self.root)
        self.assertIsNone(
            fd.csv_path_collision(self.root / "report.csv", groups))
        hit = fd.csv_path_collision(self.root / "b2.bin", groups)
        self.assertEqual(hit, self.root / "b2.bin")



class TimeFilterTests(unittest.TestCase):
    """--newer-than / --older-than (v1.12.0): mtime window filter.

    Fixture: old pair (mtime 2020), mid pair (2023), new pair (now),
    all same content within each pair, distinct across pairs.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.now = time.time()
        for name, content, mtime in (
                ("old1.txt", b"O" * 10, self._ts(2020, 6, 15)),
                ("old2.txt", b"O" * 10, self._ts(2020, 6, 15)),
                ("mid1.txt", b"M" * 10, self._ts(2023, 6, 15)),
                ("mid2.txt", b"M" * 10, self._ts(2023, 6, 15)),
                ("new1.txt", b"N" * 10, self.now),
                ("new2.txt", b"N" * 10, self.now)):
            path = self.root / name
            path.write_bytes(content)
            os.utime(path, (mtime, mtime))

    @staticmethod
    def _ts(year, month, day):
        return datetime(year, month, day, 12, 0,
                        tzinfo=timezone.utc).timestamp()

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root), *args],
            capture_output=True, text=True)

    def group_names(self, groups):
        return sorted(sorted(p.name for p in g) for g in groups)

    def test_parse_duration_forms(self):
        now = datetime(2026, 1, 15, 12, 0, tzinfo=timezone.utc)
        for text, delta in (("30s", timedelta(seconds=30)),
                            ("15m", timedelta(minutes=15)),
                            ("24h", timedelta(hours=24)),
                            ("7d", timedelta(days=7)),
                            ("2w", timedelta(weeks=2)),
                            ("1.5d", timedelta(days=1.5)),
                            ("7D", timedelta(days=7))):
            self.assertEqual(fd.parse_time_filter(text, now=now),
                             (now - delta).timestamp(), text)

    def test_parse_date_and_datetime_forms(self):
        # Date = local midnight at the start of that day.
        expected = datetime(2024, 3, 1).astimezone().timestamp()
        self.assertEqual(fd.parse_time_filter("2024-03-01"), expected)
        expected = datetime(2024, 3, 1, 12, 30).astimezone().timestamp()
        self.assertEqual(fd.parse_time_filter("2024-03-01T12:30"), expected)
        self.assertEqual(fd.parse_time_filter("2024-03-01 12:30:00"),
                         expected)
        # Explicit offset / Z are honoured as written.
        expected = datetime(2024, 3, 1, 12, 30,
                            tzinfo=timezone(timedelta(hours=7))).timestamp()
        self.assertEqual(
            fd.parse_time_filter("2024-03-01T12:30+07:00"), expected)
        expected = datetime(2024, 3, 1, 12, 30,
                            tzinfo=timezone.utc).timestamp()
        self.assertEqual(fd.parse_time_filter("2024-03-01T12:30Z"), expected)

    def test_parse_invalid_forms_are_usage_errors(self):
        import argparse
        for bad in ("", "yesterday", "7", "7y", "1month", "-7d",
                    "2024-02-30", "2024-13-01", "2024/03/01",
                    "03-01-2024", "2024-03-01T25:00", "d7", "7 d ago"):
            with self.assertRaises(argparse.ArgumentTypeError, msg=bad):
                fd.parse_time_filter(bad)

    def test_api_newer_than_and_older_than(self):
        groups, *_, skipped_time = fd.find_duplicates(
            self.root, newer_than=self._ts(2022, 1, 1))
        self.assertEqual(self.group_names(groups),
                         [["mid1.txt", "mid2.txt"],
                          ["new1.txt", "new2.txt"]])
        self.assertEqual(skipped_time, 2)
        groups, *_, skipped_time = fd.find_duplicates(
            self.root, older_than=self._ts(2022, 1, 1))
        self.assertEqual(self.group_names(groups),
                         [["old1.txt", "old2.txt"]])
        self.assertEqual(skipped_time, 4)

    def test_api_window_and_boundary_is_outside(self):
        groups, *_, skipped_time = fd.find_duplicates(
            self.root, newer_than=self._ts(2022, 1, 1),
            older_than=self._ts(2024, 1, 1))
        self.assertEqual(self.group_names(groups),
                         [["mid1.txt", "mid2.txt"]])
        self.assertEqual(skipped_time, 4)
        # Exactly at the cutoff = outside, both directions.
        exact = self._ts(2023, 6, 15)
        groups, *_ = fd.find_duplicates(self.root, newer_than=exact)
        self.assertNotIn(["mid1.txt", "mid2.txt"],
                         self.group_names(groups))
        groups, *_ = fd.find_duplicates(self.root, older_than=exact)
        self.assertNotIn(["mid1.txt", "mid2.txt"],
                         self.group_names(groups))

    def test_api_empty_window_raises(self):
        with self.assertRaises(ValueError):
            fd.find_duplicates(self.root, newer_than=self._ts(2024, 1, 1),
                               older_than=self._ts(2022, 1, 1))
        with self.assertRaises(ValueError):
            fd.find_duplicates(self.root, newer_than=1000.0,
                               older_than=1000.0)

    def test_cli_newer_than_duration_and_older_than_date(self):
        proc = self.run_cli("--newer-than", "7d")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("new1.txt", proc.stdout)
        self.assertNotIn("old1.txt", proc.stdout)
        self.assertIn("Skipped 4 file(s) outside the "
                      "--newer-than/--older-than time window.",
                      proc.stdout)
        proc = self.run_cli("--older-than", "2022-01-01")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("old1.txt", proc.stdout)
        self.assertNotIn("new1.txt", proc.stdout)

    def test_cli_window_json_fields(self):
        proc = self.run_cli("--newer-than", "2022-01-01",
                            "--older-than", "2024-01-01", "--json")
        self.assertEqual(proc.returncode, 1)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["skipped_outside_time_window"], 4)
        self.assertTrue(payload["newer_than"].startswith("2022-01-01"))
        self.assertTrue(payload["older_than"].startswith("2024-01-01"))
        self.assertEqual(len(payload["groups"]), 1)

    def test_cli_invalid_and_empty_window_delete_nothing(self):
        for args in (("--newer-than", "banana"),
                     ("--older-than", "2024-02-30"),
                     ("--newer-than", "2025-01-01",
                      "--older-than", "2024-01-01"),
                     ("--newer-than", "7d", "--older-than", "30d")):
            proc = self.run_cli(*args, "--delete", "--keep", "first")
            self.assertEqual(proc.returncode, 2, args)
            self.assertNotIn("Traceback", proc.stderr)
            for name in ("old1.txt", "old2.txt", "mid1.txt", "mid2.txt",
                         "new1.txt", "new2.txt"):
                self.assertTrue((self.root / name).exists(), name)

    def test_delete_only_touches_window(self):
        proc = self.run_cli("--older-than", "2022-01-01",
                            "--delete", "--keep", "first")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("Deleted 1 duplicate file(s)", proc.stdout)
        self.assertTrue((self.root / "old1.txt").exists())
        self.assertFalse((self.root / "old2.txt").exists())
        for name in ("mid1.txt", "mid2.txt", "new1.txt", "new2.txt"):
            self.assertTrue((self.root / name).exists(), name)


class CsvPreflightTests(unittest.TestCase):
    """Regression (v1.12.0 fix): an unwritable --csv path (missing
    parent directory, directory as target) used to be discovered
    only after --delete had already removed the duplicates — exit 2
    with "cannot write CSV report" over a deletion already done.
    Now it is refused before anything is scanned or deleted."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        build_fixture(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root), *args],
            capture_output=True, text=True)

    def assert_all_intact(self):
        for name in ("a1.txt", "a2.txt", "a3.txt", "b1.bin", "b2.bin",
                     "e1.txt", "e2.txt"):
            self.assertTrue((self.root / name).exists(), name)

    def test_csv_missing_parent_delete_refused_nothing_deleted(self):
        proc = self.run_cli("--delete", "--keep", "first", "--csv",
                            str(self.root / "nope" / "report.csv"))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("does not exist", proc.stderr)
        self.assert_all_intact()

    def test_csv_directory_target_delete_refused(self):
        proc = self.run_cli("--delete", "--keep", "first", "--csv",
                            str(self.root))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("is a directory", proc.stderr)
        self.assert_all_intact()

    def test_csv_missing_parent_report_mode_refused(self):
        proc = self.run_cli("--csv", str(self.root / "nope" / "r.csv"))
        self.assertEqual(proc.returncode, 2)
        self.assert_all_intact()

    def test_csv_path_problem_helper(self):
        self.assertIsNone(fd.csv_path_problem(self.root / "report.csv"))
        self.assertIsNotNone(
            fd.csv_path_problem(self.root / "nope" / "report.csv"))
        self.assertIsNotNone(fd.csv_path_problem(self.root))


class SameNameTests(unittest.TestCase):
    """--same-name (v1.13.0): group only files with the exact same
    basename (case-sensitive) AND same size/hash. Identical content
    under a different name is never grouped, reported, or deleted."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        # Same name + same content in two folders: a group.
        (self.root / "a").mkdir()
        (self.root / "b").mkdir()
        (self.root / "a" / "photo.jpg").write_bytes(b"P" * 100)
        (self.root / "b" / "photo.jpg").write_bytes(b"P" * 100)
        # Same content, different name: not a group under --same-name.
        (self.root / "photo (1).jpg").write_bytes(b"P" * 100)
        # Same name, different content (same size): not a group.
        (self.root / "c").mkdir()
        (self.root / "c" / "photo.jpg").write_bytes(b"Q" * 100)
        # Case differs: different name, never grouped with photo.jpg.
        (self.root / "d").mkdir()
        (self.root / "d" / "Photo.jpg").write_bytes(b"P" * 100)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root), *args],
            capture_output=True, text=True)

    def test_api_same_name_groups_only_exact_basename(self):
        groups, *_ = fd.find_duplicates(self.root, same_name=True)
        self.assertEqual(len(groups), 1)
        self.assertEqual(
            {str(p.relative_to(self.root)) for p in groups[0]},
            {"a/photo.jpg", "b/photo.jpg"})
        # Without the flag all five P-content files group together
        # (a/, b/, photo (1).jpg, d/Photo.jpg = 4) — sanity check.
        groups, *_ = fd.find_duplicates(self.root)
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0]), 4)

    def test_cli_text_and_json_same_name(self):
        proc = self.run_cli("--same-name")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("Only same-name duplicates are shown", proc.stdout)
        self.assertIn("a/photo.jpg", proc.stdout)
        self.assertNotIn("photo (1).jpg", proc.stdout)
        self.assertNotIn("Photo.jpg", proc.stdout)
        proc = self.run_cli("--same-name", "--json")
        self.assertEqual(proc.returncode, 1)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["same_name"])
        self.assertEqual(len(payload["groups"]), 1)
        self.assertEqual(payload["groups"][0]["count"], 2)

    def test_same_name_composes_with_filters_and_csv(self):
        csv_path = self.root / "report.csv"
        proc = self.run_cli(
            "--same-name", "--min-size", "50", "--max-size", "200",
            "--hash-algo", "md5", "--min-count", "2",
            "--exclude", "c/*", "--newer-than", "1d",
            "--csv", str(csv_path))
        self.assertEqual(proc.returncode, 1, proc.stderr)
        with csv_path.open(newline="") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(r["path"].endswith("photo.jpg") for r in rows))
        self.assertEqual({r["status"] for r in rows},
                         {"kept", "duplicate"})
        # min-count 3: the pair no longer qualifies.
        proc = self.run_cli("--same-name", "--min-count", "3")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("No duplicate files found.", proc.stdout)
        # Excluding one member dissolves the group.
        proc = self.run_cli("--same-name", "--exclude", "b/*")
        self.assertEqual(proc.returncode, 0)

    def test_same_name_delete_keeps_one_per_group(self):
        proc = self.run_cli("--same-name", "--delete", "--keep", "first")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Deleted 1 duplicate file(s)", proc.stdout)
        # Keeper survives; differently-named identical files untouched.
        self.assertTrue((self.root / "a" / "photo.jpg").exists())
        self.assertFalse((self.root / "b" / "photo.jpg").exists())
        self.assertTrue((self.root / "photo (1).jpg").exists())
        self.assertTrue((self.root / "c" / "photo.jpg").exists())
        self.assertTrue((self.root / "d" / "Photo.jpg").exists())

    def test_same_name_delete_keep_newest_keeps_newest(self):
        older = self.root / "a" / "photo.jpg"
        newer = self.root / "b" / "photo.jpg"
        now = time.time()
        os.utime(older, (now - 1000, now - 1000))
        os.utime(newer, (now, now))
        proc = self.run_cli(
            "--same-name", "--delete", "--keep", "newest", "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["same_name"])
        self.assertEqual(payload["kept_files"], [str(newer)])
        self.assertTrue(newer.exists())
        self.assertFalse(older.exists())
        # No group lost every copy.
        self.assertTrue((self.root / "photo (1).jpg").exists())


class KeeperReplacedTests(unittest.TestCase):
    """Regression (v1.13.0 fix): a group member replaced by a
    directory (or symlink) between scan and delete used to be
    chosen as keeper — it exists, so the exists() check passed —
    and remove_extras then deleted every real remaining copy,
    leaving no surviving file. Only a regular non-symlink file can
    be the keeper now."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "a.txt").write_bytes(b"same-content")
        (self.root / "b.txt").write_bytes(b"same-content")
        self.groups, *_ = fd.find_duplicates(self.root)
        self.assertEqual(len(self.groups), 1)

    def tearDown(self):
        self.tmp.cleanup()

    def test_keeper_replaced_by_directory(self):
        a = self.root / "a.txt"
        a.unlink()
        a.mkdir()
        self.assertEqual(
            fd.choose_keeper(self.groups[0], "first"),
            self.root / "b.txt")
        with contextlib.redirect_stderr(io.StringIO()):
            removed, _freed, _trashed = fd.remove_extras(
                self.groups, "first")
        self.assertEqual(removed, 0)
        self.assertTrue((self.root / "b.txt").exists())
        self.assertTrue(a.is_dir())

    def test_keeper_replaced_by_symlink_newest(self):
        a = self.root / "a.txt"
        a.unlink()
        os.symlink(self.root / "b.txt", a)
        # Even with the newest mtime, the symlink is not a keeper.
        now = time.time() + 1000
        os.utime(a, (now, now), follow_symlinks=False)
        self.assertEqual(
            fd.choose_keeper(self.groups[0], "newest"),
            self.root / "b.txt")
        with contextlib.redirect_stderr(io.StringIO()):
            removed, freed, _trashed = fd.remove_extras(
                self.groups, "newest")
        # Since v1.15.0 the symlink extra is left in place too (it
        # is not a duplicate copy; unlinking it used to count the
        # target's size as freed). The real copy survives.
        self.assertEqual((removed, freed), (0, 0))
        self.assertTrue((self.root / "b.txt").exists())
        self.assertTrue(a.is_symlink())


class SimilarNameTests(unittest.TestCase):
    """--similar-name (v1.14.0): report-only groups of same-size
    files whose names normalize alike (case, separators, copy
    markers). Name similarity NEVER makes a file deletable:
    --delete acts only on exact content-duplicate groups."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        # Exact duplicates under copy-like names.
        (self.root / "photo.jpg").write_bytes(b"P" * 100)
        (self.root / "Photo (1).jpg").write_bytes(b"P" * 100)
        # Similar name + same size, DIFFERENT content: report only.
        (self.root / "photo-copy.jpg").write_bytes(b"Q" * 100)
        # Similar name, different size: not grouped.
        (self.root / "photo copy.jpg").write_bytes(b"P" * 50)
        # Different extension: never grouped with .jpg (and
        # different content, so it is no exact duplicate either).
        (self.root / "photo.png").write_bytes(b"R" * 100)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root), *args],
            capture_output=True, text=True)

    def test_normalize_similar_name(self):
        n = fd.normalize_similar_name
        self.assertEqual(n("photo.jpg"), "photo.jpg")
        self.assertEqual(n("Photo (1).JPG"), "photo.jpg")
        self.assertEqual(n("photo copy.jpg"), "photo.jpg")
        self.assertEqual(n("photo-copy.jpg"), "photo.jpg")
        self.assertEqual(n("photo_copy 2.jpg"), "photo.jpg")
        self.assertEqual(n("Copy of photo.jpg"), "photo.jpg")
        self.assertEqual(n("photo copy (1).jpg"), "photo.jpg")
        self.assertEqual(n("my-photo_final.jpg"), "my photo final.jpg")
        self.assertEqual(n("my_photo-final.jpg"), "my photo final.jpg")
        # Not copy markers: bare numbers / real words stay.
        self.assertEqual(n("photo2.jpg"), "photo2.jpg")
        self.assertEqual(n("photocopy.jpg"), "photocopy.jpg")
        self.assertEqual(n("copy.jpg"), "copy.jpg")
        self.assertNotEqual(n("photo.png"), n("photo.jpg"))

    def test_api_similar_group_labels_different_content(self):
        groups = fd.find_similar_name_groups(self.root)
        self.assertEqual(len(groups), 1)
        group = groups[0]
        self.assertEqual(group["normalized_name"], "photo.jpg")
        self.assertEqual(
            {p.name for p in group["files"]},
            {"photo.jpg", "Photo (1).jpg", "photo-copy.jpg"})
        self.assertEqual(group["content_status"], "different")
        self.assertFalse(group["content_identical"])
        self.assertEqual(group["exact_duplicate_subgroups"], 1)

    def test_cli_text_and_json_similar_name(self):
        proc = self.run_cli("--similar-name")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("Similar-name groups (report only", proc.stdout)
        self.assertIn("content: different", proc.stdout)
        self.assertIn("photo-copy.jpg", proc.stdout)
        proc = self.run_cli("--similar-name", "--json")
        self.assertEqual(proc.returncode, 1)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["similar_name"])
        self.assertEqual(len(payload["similar_name_groups"]), 1)
        sg = payload["similar_name_groups"][0]
        self.assertTrue(sg["report_only"])
        self.assertEqual(sg["content_status"], "different")
        self.assertEqual(sg["count"], 3)

    def test_delete_never_removes_different_content_namesake(self):
        proc = self.run_cli(
            "--similar-name", "--delete", "--keep", "first")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Deleted 1 duplicate file(s)", proc.stdout)
        # The different-content namesake always survives; exactly
        # one of the exact pair survives too.
        self.assertTrue((self.root / "photo-copy.jpg").exists())
        survivors = [name for name in ("photo.jpg", "Photo (1).jpg")
                     if (self.root / name).exists()]
        self.assertEqual(len(survivors), 1)

    def test_similar_only_delete_removes_nothing(self):
        root = self.root / "only"
        root.mkdir()
        (root / "doc.txt").write_bytes(b"A" * 10)
        (root / "doc (1).txt").write_bytes(b"B" * 10)
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), str(root),
             "--similar-name", "--delete", "--keep", "first"],
            capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("No exact duplicate files found.", proc.stdout)
        self.assertTrue((root / "doc.txt").exists())
        self.assertTrue((root / "doc (1).txt").exists())
        # Report mode: candidates found -> exit 1.
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), str(root), "--similar-name"],
            capture_output=True, text=True)
        self.assertEqual(proc.returncode, 1)

    def test_similar_name_with_same_name_is_usage_error(self):
        proc = self.run_cli(
            "--similar-name", "--same-name",
            "--delete", "--keep", "first")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("cannot be used together", proc.stderr)
        self.assertTrue((self.root / "photo.jpg").exists())
        self.assertTrue((self.root / "Photo (1).jpg").exists())

    def test_similar_name_composes_with_filters(self):
        # Excluding the different-content file leaves an identical
        # pair; min-count 3 still sees the triple, 4 sees nothing.
        groups = fd.find_similar_name_groups(
            self.root, exclude=["photo-copy.jpg"])
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["content_status"], "identical")
        self.assertTrue(groups[0]["content_identical"])
        proc = self.run_cli("--similar-name", "--min-count", "4",
                            "--json")
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["similar_name_groups"], [])
        proc = self.run_cli("--similar-name", "--min-size", "101")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("No duplicate files found.", proc.stdout)


class HtmlReportTests(unittest.TestCase):
    """--report-html (v1.14.0): standalone HTML report (inline
    CSS, no external assets/JS, paths escaped), with the same
    preflight + collision guards as --csv."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "a.txt").write_bytes(b"A" * 100)
        (self.root / "b.txt").write_bytes(b"A" * 100)
        (self.root / "unique.txt").write_bytes(b"U" * 10)
        self.html_path = self.root / "report.html"

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root), *args],
            capture_output=True, text=True)

    def test_html_report_mode(self):
        proc = self.run_cli("--report-html", str(self.html_path))
        self.assertEqual(proc.returncode, 1, proc.stderr)
        text = self.html_path.read_text(encoding="utf-8")
        self.assertIn("<!DOCTYPE html>", text)
        self.assertIn("Group 1: 2 files", text)
        self.assertIn("a.txt", text)
        self.assertIn("<td>kept</td>", text)
        self.assertIn("<td>duplicate</td>", text)
        # Standalone: no external assets, no scripts.
        self.assertNotIn("http://", text)
        self.assertNotIn("https://", text)
        self.assertNotIn("<script", text.lower())
        self.assertNotIn("<link", text.lower())

    def test_html_escapes_crafted_filenames(self):
        (self.root / "x").mkdir()
        (self.root / "y").mkdir()
        name = "<script>alert(1)&.txt"
        (self.root / "x" / name).write_bytes(b"S" * 10)
        (self.root / "y" / name).write_bytes(b"S" * 10)
        proc = self.run_cli("--report-html", str(self.html_path))
        self.assertEqual(proc.returncode, 1, proc.stderr)
        text = self.html_path.read_text(encoding="utf-8")
        self.assertIn("&lt;script&gt;alert(1)&amp;.txt", text)
        self.assertNotIn("<script>alert", text)

    def test_html_no_duplicates_still_written(self):
        root = self.root / "clean"
        root.mkdir()
        (root / "one.txt").write_bytes(b"1")
        html_path = root / "report.html"
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), str(root),
             "--report-html", str(html_path)],
            capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("No exact duplicate files found.",
                      html_path.read_text(encoding="utf-8"))

    def test_html_delete_and_dry_run_statuses(self):
        proc = self.run_cli("--report-html", str(self.html_path),
                            "--delete", "--keep", "first",
                            "--dry-run")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("<td>would delete</td>",
                      self.html_path.read_text(encoding="utf-8"))
        self.assertTrue((self.root / "b.txt").exists())
        proc = self.run_cli("--report-html", str(self.html_path),
                            "--delete", "--keep", "first")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        text = self.html_path.read_text(encoding="utf-8")
        self.assertIn("<td>deleted</td>", text)
        self.assertIn("<td>kept</td>", text)
        self.assertFalse((self.root / "b.txt").exists())
        self.assertTrue((self.root / "a.txt").exists())

    def test_html_at_keeper_delete_refused_nothing_deleted(self):
        proc = self.run_cli("--report-html",
                            str(self.root / "a.txt"),
                            "--delete", "--keep", "first")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--report-html path", proc.stderr)
        self.assertEqual((self.root / "a.txt").read_bytes(),
                         b"A" * 100)
        self.assertTrue((self.root / "b.txt").exists())

    def test_html_symlink_to_keeper_and_bad_paths_refused(self):
        link = self.root / "link.html"
        link.symlink_to(self.root / "a.txt")
        proc = self.run_cli("--report-html", str(link),
                            "--delete", "--keep", "first")
        self.assertEqual(proc.returncode, 2)
        self.assertTrue((self.root / "b.txt").exists())
        # Missing parent: refused before any deletion.
        proc = self.run_cli(
            "--report-html", str(self.root / "nope" / "r.html"),
            "--delete", "--keep", "first")
        self.assertEqual(proc.returncode, 2)
        self.assertTrue((self.root / "b.txt").exists())
        # Directory target and same file as --csv: usage errors.
        proc = self.run_cli("--report-html", str(self.root))
        self.assertEqual(proc.returncode, 2)
        proc = self.run_cli("--report-html", str(self.html_path),
                            "--csv", str(self.html_path))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("must be different files", proc.stderr)

    def test_html_with_similar_name_section(self):
        (self.root / "photo.jpg").write_bytes(b"P" * 100)
        (self.root / "photo-copy.jpg").write_bytes(b"Q" * 100)
        # The report may not overwrite a similar-name member either.
        proc = self.run_cli(
            "--similar-name", "--report-html",
            str(self.root / "photo-copy.jpg"),
            "--delete", "--keep", "first")
        self.assertEqual(proc.returncode, 2)
        self.assertEqual((self.root / "photo-copy.jpg").read_bytes(),
                         b"Q" * 100)
        proc = self.run_cli("--similar-name",
                            "--report-html", str(self.html_path),
                            "--delete", "--keep", "first")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        text = self.html_path.read_text(encoding="utf-8")
        self.assertIn("Similar-name groups (report only", text)
        self.assertIn("never auto-deleted", text)
        self.assertIn("photo-copy.jpg", text)
        self.assertTrue((self.root / "photo-copy.jpg").exists())


class ReportPathSymlinkTests(unittest.TestCase):
    """Regression (v1.14.0 fix): a --csv path that is a broken
    symlink into a missing directory passed the preflight (the
    link's own parent exists; exists() is False for the link), so
    --delete removed the duplicates and only then did writing
    the CSV fail with exit 2. A symlink loop crashed the
    collision check with a RuntimeError traceback. The symlink
    destination is now what the preflight checks."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "a.txt").write_bytes(b"A" * 100)
        (self.root / "b.txt").write_bytes(b"A" * 100)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root), *args],
            capture_output=True, text=True)

    def test_csv_broken_symlink_delete_refused_nothing_deleted(self):
        link = self.root / "report.csv"
        link.symlink_to(self.root / "missing" / "report.csv")
        self.assertIsNotNone(fd.csv_path_problem(link))
        proc = self.run_cli("--csv", str(link),
                            "--delete", "--keep", "first")
        self.assertEqual(proc.returncode, 2)
        self.assertTrue((self.root / "a.txt").exists())
        self.assertTrue((self.root / "b.txt").exists())

    def test_csv_symlink_loop_is_clean_usage_error(self):
        link = self.root / "loop.csv"
        link.symlink_to(link)
        self.assertIsNotNone(fd.csv_path_problem(link))
        proc = self.run_cli("--csv", str(link),
                            "--delete", "--keep", "first")
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertTrue((self.root / "b.txt").exists())

    def test_report_symlink_to_writable_target_still_works(self):
        target = self.root / "real-report.csv"
        link = self.root / "link.csv"
        link.symlink_to(target)
        self.assertIsNone(fd.csv_path_problem(link))
        proc = self.run_cli("--csv", str(link))
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("group_id", target.read_text(encoding="utf-8"))



class KeepShortestPathTests(unittest.TestCase):
    """--keep-shortest-path (v1.15.0): the keeper is the surviving
    copy with the shortest path string (ties lexicographic), via
    the flag (requires --delete) or --keep shortest-path (report
    mode previews it).

    Fixture groups:
      D (100 B): aaaaaaaaaaaaaaaaaaaa/long.txt (alphabetically
        first, longest), mid/b.txt, z.txt (shortest)
      E (50 B, tie): ab/f.bin and ac/f.bin — equal path lengths,
        lexicographic tie-break keeps ab/f.bin
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        long_dir = self.root / "aaaaaaaaaaaaaaaaaaaa"
        long_dir.mkdir()
        (long_dir / "long.txt").write_bytes(b"D" * 100)
        (self.root / "mid").mkdir()
        (self.root / "mid" / "b.txt").write_bytes(b"D" * 100)
        (self.root / "z.txt").write_bytes(b"D" * 100)
        (self.root / "ab").mkdir()
        (self.root / "ab" / "f.bin").write_bytes(b"E" * 50)
        (self.root / "ac").mkdir()
        (self.root / "ac" / "f.bin").write_bytes(b"E" * 50)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args, env_extra=None):
        env = dict(os.environ)
        env.update(env_extra or {})
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root), *args],
            capture_output=True, text=True, env=env)

    def _group_d(self):
        groups, *_ = fd.find_duplicates(self.root)
        for group in groups:
            if any(p.name == "z.txt" for p in group):
                return group
        raise AssertionError("group D not found")

    def test_choose_keeper_shortest_not_first(self):
        group = self._group_d()
        self.assertEqual(fd.choose_keeper(group, "first"),
                         self.root / "aaaaaaaaaaaaaaaaaaaa" / "long.txt")
        self.assertEqual(fd.choose_keeper(group, "shortest-path"),
                         self.root / "z.txt")
        keeper, reason = fd.keeper_info(group, "shortest-path")
        self.assertEqual(keeper, self.root / "z.txt")
        self.assertIn("shortest path", reason)
        self.assertIn(f"{len(str(keeper))} characters", reason)

    def test_tie_break_is_lexicographic_regardless_of_order(self):
        ab = self.root / "ab" / "f.bin"
        ac = self.root / "ac" / "f.bin"
        self.assertEqual(len(str(ab)), len(str(ac)))
        self.assertEqual(fd.choose_keeper([ab, ac], "shortest-path"), ab)
        self.assertEqual(fd.choose_keeper([ac, ab], "shortest-path"), ab)

    def test_unknown_policy_raises(self):
        with self.assertRaisesRegex(ValueError, "unknown --keep policy"):
            fd.choose_keeper(self._group_d(), "bogus")

    def test_report_mode_previews_keepers_and_deletes_nothing(self):
        proc = self.run_cli("--keep", "shortest-path")
        self.assertEqual(proc.returncode, 1)
        self.assertIn(f"kept: {self.root / 'z.txt'} (shortest path",
                      proc.stdout)
        proc = self.run_cli("--keep", "shortest-path", "--json")
        self.assertEqual(proc.returncode, 1)
        payload = json.loads(proc.stdout)
        by_kept = {g["kept"]: g for g in payload["groups"]}
        self.assertIn(str(self.root / "z.txt"), by_kept)
        self.assertEqual(
            by_kept[str(self.root / "z.txt")]["kept_policy"],
            "shortest-path")
        self.assertIn(str(self.root / "ab" / "f.bin"), by_kept)
        for path in (self.root / "z.txt", self.root / "mid" / "b.txt",
                     self.root / "ac" / "f.bin"):
            self.assertTrue(path.exists())

    def test_delete_flag_keeps_shortest(self):
        proc = self.run_cli("--delete", "--keep-shortest-path")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("(kept: shortest-path)", proc.stdout)
        self.assertTrue((self.root / "z.txt").exists())
        self.assertTrue((self.root / "ab" / "f.bin").exists())
        self.assertFalse((self.root / "mid" / "b.txt").exists())
        self.assertFalse(
            (self.root / "aaaaaaaaaaaaaaaaaaaa" / "long.txt").exists())
        self.assertFalse((self.root / "ac" / "f.bin").exists())

    def test_delete_via_keep_policy_and_trash(self):
        home = tempfile.TemporaryDirectory()
        proc = self.run_cli("--delete", "--keep", "shortest-path",
                            "--trash", env_extra={"HOME": home.name})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue((self.root / "z.txt").exists())
        self.assertTrue((self.root / "ab" / "f.bin").exists())
        self.assertFalse((self.root / "mid" / "b.txt").exists())
        trash_files = list(
            (Path(home.name) / ".local" / "share" / "Trash"
             / "files").iterdir())
        self.assertEqual(len(trash_files), 3)  # long.txt, b.txt, ac/f.bin
        home.cleanup()

    def test_dry_run_pretty_json_preview(self):
        proc = self.run_cli("--delete", "--keep-shortest-path",
                            "--dry-run", "--report-json-pretty")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["dry_run"])
        self.assertEqual(payload["kept_policy"], "shortest-path")
        self.assertEqual(payload["would_remove"], 3)
        self.assertIn(str(self.root / "z.txt"), payload["kept_files"])
        self.assertNotIn(str(self.root / "z.txt"), payload["files"])
        for path in (self.root / "z.txt", self.root / "mid" / "b.txt",
                     self.root / "ac" / "f.bin"):
            self.assertTrue(path.exists())

    def test_flag_conflicts_are_usage_errors(self):
        cases = [
            (("--keep-shortest-path",), "requires --delete"),
            (("--delete", "--keep-shortest-path", "--keep", "first"),
             "cannot be combined with --keep"),
            (("--delete", "--keep-shortest-path", "--keep-oldest"),
             "cannot be used together"),
            (("--delete", "--keep-shortest-path", "--keep-newest"),
             "cannot be used together"),
        ]
        for args, message in cases:
            with self.subTest(args=args):
                proc = self.run_cli(*args)
                self.assertEqual(proc.returncode, 2)
                self.assertIn(message, proc.stderr)
                self.assertNotIn("Traceback", proc.stderr)
        # Nothing was deleted by any refused run.
        self.assertTrue((self.root / "mid" / "b.txt").exists())
        self.assertTrue((self.root / "ac" / "f.bin").exists())

    def test_shortest_gone_or_replaced_next_shortest_survives(self):
        # Deleted shortest: mid/b.txt is next shortest and must
        # survive; only the long copy is removed.
        group = self._group_d()
        (self.root / "z.txt").unlink()
        self.assertEqual(fd.choose_keeper(group, "shortest-path"),
                         self.root / "mid" / "b.txt")
        removed, freed, _ = fd.remove_extras([group], "shortest-path")
        self.assertEqual((removed, freed), (1, 100))
        self.assertTrue((self.root / "mid" / "b.txt").exists())

    def test_shortest_replaced_by_dir_or_symlink_never_keeper(self):
        for kind in ("dir", "symlink"):
            with self.subTest(kind=kind):
                group = self._group_d()
                (self.root / "z.txt").unlink()
                if kind == "dir":
                    (self.root / "z.txt").mkdir()
                else:
                    (self.root / "z.txt").symlink_to(
                        self.root / "mid" / "b.txt")
                self.assertEqual(
                    fd.choose_keeper(group, "shortest-path"),
                    self.root / "mid" / "b.txt")
                removed, freed, _ = fd.remove_extras(
                    [group], "shortest-path")
                # Only the long copy goes; the last real copy and
                # the replacement itself stay.
                self.assertEqual((removed, freed), (1, 100))
                self.assertTrue((self.root / "mid" / "b.txt").exists())
                self.assertTrue(os.path.lexists(self.root / "z.txt"))
                # Restore the fixture for the next subTest.
                if kind == "dir":
                    (self.root / "z.txt").rmdir()
                else:
                    (self.root / "z.txt").unlink()
                (self.root / "z.txt").write_bytes(b"D" * 100)
                long_path = (self.root / "aaaaaaaaaaaaaaaaaaaa"
                             / "long.txt")
                if not long_path.exists():
                    long_path.write_bytes(b"D" * 100)

    def test_all_members_gone_is_noop(self):
        group = self._group_d()
        for path in group:
            path.unlink()
        self.assertEqual(fd.remove_extras([group], "shortest-path"),
                         (0, 0, 0))


class ReportJsonPrettyTests(unittest.TestCase):
    """--report-json-pretty (v1.15.0): pretty-printed JSON with
    2-space indent and sorted keys; implies --json, composes with
    it, and formats --delete/--dry-run summaries too. The payload
    is identical to --json; plain --json is unchanged."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        build_fixture(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root), *args],
            capture_output=True, text=True)

    @staticmethod
    def _top_keys(text):
        pairs = json.loads(text, object_pairs_hook=lambda p: p)
        return [key for key, _value in pairs]

    def test_pretty_alone_implies_json_sorted_indent2(self):
        proc = self.run_cli("--report-json-pretty")
        self.assertEqual(proc.returncode, 1)  # duplicates, report mode
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["total_wasted_bytes"], 1200)
        keys = self._top_keys(proc.stdout)
        self.assertEqual(keys, sorted(keys))
        self.assertTrue(proc.stdout.startswith('{\n  "groups"'))
        # Nested group keys are sorted too.
        group_pairs = json.loads(
            proc.stdout, object_pairs_hook=lambda p: p)
        groups = dict(group_pairs)["groups"]
        group_keys = [key for key, _ in groups[0]]
        self.assertEqual(group_keys, sorted(group_keys))

    def test_same_payload_as_json_and_composes_with_json(self):
        pretty = self.run_cli("--report-json-pretty")
        plain = self.run_cli("--json")
        both = self.run_cli("--json", "--report-json-pretty")
        self.assertEqual(json.loads(pretty.stdout),
                         json.loads(plain.stdout))
        self.assertEqual(both.stdout, pretty.stdout)
        # Plain --json keeps its documented key order (root first),
        # so the two text forms really do differ.
        self.assertEqual(self._top_keys(plain.stdout)[0], "root")
        self.assertNotEqual(pretty.stdout, plain.stdout)

    def test_report_json_pretty_parameter(self):
        groups, scanned, *_ = fd.find_duplicates(self.root)
        pretty = fd.report_json(groups, scanned, self.root, pretty=True)
        self.assertEqual(self._top_keys(pretty),
                         sorted(self._top_keys(pretty)))
        default = fd.report_json(groups, scanned, self.root)
        self.assertEqual(self._top_keys(default)[0], "root")
        self.assertEqual(json.loads(pretty), json.loads(default))

    def test_delete_and_dry_run_summaries_are_pretty(self):
        proc = self.run_cli("--delete", "--keep", "first",
                            "--dry-run", "--report-json-pretty")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["dry_run"])
        self.assertEqual(payload["would_remove"], 4)
        self.assertEqual(self._top_keys(proc.stdout),
                         sorted(self._top_keys(proc.stdout)))
        self.assertTrue((self.root / "a2.txt").exists())
        proc = self.run_cli("--delete", "--keep", "first",
                            "--report-json-pretty")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["removed"], 4)
        self.assertEqual(self._top_keys(proc.stdout),
                         sorted(self._top_keys(proc.stdout)))
        self.assertTrue((self.root / "a1.txt").exists())
        self.assertFalse((self.root / "a2.txt").exists())

    def test_no_duplicates_pretty_exit_0(self):
        for name in ("a2.txt", "a3.txt", "b2.bin", "e2.txt"):
            (self.root / name).unlink()
        proc = self.run_cli("--report-json-pretty")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(json.loads(proc.stdout)["groups"], [])


class ReplacedExtraTests(unittest.TestCase):
    """Regression (v1.15.0 fix): an extra replaced after the scan by
    a symlink or a non-regular file used to be unlinked/trashed by
    remove_extras and counted as freed at the symlink *target's*
    size (plan_removal previewed the same fiction). The scan never
    groups symlinks/non-regular files, so such a path is not a
    duplicate copy any more and must be left in place."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for name in ("a.txt", "b.txt", "c.txt"):
            (self.root / name).write_bytes(b"D" * 100)
        groups, *_ = fd.find_duplicates(self.root)
        self.assertEqual(len(groups), 1)
        self.group = groups[0]

    def tearDown(self):
        self.tmp.cleanup()

    def test_symlink_and_fifo_extras_are_skipped_not_counted(self):
        outside = self.root / "outside.bin"
        outside.write_bytes(b"X" * 5000)
        (self.root / "b.txt").unlink()
        (self.root / "b.txt").symlink_to(outside)
        (self.root / "c.txt").unlink()
        if hasattr(os, "mkfifo"):
            os.mkfifo(self.root / "c.txt")
        else:
            (self.root / "c.txt").mkdir()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            extras, freed, trashed = fd.plan_removal(
                [self.group], "first")
            removed, freed_r, trashed_r = fd.remove_extras(
                [self.group], "first")
        self.assertEqual((extras, freed, trashed), ([], 0, 0))
        self.assertEqual((removed, freed_r, trashed_r), (0, 0, 0))
        self.assertIn("replaced by a symlink", err.getvalue())
        self.assertTrue((self.root / "a.txt").exists())  # keeper
        self.assertTrue((self.root / "b.txt").is_symlink())
        self.assertEqual(outside.stat().st_size, 5000)  # target intact
        self.assertTrue(os.path.lexists(self.root / "c.txt"))

    def test_directory_extra_is_skipped(self):
        (self.root / "b.txt").unlink()
        (self.root / "b.txt").mkdir()
        (self.root / "b.txt" / "inner.txt").write_bytes(b"keep me")
        with contextlib.redirect_stderr(io.StringIO()):
            removed, freed, _ = fd.remove_extras([self.group], "first")
        # c.txt (a real extra) is removed; the directory is not.
        self.assertEqual((removed, freed), (1, 100))
        self.assertTrue((self.root / "b.txt" / "inner.txt").exists())
        self.assertTrue((self.root / "a.txt").exists())
        self.assertFalse((self.root / "c.txt").exists())

    def test_symlink_extra_is_not_trashed_either(self):
        (self.root / "b.txt").unlink()
        (self.root / "b.txt").symlink_to(self.root / "a.txt")
        # Isolate the trash (freedesktop fallback + temp HOME), like
        # TrashAccountingTests, so the real trash is never touched.
        saved_send2trash, fd.send2trash = fd.send2trash, None
        home = tempfile.TemporaryDirectory()
        saved_home = os.environ.get("HOME")
        os.environ["HOME"] = home.name
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                removed, freed, trashed = fd.remove_extras(
                    [self.group], "first", trash=True)
        finally:
            fd.send2trash = saved_send2trash
            if saved_home is None:
                os.environ.pop("HOME", None)
            else:
                os.environ["HOME"] = saved_home
            home.cleanup()
        # Only c.txt is trashed (100 B held, 0 freed); the symlink
        # stays and contributes nothing.
        self.assertEqual((removed, freed, trashed), (1, 0, 100))
        self.assertTrue((self.root / "b.txt").is_symlink())
        self.assertTrue((self.root / "a.txt").exists())

    def test_normal_extras_still_removed(self):
        removed, freed, trashed = fd.remove_extras(
            [self.group], "first")
        self.assertEqual((removed, freed, trashed), (2, 200, 0))
        self.assertTrue((self.root / "a.txt").exists())


class KeepLargestTests(unittest.TestCase):
    """--keep-largest (v1.16.0): exact duplicates share a logical
    size, so the keeper is the surviving copy with the largest
    allocated on-disk size (st_blocks x 512); ties (the common
    case) break lexicographically by path. Via the flag
    (requires --delete) or --keep largest (report previews)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        # Same content (100000 zero bytes), different allocation:
        # a_sparse is a hole, z_dense is fully written. Names are
        # chosen so 'first' and the tie-break would keep the
        # sparse copy -- only allocated size keeps z_dense.
        with open(self.root / "a_sparse.bin", "wb") as f:
            f.seek(99999)
            f.write(b"\0")
        (self.root / "z_dense.bin").write_bytes(b"\0" * 100000)
        # Tie group: identical small copies, equal allocation.
        (self.root / "m1.txt").write_bytes(b"M" * 100)
        (self.root / "m2.txt").write_bytes(b"M" * 100)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args, env_extra=None):
        env = dict(os.environ)
        env.update(env_extra or {})
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root), *args],
            capture_output=True, text=True, env=env)

    def _group(self, name):
        groups, *_ = fd.find_duplicates(self.root)
        for group in groups:
            if any(p.name == name for p in group):
                return group
        raise AssertionError(f"group with {name} not found")

    def test_largest_allocated_beats_first_and_sparse(self):
        sparse = self.root / "a_sparse.bin"
        dense = self.root / "z_dense.bin"
        if not hasattr(sparse.stat(), "st_blocks"):
            self.skipTest("st_blocks not available")
        if fd._allocated_bytes(sparse.stat()) >= \
                fd._allocated_bytes(dense.stat()):
            self.skipTest("filesystem does not allocate sparsely")
        group = self._group("a_sparse.bin")
        self.assertEqual(sparse.stat().st_size,
                         dense.stat().st_size)  # logical tie
        self.assertEqual(fd.choose_keeper(group, "first"), sparse)
        self.assertEqual(fd.choose_keeper(group, "largest"), dense)
        # Deterministic regardless of group order.
        self.assertEqual(
            fd.choose_keeper(list(reversed(group)), "largest"), dense)
        keeper, reason = fd.keeper_info(group, "largest")
        self.assertEqual(keeper, dense)
        self.assertIn("largest allocated size", reason)
        self.assertIn("logical size is identical", reason)
        self.assertIn(
            f"{fd._allocated_bytes(dense.stat())} byte(s) on disk",
            reason)

    def test_tie_break_is_lexicographic_regardless_of_order(self):
        m1, m2 = self.root / "m1.txt", self.root / "m2.txt"
        if fd._allocated_bytes(m1.stat()) != \
                fd._allocated_bytes(m2.stat()):
            self.skipTest("tie fixture allocated unequally")
        self.assertEqual(fd.choose_keeper([m1, m2], "largest"), m1)
        self.assertEqual(fd.choose_keeper([m2, m1], "largest"), m1)

    def test_allocated_bytes_fallback_without_st_blocks(self):
        class FakeStat:
            st_size = 1234
        self.assertEqual(fd._allocated_bytes(FakeStat()), 1234)

        class FakeBlocks:
            st_size = 1234
            st_blocks = 16
        self.assertEqual(fd._allocated_bytes(FakeBlocks()), 8192)

    def test_report_mode_previews_and_deletes_nothing(self):
        proc = self.run_cli("--keep", "largest")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("largest allocated size", proc.stdout)
        self.assertIn("logical size is identical", proc.stdout)
        proc = self.run_cli("--keep", "largest", "--json")
        self.assertEqual(proc.returncode, 1)
        payload = json.loads(proc.stdout)
        self.assertTrue(all(g["kept_policy"] == "largest"
                            for g in payload["groups"]))
        for name in ("a_sparse.bin", "z_dense.bin", "m2.txt"):
            self.assertTrue((self.root / name).exists())

    def test_delete_flag_and_dry_run(self):
        proc = self.run_cli("--delete", "--keep-largest",
                            "--dry-run", "--report-json-pretty")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["kept_policy"], "largest")
        self.assertEqual(payload["would_remove"], 2)
        self.assertTrue((self.root / "a_sparse.bin").exists())
        proc = self.run_cli("--delete", "--keep-largest")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("(kept: largest)", proc.stdout)
        # Dense copy survives (when allocation differs); the tie
        # group keeps m1. Sparse may survive only on filesystems
        # where it allocated as much as the dense copy.
        survivors = [n for n in ("a_sparse.bin", "z_dense.bin")
                     if (self.root / n).exists()]
        self.assertEqual(len(survivors), 1)
        if hasattr((self.root / survivors[0]).stat(), "st_blocks"):
            self.assertEqual(survivors, ["z_dense.bin"])
        self.assertTrue((self.root / "m1.txt").exists())
        self.assertFalse((self.root / "m2.txt").exists())

    def test_flag_conflicts_are_usage_errors(self):
        cases = [
            (("--keep-largest",), "requires --delete"),
            (("--delete", "--keep-largest", "--keep", "first"),
             "cannot be combined with --keep"),
            (("--delete", "--keep-largest", "--keep-oldest"),
             "cannot be used together"),
            (("--delete", "--keep-largest", "--keep-newest"),
             "cannot be used together"),
            (("--delete", "--keep-largest", "--keep-shortest-path"),
             "cannot be used together"),
            (("--delete",), "--keep-largest"),
        ]
        for args, message in cases:
            with self.subTest(args=args):
                proc = self.run_cli(*args)
                self.assertEqual(proc.returncode, 2)
                self.assertIn(message, proc.stderr)
                self.assertNotIn("Traceback", proc.stderr)
        for name in ("a_sparse.bin", "z_dense.bin", "m2.txt"):
            self.assertTrue((self.root / name).exists())

    def test_gone_or_replaced_largest_next_survives(self):
        group = self._group("m1.txt")
        (self.root / "m1.txt").unlink()
        (self.root / "m1.txt").mkdir()  # replaced by a directory
        self.assertEqual(fd.choose_keeper(group, "largest"),
                         self.root / "m2.txt")
        removed, freed, _ = fd.remove_extras([group], "largest")
        self.assertEqual((removed, freed), (0, 0))
        self.assertTrue((self.root / "m2.txt").exists())
        self.assertTrue((self.root / "m1.txt").is_dir())


class ReportCsvPrettyTests(unittest.TestCase):
    """--report-csv-pretty (v1.16.0): the --csv rows as an aligned
    table. No FILE = stdout instead of the text report (conflicts
    with --json); FILE = written there with the --csv/--report-html
    guards, stdout report unchanged. Statuses match --csv."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        build_fixture(self.root)
        self.out = tempfile.TemporaryDirectory()
        self.out_root = Path(self.out.name)

    def tearDown(self):
        self.tmp.cleanup()
        self.out.cleanup()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root), *args],
            capture_output=True, text=True)

    def test_render_aligned_escaped_and_empty(self):
        rows = [
            {"group_id": 1, "path": Path("/x/a|b.txt"),
             "size_bytes": 100, "hash": "abc", "status": "kept"},
            {"group_id": 10, "path": Path("/longer/pa\nth.txt"),
             "size_bytes": 5, "hash": "def", "status": "duplicate"},
        ]
        text = fd.render_csv_pretty(rows)
        lines = text.splitlines()
        self.assertEqual(len(lines), 4)  # newline in path escaped
        self.assertIn(r"/x/a\|b.txt", text)
        self.assertIn(r"/longer/pa\nth.txt", text)
        # Column separators line up on every line.
        for line in (lines[0], lines[2], lines[3]):
            self.assertEqual(line.index("|"), lines[0].index("|"))
        self.assertEqual(lines[1].index("+"), lines[0].index("|"))
        self.assertIn("       1 |", lines[2])   # numeric right-align
        self.assertIn("     100 |", lines[2])
        empty = fd.render_csv_pretty([])
        self.assertEqual(len(empty.splitlines()), 2)
        self.assertTrue(empty.startswith("group_id | path"))

    def test_stdout_form_report_mode(self):
        proc = self.run_cli("--report-csv-pretty")
        self.assertEqual(proc.returncode, 1)  # duplicates found
        lines = proc.stdout.splitlines()
        self.assertTrue(lines[0].startswith("group_id | path"))
        self.assertIn("-+-", lines[1])
        self.assertIn("a1.txt", proc.stdout)
        self.assertIn("| kept", proc.stdout)
        self.assertIn("| duplicate", proc.stdout)
        self.assertNotIn("Scanned", proc.stdout)  # table, not text
        # Same rows as --csv (group order, statuses, hashes).
        csv_path = self.out_root / "r.csv"
        proc2 = self.run_cli("--csv", str(csv_path))
        self.assertEqual(proc2.returncode, 1)
        with open(csv_path, newline="", encoding="utf-8") as f:
            csv_rows = list(csv.DictReader(f))
        self.assertEqual(len(csv_rows), 7)  # 3 + 2 + 2 fixture files
        for row in csv_rows:
            self.assertIn(row["hash"], proc.stdout)
            self.assertIn(Path(row["path"]).name, proc.stdout)

    def test_stdout_form_conflicts_with_json(self):
        for args in (("--report-csv-pretty", "--json"),
                     ("--report-csv-pretty", "--report-json-pretty"),
                     ("--delete", "--keep", "first",
                      "--report-csv-pretty", "--json")):
            with self.subTest(args=args):
                proc = self.run_cli(*args)
                self.assertEqual(proc.returncode, 2)
                self.assertIn("cannot be combined with --json",
                              proc.stderr)
        self.assertTrue((self.root / "a2.txt").exists())

    def test_file_form_composes_with_json_and_csv(self):
        pretty = self.out_root / "pretty.txt"
        csv_path = self.out_root / "r.csv"
        proc = self.run_cli("--report-csv-pretty", str(pretty),
                            "--csv", str(csv_path), "--json")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        json.loads(proc.stdout)  # stdout is still the JSON report
        text = pretty.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("group_id | path"))
        self.assertIn("| kept", text)
        self.assertTrue(csv_path.exists())

    def test_file_form_guards(self):
        # Same file as --csv / --report-html: refused, exit 2.
        target = self.out_root / "same.txt"
        for args in (("--csv", str(target),
                      "--report-csv-pretty", str(target)),
                     ("--report-html", str(target),
                      "--report-csv-pretty", str(target))):
            with self.subTest(args=args):
                proc = self.run_cli(*args)
                self.assertEqual(proc.returncode, 2)
                self.assertIn("must be different files", proc.stderr)
        # Missing parent: refused before any --delete.
        proc = self.run_cli(
            "--delete", "--keep", "first", "--report-csv-pretty",
            str(self.out_root / "nope" / "pretty.txt"))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("cannot be written", proc.stderr)
        self.assertTrue((self.root / "a2.txt").exists())
        # Pointing at a duplicate (the keeper): refused, intact.
        keeper = self.root / "a1.txt"
        proc = self.run_cli("--delete", "--keep", "first",
                            "--report-csv-pretty", str(keeper))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("would overwrite it", proc.stderr)
        self.assertEqual(keeper.read_bytes(), b"A" * 100)
        self.assertTrue((self.root / "a2.txt").exists())

    def test_delete_and_dry_run_statuses(self):
        proc = self.run_cli("--delete", "--keep", "first",
                            "--dry-run", "--report-csv-pretty")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("DRY RUN", proc.stdout)
        self.assertIn("| would_delete", proc.stdout)
        self.assertTrue((self.root / "a2.txt").exists())
        pretty = self.out_root / "pretty.txt"
        proc = self.run_cli("--delete", "--keep", "first",
                            "--report-csv-pretty", str(pretty))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Deleted 4 duplicate file(s)", proc.stdout)
        text = pretty.read_text(encoding="utf-8")
        self.assertIn("| deleted", text)
        self.assertIn("| kept", text)
        self.assertTrue((self.root / "a1.txt").exists())
        self.assertFalse((self.root / "a2.txt").exists())

    def test_no_duplicates_stdout_and_file(self):
        for name in ("a2.txt", "a3.txt", "b2.bin", "e2.txt"):
            (self.root / name).unlink()
        proc = self.run_cli("--report-csv-pretty")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(len(proc.stdout.splitlines()), 2)
        pretty = self.out_root / "pretty.txt"
        proc = self.run_cli("--report-csv-pretty", str(pretty))
        self.assertEqual(proc.returncode, 0)
        self.assertIn("No duplicate files found.", proc.stdout)
        self.assertEqual(
            len(pretty.read_text(encoding="utf-8").splitlines()), 2)

    def test_similar_name_section_not_lost_on_stdout(self):
        (self.root / "photo.jpg").write_bytes(b"P" * 60)
        (self.root / "photo (1).jpg").write_bytes(b"Q" * 60)
        proc = self.run_cli("--similar-name", "--report-csv-pretty")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("group_id | path", proc.stdout)
        self.assertIn("Similar-name groups (report only",
                      proc.stdout)
        self.assertIn("photo (1).jpg", proc.stdout)


class ReportTargetNonRegularTests(unittest.TestCase):
    """Regression (v1.16.0 fix): an existing --csv/--report-html
    target that is not a regular file (FIFO, device, socket)
    passed report_path_problem (exists + W_OK), so --delete
    removed the duplicates first and only then did opening the
    report block forever on a FIFO, discard into /dev/null, or
    fail on /dev/full. Refused up front now, like other
    unwritable targets."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "a.txt").write_bytes(b"D" * 100)
        (self.root / "b.txt").write_bytes(b"D" * 100)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root), *args],
            capture_output=True, text=True, timeout=30)

    def test_fifo_target_refused_before_delete(self):
        if not hasattr(os, "mkfifo"):
            self.skipTest("os.mkfifo not available")
        fifo = self.root / "report.csv"
        os.mkfifo(fifo)
        self.assertIn("not a regular file",
                      fd.csv_path_problem(fifo))
        for flag in ("--csv", "--report-html",
                     "--report-csv-pretty"):
            with self.subTest(flag=flag):
                proc = self.run_cli("--delete", "--keep", "first",
                                    flag, str(fifo))
                self.assertEqual(proc.returncode, 2)
                self.assertIn("not a regular file", proc.stderr)
                # Nothing deleted, no hang (timeout would fail).
                self.assertTrue((self.root / "b.txt").exists())

    def test_device_target_refused(self):
        for device in ("/dev/null", "/dev/full"):
            if not Path(device).exists():
                continue
            with self.subTest(device=device):
                self.assertIn("not a regular file",
                              fd.report_path_problem(device, "--csv"))
                proc = self.run_cli("--delete", "--keep", "first",
                                    "--csv", device)
                self.assertEqual(proc.returncode, 2)
                self.assertTrue((self.root / "b.txt").exists())

    def test_symlink_to_fifo_refused_regular_still_ok(self):
        if not hasattr(os, "mkfifo"):
            self.skipTest("os.mkfifo not available")
        fifo = self.root / "fifo"
        os.mkfifo(fifo)
        link = self.root / "link.csv"
        link.symlink_to(fifo)
        self.assertIn("not a regular file",
                      fd.csv_path_problem(link))
        # A regular file target (and symlink to one) still passes.
        regular = self.root / "ok.csv"
        regular.write_text("old", encoding="utf-8")
        self.assertIsNone(fd.csv_path_problem(regular))
        ok_link = self.root / "ok-link.csv"
        ok_link.symlink_to(regular)
        self.assertIsNone(fd.csv_path_problem(ok_link))
        proc = self.run_cli("--csv", str(ok_link))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("group_id", regular.read_text(encoding="utf-8"))


class KeepExactPathTests(unittest.TestCase):
    """--keep-exact-path (v1.17.0): the named copy is the
    keeper; repeatable; a group with no protected copy is
    skipped entirely (nothing deleted from it); conflicts and
    a missing/non-regular protected path are usage errors."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for name in ("x1.txt", "x2.txt", "x3.txt"):
            (self.root / name).write_bytes(b"X" * 100)
        for name in ("y1.bin", "y2.bin"):
            (self.root / name).write_bytes(b"Y" * 1000)
        (self.root / "unique.txt").write_bytes(b"U" * 50)
        self.out = tempfile.TemporaryDirectory()
        self.out_root = Path(self.out.name)

    def tearDown(self):
        self.tmp.cleanup()
        self.out.cleanup()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root), *args],
            capture_output=True, text=True, timeout=30)

    def _group(self, *names):
        return [self.root / name for name in names]

    def test_choose_keepers_spellings_and_multiple(self):
        group = self._group("x1.txt", "x2.txt", "x3.txt")
        x2 = self.root / "x2.txt"
        # Different spelling of the same file still matches.
        self.assertEqual(
            fd.choose_keeper(group, "exact-path",
                             [str(self.root / "." / "x2.txt")]), x2)
        # A symlink alias is NOT the exact path: it protects
        # nothing (and the CLI refuses it outright).
        link = self.root / "alias.txt"
        link.symlink_to(x2)
        self.assertEqual(
            fd.choose_keepers(group, "exact-path", [link]), [])
        self.assertIn("symlink",
                      fd.keep_exact_path_problem(link))
        # Repeatable: every protected copy in the group is kept.
        self.assertEqual(
            fd.choose_keepers(group, "exact-path",
                              [self.root / "x1.txt",
                               self.root / "x3.txt",
                               self.root / "x1.txt"]),
            [self.root / "x1.txt", self.root / "x3.txt"])
        # No protected copy in the group: no keeper, skip reason.
        y_group = self._group("y1.bin", "y2.bin")
        self.assertEqual(
            fd.choose_keepers(y_group, "exact-path", [x2]), [])
        self.assertIsNone(
            fd.choose_keeper(y_group, "exact-path", [x2]))
        keeper, reason = fd.keeper_info(y_group, "exact-path", [x2])
        self.assertIsNone(keeper)
        self.assertIn("group skipped", reason)
        keeper, reason = fd.keeper_info(group, "exact-path", [x2])
        self.assertEqual(keeper, x2)
        self.assertIn("--keep-exact-path", reason)

    def test_delete_keeps_exact_and_skips_other_group(self):
        proc = self.run_cli(
            "--delete", "--keep-exact-path",
            str(self.root / "x2.txt"))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue((self.root / "x2.txt").exists())
        self.assertFalse((self.root / "x1.txt").exists())
        self.assertFalse((self.root / "x3.txt").exists())
        # Group without the protected path: untouched.
        self.assertTrue((self.root / "y1.bin").exists())
        self.assertTrue((self.root / "y2.bin").exists())
        self.assertIn("kept: none", proc.stdout)
        self.assertIn("group skipped", proc.stdout)

    def test_repeatable_across_and_within_groups(self):
        proc = self.run_cli(
            "--delete",
            "--keep-exact-path", str(self.root / "x1.txt"),
            "--keep-exact-path", str(self.root / "x3.txt"),
            "--keep-exact-path", str(self.root / "y2.bin"))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for name in ("x1.txt", "x3.txt", "y2.bin"):
            self.assertTrue((self.root / name).exists(), name)
        for name in ("x2.txt", "y1.bin"):
            self.assertFalse((self.root / name).exists(), name)

    def test_dry_run_statuses_and_json(self):
        tsv = self.out_root / "r.tsv"
        proc = self.run_cli(
            "--delete", "--dry-run", "--keep-exact-path",
            str(self.root / "x2.txt"), "--report-tsv", str(tsv))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue((self.root / "x1.txt").exists())
        rows = [line.split("\t")
                for line in tsv.read_text(
                    encoding="utf-8").splitlines()[1:]]
        status = {Path(r[1]).name: r[4] for r in rows}
        self.assertEqual(status["x2.txt"], "kept")
        self.assertEqual(status["x1.txt"], "would_delete")
        self.assertEqual(status["y1.bin"], "skipped")
        self.assertEqual(status["y2.bin"], "skipped")
        proc = self.run_cli(
            "--delete", "--dry-run", "--json",
            "--keep-exact-path", str(self.root / "x2.txt"))
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["kept_policy"], "exact-path")
        self.assertEqual(payload["kept_files"],
                         [str(self.root / "x2.txt")])
        self.assertEqual(payload["skipped_groups"], 1)
        self.assertEqual(
            payload["keep_exact_paths"],
            [str((self.root / "x2.txt").resolve())])

    def test_conflicts_and_bad_protected_paths(self):
        x2 = str(self.root / "x2.txt")
        bad = [
            ("--keep-exact-path", x2),  # requires --delete
            ("--delete", "--keep", "first",
             "--keep-exact-path", x2),
            ("--delete", "--keep-oldest",
             "--keep-exact-path", x2),
            ("--delete", "--keep-largest",
             "--keep-exact-path", x2),
            ("--delete", "--keep-exact-path",
             str(self.root / "missing.txt")),
            ("--delete", "--keep-exact-path", str(self.root)),
            ("--delete", "--keep-exact-path", ""),
            ("--delete", "--keep-exact-path",
             str(self.root / "broken-link")),
        ]
        (self.root / "broken-link").symlink_to(
            self.root / "nope.txt")
        if hasattr(os, "mkfifo"):
            fifo = self.root / "fifo"
            os.mkfifo(fifo)
            bad.append(("--delete", "--keep-exact-path", str(fifo)))
        for args in bad:
            with self.subTest(args=args):
                proc = self.run_cli(*args)
                self.assertEqual(proc.returncode, 2, proc.stdout)
                self.assertTrue((self.root / "x1.txt").exists())
                self.assertTrue((self.root / "y1.bin").exists())

    def test_protected_in_no_group_warns_deletes_nothing(self):
        proc = self.run_cli(
            "--delete", "--keep-exact-path",
            str(self.root / "unique.txt"))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("not in any duplicate group", proc.stderr)
        for name in ("x1.txt", "x2.txt", "y1.bin", "y2.bin"):
            self.assertTrue((self.root / name).exists(), name)

    def test_replaced_protected_copy_group_skipped(self):
        group = self._group("x1.txt", "x2.txt", "x3.txt")
        x2 = self.root / "x2.txt"
        x2.unlink()
        x2.symlink_to(self.root / "x1.txt")  # replaced by symlink
        self.assertEqual(
            fd.choose_keepers(group, "exact-path", [x2]), [])
        removed, freed, _trashed = fd.remove_extras(
            [group], "exact-path", keep_exact_paths=[x2])
        self.assertEqual((removed, freed), (0, 0))
        self.assertTrue((self.root / "x1.txt").exists())
        self.assertTrue((self.root / "x3.txt").exists())
        self.assertTrue(x2.is_symlink())  # never removed either
        # Another surviving protected copy still anchors the group;
        # the replaced protected path itself is left alone.
        removed, _freed, _trashed = fd.remove_extras(
            [group], "exact-path",
            keep_exact_paths=[x2, self.root / "x3.txt"])
        self.assertEqual(removed, 1)  # only x1
        self.assertFalse((self.root / "x1.txt").exists())
        self.assertTrue((self.root / "x3.txt").exists())
        self.assertTrue(x2.is_symlink())

    def test_report_cannot_overwrite_protected_file(self):
        unique = self.root / "unique.txt"
        for flag in ("--csv", "--report-tsv", "--report-html"):
            with self.subTest(flag=flag):
                proc = self.run_cli(
                    "--delete", "--keep-exact-path",
                    str(self.root / "x2.txt"),
                    "--keep-exact-path", str(unique),
                    flag, str(unique))
                self.assertEqual(proc.returncode, 2)
                self.assertIn("protected copy", proc.stderr)
                self.assertEqual(unique.read_bytes(), b"U" * 50)
                self.assertTrue((self.root / "x1.txt").exists())

    def test_report_json_exact_path_fields(self):
        groups, scanned = fd.find_duplicates(self.root)[:2]
        payload = json.loads(fd.report_json(
            groups, scanned, self.root, keep="exact-path",
            keep_exact_paths=[self.root / "x2.txt"]))
        by_count = {g["count"]: g for g in payload["groups"]}
        self.assertEqual(by_count[3]["kept"],
                         str(self.root / "x2.txt"))
        self.assertEqual(by_count[3]["kept_files"],
                         [str(self.root / "x2.txt")])
        self.assertIsNone(by_count[2]["kept"])
        self.assertEqual(by_count[2]["kept_files"], [])
        self.assertIn("group skipped", by_count[2]["kept_reason"])


class ReportTsvTests(unittest.TestCase):
    """--report-tsv (v1.17.0): tab-separated --csv rows, to
    stdout or a FILE with the --csv guards; tabs/newlines in
    paths escaped so one file stays one five-field row."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        build_fixture(self.root)
        self.out = tempfile.TemporaryDirectory()
        self.out_root = Path(self.out.name)

    def tearDown(self):
        self.tmp.cleanup()
        self.out.cleanup()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root), *args],
            capture_output=True, text=True, timeout=30)

    def test_render_escaped_and_empty(self):
        rows = [
            {"group_id": 1, "path": Path("/x/a\tb.txt"),
             "size_bytes": 100, "hash": "abc", "status": "kept"},
            {"group_id": 2, "path": Path("/x/c\nd\re\\f.txt"),
             "size_bytes": 5, "hash": "def",
             "status": "duplicate"},
        ]
        text = fd.render_tsv(rows)
        lines = text.splitlines()
        self.assertEqual(len(lines), 3)  # newline escaped
        self.assertEqual(lines[0],
                         "group_id\tpath\tsize_bytes\thash\tstatus")
        for line in lines:
            self.assertEqual(len(line.split("\t")), 5)
        self.assertIn(r"/x/a\tb.txt", text)
        self.assertIn(r"/x/c\nd\re\\f.txt", text)
        self.assertEqual(fd.render_tsv([]).splitlines(),
                         [lines[0]])

    def test_stdout_report_mode_matches_csv_rows(self):
        proc = self.run_cli("--report-tsv")
        self.assertEqual(proc.returncode, 1)
        self.assertNotIn("Scanned", proc.stdout)
        lines = proc.stdout.splitlines()
        self.assertEqual(len(lines), 8)  # header + 7 fixture files
        csv_path = self.out_root / "r.csv"
        self.assertEqual(
            self.run_cli("--csv", str(csv_path)).returncode, 1)
        with open(csv_path, newline="", encoding="utf-8") as f:
            csv_rows = list(csv.DictReader(f))
        tsv_rows = [line.split("\t") for line in lines[1:]]
        self.assertEqual(
            [(r[0], r[1], r[2], r[3], r[4]) for r in tsv_rows],
            [(r["group_id"], r["path"], r["size_bytes"],
              r["hash"], r["status"]) for r in csv_rows])

    def test_stdout_conflicts(self):
        for args in (("--report-tsv", "--json"),
                     ("--report-tsv", "--report-json-pretty"),
                     ("--report-tsv", "--report-csv-pretty"),
                     ("--delete", "--keep", "first",
                      "--report-tsv", "--json")):
            with self.subTest(args=args):
                proc = self.run_cli(*args)
                self.assertEqual(proc.returncode, 2)
                self.assertIn("stdout", proc.stderr)
        self.assertTrue((self.root / "a2.txt").exists())
        # One stdout report + the other as a FILE composes.
        pretty = self.out_root / "pretty.txt"
        proc = self.run_cli("--report-tsv",
                            "--report-csv-pretty", str(pretty))
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertTrue(pretty.exists())

    def test_file_form_composes_and_guards(self):
        tsv = self.out_root / "r.tsv"
        csv_path = self.out_root / "r.csv"
        proc = self.run_cli("--report-tsv", str(tsv),
                            "--csv", str(csv_path), "--json")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        json.loads(proc.stdout)
        self.assertIn("\tkept", tsv.read_text(encoding="utf-8"))
        # Same file as another report: refused.
        target = self.out_root / "same.txt"
        for args in (("--csv", str(target),
                      "--report-tsv", str(target)),
                     ("--report-html", str(target),
                      "--report-tsv", str(target)),
                     ("--report-csv-pretty", str(target),
                      "--report-tsv", str(target))):
            with self.subTest(args=args):
                proc = self.run_cli(*args)
                self.assertEqual(proc.returncode, 2)
                self.assertIn("must be different files", proc.stderr)
        # Missing parent / broken symlink: refused before delete.
        broken = self.out_root / "broken.tsv"
        broken.symlink_to(self.out_root / "nope" / "r.tsv")
        for target in (self.out_root / "nope" / "r.tsv", broken):
            proc = self.run_cli("--delete", "--keep", "first",
                                "--report-tsv", str(target))
            self.assertEqual(proc.returncode, 2)
            self.assertTrue((self.root / "a2.txt").exists())
        # Pointing at the keeper (also via symlink): refused.
        keeper = self.root / "a1.txt"
        link = self.out_root / "link.tsv"
        link.symlink_to(keeper)
        for target in (keeper, link):
            proc = self.run_cli("--delete", "--keep", "first",
                                "--report-tsv", str(target))
            self.assertEqual(proc.returncode, 2)
            self.assertIn("would overwrite it", proc.stderr)
            self.assertEqual(keeper.read_bytes(), b"A" * 100)
            self.assertTrue((self.root / "a2.txt").exists())
        # FIFO target: refused, no hang, nothing deleted.
        if hasattr(os, "mkfifo"):
            fifo = self.root / "fifo.tsv"
            os.mkfifo(fifo)
            proc = self.run_cli("--delete", "--keep", "first",
                                "--report-tsv", str(fifo))
            self.assertEqual(proc.returncode, 2)
            self.assertIn("not a regular file", proc.stderr)
            self.assertTrue((self.root / "a2.txt").exists())

    def test_delete_and_dry_run_statuses(self):
        proc = self.run_cli("--delete", "--keep", "first",
                            "--dry-run", "--report-tsv")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("DRY RUN", proc.stdout)
        self.assertIn("\twould_delete", proc.stdout)
        self.assertTrue((self.root / "a2.txt").exists())
        tsv = self.out_root / "r.tsv"
        proc = self.run_cli("--delete", "--keep", "first",
                            "--report-tsv", str(tsv))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        text = tsv.read_text(encoding="utf-8")
        self.assertIn("\tdeleted", text)
        self.assertIn("\tkept", text)
        self.assertFalse((self.root / "a2.txt").exists())

    def test_no_duplicates_and_similar_section(self):
        for name in ("a2.txt", "a3.txt", "b2.bin", "e2.txt"):
            (self.root / name).unlink()
        proc = self.run_cli("--report-tsv")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(len(proc.stdout.splitlines()), 1)
        (self.root / "photo.jpg").write_bytes(b"P" * 60)
        (self.root / "photo (1).jpg").write_bytes(b"Q" * 60)
        proc = self.run_cli("--similar-name", "--report-tsv")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("Similar-name groups (report only",
                      proc.stdout)

    def test_tab_and_newline_filenames_stay_one_row(self):
        (self.root / "a\tb.txt").write_bytes(b"T" * 77)
        (self.root / "c\nd.txt").write_bytes(b"T" * 77)
        proc = self.run_cli("--min-size", "77", "--max-size", "77",
                            "--report-tsv")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        lines = proc.stdout.splitlines()
        self.assertEqual(len(lines), 3)  # header + 2 files
        for line in lines:
            self.assertEqual(len(line.split("\t")), 5)
        self.assertIn(r"a\tb.txt", proc.stdout)
        self.assertIn(r"c\nd.txt", proc.stdout)


class KeeperVanishesMidDeleteTests(unittest.TestCase):
    """Regression (v1.17.0 fix): the keeper was chosen once per
    group and never re-checked, so if it vanished or was
    replaced while an earlier extra was being removed (another
    process deleting it concurrently), the remaining extras
    were still removed and the group lost every copy."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.a, self.b, self.c = (self.root / name for name in
                                  ("a.txt", "b.txt", "c.txt"))
        for path in (self.a, self.b, self.c):
            path.write_bytes(b"X" * 100)
        self.group = [self.a, self.b, self.c]

    def tearDown(self):
        self.tmp.cleanup()

    def test_keeper_deleted_during_trash_stops_removal(self):
        def fake_trash(path):
            if self.a.exists():
                self.a.unlink()  # concurrent deletion of keeper
            path.rename(self.root / ("trashed-" + path.name))
            return True

        with mock.patch.object(fd, "move_to_trash", fake_trash):
            removed, _freed, _trashed = fd.remove_extras(
                [self.group], "first", trash=True)
        self.assertEqual(removed, 1)  # only b
        self.assertFalse(self.a.exists())
        self.assertTrue(self.c.exists())  # last copy survives

    def test_keeper_replaced_during_trash_stops_removal(self):
        def fake_trash(path):
            if self.a.exists() and not self.a.is_symlink():
                self.a.unlink()
                self.a.symlink_to(self.c)
            path.rename(self.root / ("trashed-" + path.name))
            return True

        with mock.patch.object(fd, "move_to_trash", fake_trash):
            removed, _freed, _trashed = fd.remove_extras(
                [self.group], "first", trash=True)
        self.assertEqual(removed, 1)
        self.assertTrue(self.c.exists())

    def test_keeper_gone_before_unlink_keeps_extras(self):
        real_extra_size = fd._extra_size

        def vanishing(path):
            if self.a.exists():
                self.a.unlink()
            return real_extra_size(path)

        with mock.patch.object(fd, "_extra_size", vanishing):
            removed, freed, _trashed = fd.remove_extras(
                [self.group], "first")
        self.assertEqual((removed, freed), (0, 0))
        self.assertTrue(self.b.exists())
        self.assertTrue(self.c.exists())

    def test_normal_removal_unaffected(self):
        removed, freed, _trashed = fd.remove_extras(
            [self.group], "first")
        self.assertEqual((removed, freed), (2, 200))
        self.assertTrue(self.a.exists())


if __name__ == "__main__":
    unittest.main()
