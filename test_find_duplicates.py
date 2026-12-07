#!/usr/bin/env python3
"""Tests for find_duplicates.py — size report, trash accounting, regressions,
progress output, --delete-empty-dirs, and the group-sort fix (groups sort by the size already
known from the scan, instead of re-statting a group member).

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
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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
         self.excluded, self.nonreg) = fd.find_duplicates(self.root)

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
        groups, scanned, _, skipped_links, _, _ = fd.find_duplicates(
            self.root)
        self.assertEqual(groups, [])
        self.assertEqual(scanned, 2)
        self.assertEqual(skipped_links, 1)

    def test_hard_link_plus_real_copy_groups_only_real_copy(self):
        (self.root / "orig.txt").write_bytes(b"X" * 64)
        os.link(self.root / "orig.txt", self.root / "link.txt")
        (self.root / "copy.txt").write_bytes(b"X" * 64)
        groups, _, _, skipped_links, _, _ = fd.find_duplicates(self.root)
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0]), 2)  # orig + copy, not the hard link
        self.assertEqual(skipped_links, 1)

    def test_same_size_different_content_not_grouped(self):
        (self.root / "a.bin").write_bytes(b"A" * 100)
        (self.root / "b.bin").write_bytes(b"B" * 100)
        groups, _, _, _, _, _ = fd.find_duplicates(self.root)
        self.assertEqual(groups, [])

    def test_min_size_excludes_empty_group(self):
        (self.root / "e1.txt").write_bytes(b"")
        (self.root / "e2.txt").write_bytes(b"")
        groups, _, skipped, _, _, _ = fd.find_duplicates(
            self.root, min_size=1)
        self.assertEqual(groups, [])
        self.assertEqual(skipped, 2)
        groups, _, _, _, _, _ = fd.find_duplicates(self.root, min_size=0)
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
        self.groups, _, _, _, _, _ = fd.find_duplicates(self.root)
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
        groups, scanned, _, _, excluded, _ = self._scan("*.log")
        self.assertEqual(excluded, 4)   # a1, a2, sub/c1, sub/c2
        self.assertEqual(scanned, 6)    # b1, b2, d1, d2, x, y
        self.assertEqual(len(groups), 3)  # b, node_modules, tmp groups
        self.assertFalse(any(p.suffix == ".log" for g in groups for p in g))

    def test_exclude_comma_separated_and_repeatable(self):
        groups, scanned, _, _, excluded, _ = self._scan(
            "*.log,*.tmp", "node_modules")
        self.assertEqual(excluded, 8)
        self.assertEqual(scanned, 2)  # only b1, b2
        self.assertEqual(len(groups), 1)
        self.assertEqual([p.name for p in groups[0]], ["b1.txt", "b2.txt"])

    def test_exclude_directory_name_skips_whole_tree(self):
        groups, _, _, _, excluded, _ = self._scan("node_modules")
        self.assertEqual(excluded, 2)
        self.assertEqual(len(groups), 3)  # log (4 files), b, tmp groups
        self.assertFalse(any("node_modules" in p.parts
                             for g in groups for p in g))

    def test_exclude_relative_path_pattern(self):
        groups, _, _, _, excluded, _ = self._scan("sub/*.tmp")
        self.assertEqual(excluded, 2)
        self.assertEqual(len(groups), 3)  # log (4 files), b, node_modules
        self.assertFalse(any(p.suffix == ".tmp" for g in groups for p in g))

    def test_excluded_files_absent_from_reports(self):
        groups, scanned, skipped, links, excluded, nonreg = self._scan(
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
         self.excluded, self.nonreg) = fd.find_duplicates(self.root)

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


if __name__ == "__main__":
    unittest.main()
