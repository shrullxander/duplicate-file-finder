# duplicate-file-finder

Find duplicate files by content. A small, dependency-free command-line tool:
it groups files by size first (cheap pre-filter), then hashes only the
size-collision candidates with SHA-256, so files that merely share a size
are never reported as duplicates.

## Requirements

- Python 3.10+
- Standard library only — no dependencies to install.
- Optional: [`send2trash`](https://pypi.org/project/Send2Trash/) (`pip install send2trash`) for the `--trash` option on systems where the built-in fallback does not fit; without it the tool uses the freedesktop trash folder (`~/.local/share/Trash`) directly.

## Usage

Scan a directory and print a report (default, deletes nothing):

```bash
python find_duplicates.py ~/Downloads
```

Example output:

```
Scanned 1240 file(s) under /home/user/Downloads
Found 2 duplicate group(s), 5 files, 1835008 byte(s) wasted.

Group 1: 3 files, 917504 byte(s) each, 2752512 byte(s) total (1835008 byte(s) wasted)
  /home/user/Downloads/photo.jpg
  /home/user/Downloads/photo (1).jpg
  /home/user/Downloads/backup/photo.jpg

Group 2: 2 files, 0 byte(s) each, 0 byte(s) total (0 byte(s) wasted)
  /home/user/Downloads/empty1.txt
  /home/user/Downloads/empty2.txt

Size report
  Group 1: 3 x 917504 byte(s) = 2752512 byte(s) total, 1835008 byte(s) wasted
  Group 2: 2 x 0 byte(s) = 0 byte(s) total, 0 byte(s) wasted
Total wasted: 1835008 byte(s)
Total in duplicate files: 2752512 byte(s)
Wasted share: 66.7% of duplicate bytes
```

## Size report

Every group line shows, per group: the size of one copy, the group's
total size (copies × size) and the bytes wasted — the space all copies
beyond the first take up, i.e. `(copies - 1) × size`. The **Size report**
section at the end repeats those numbers in a compact table and adds
the grand totals: total wasted bytes across all groups, total bytes in
duplicate files, and the wasted share of duplicate bytes.

Show sizes in human-readable units instead of raw byte counts:

```bash
python find_duplicates.py ~/Downloads --human-readable   # or: -H
```

```
Group 1: 3 files, 896 KiB each, 2.62 MiB total (1.75 MiB wasted)
...
Total wasted: 1.75 MiB
```

With `--json` every group also carries `total_bytes` (copies × size) and
human-readable `size_human` / `total_bytes_human` /
`wasted_bytes_human` fields, and the top level carries
`total_duplicate_bytes` alongside `total_wasted_bytes`.

Ignore small or large files, or get machine-readable output:

```bash
python find_duplicates.py ~/Downloads --min-size 1KB
python find_duplicates.py ~/Downloads --max-size 10MB
python find_duplicates.py ~/Downloads --min-size 1KB --max-size 10MB
python find_duplicates.py ~/Downloads --json
```

Sizes are bytes, or a number with a `B`, `KB`, `MB`, `GB` or `TB`
suffix (binary units, so `1KB` is 1024 bytes; decimals work too, e.g.
`2.5MB`). `--min-size` skips files below the size, `--max-size` skips
files above it — combine them to scan a size window, e.g. only files
between 1 KB and 10 MB. `--max-size` must be `>= --min-size`, and an
unparseable size is a usage error. The report counts skipped files
(`Skipped N file(s) above --max-size.`), and the JSON report carries
the same count as `skipped_above_max_size`.

Only care about groups with many copies? `--min-count N` reports just
the groups with at least `N` copies (`N` must be `>= 2`; the default
is 2, i.e. every group):

```bash
# Ignore mere pairs; only show content that exists 3+ times
python find_duplicates.py ~/Downloads --min-count 3
```

Groups below `N` are absent from the text, `--json` (which carries
the threshold as `"min_count"`) and `--csv` reports, the wasted-bytes
totals cover only the groups shown, and a `--delete` run leaves
below-`N` groups completely untouched — so `--min-count 3 --delete
--keep first` dedupes triples and up while every pair stays as it is.
If no group reaches `N`, the run reports no duplicates (exit 0). An
`N` below 2 is a usage error (exit 2).

Only scan files from a certain time window with `--newer-than` /
`--older-than` (modification time):

```bash
# Duplicates among files modified within the last 7 days
python find_duplicates.py ~/Downloads --newer-than 7d

# Duplicates among files untouched since before 2024
python find_duplicates.py ~/Downloads --older-than 2024-01-01

# A window: modified during 2024
python find_duplicates.py ~/Downloads --newer-than 2024-01-01 --older-than 2025-01-01
```

The cutoff `WHEN` is a date (`2024-03-01`, local midnight at the
start of that day), a date-time (`2024-03-01T12:30`, optionally with
seconds and a `+07:00`/`Z` offset; naive means local time), or a
duration ago — a number plus `s`/`m`/`h`/`d`/`w` (seconds, minutes,
hours, days, weeks; `m` is minutes, decimals work, e.g. `1.5d`).
`--newer-than 7d` scans only files modified within the last 7 days;
`--older-than 7d` only files modified more than 7 days ago. Files
outside the window are skipped entirely — never grouped, reported,
or deleted — and counted in the report (`Skipped N file(s) outside
the --newer-than/--older-than time window.`, JSON:
`skipped_outside_time_window`, plus the cutoffs as `newer_than` /
`older_than`). A file exactly at a cutoff is outside the window.
Both flags together must form a non-empty window
(`--newer-than` before `--older-than`); an empty window or an
unparseable cutoff (`yesterday`, `7y`, `2024-02-30`) is a usage
error (exit 2) before anything is scanned or deleted. The filter
composes with `--min-size`/`--max-size`, `--exclude`, `--min-count`,
`--csv`, and `--delete` (which then only ever touches files inside
the window).

Pick a different content hash when SHA-256 is slower than you need:

```bash
python find_duplicates.py ~/Downloads --hash-algo md5
```

`--hash-algo` accepts `sha256` (default), `sha1`, `md5` or `blake2b`.
`md5` is the fastest on very large scans and is safe here because files
are grouped by size first — a false duplicate would need two different
files with the same size *and* the same digest. The `--json` report
names the algorithm used (`"hash_algo": "md5"`), so a report always
says how its groups were established.

### Pretty JSON with `--report-json-pretty`

`--json` prints the report with 2-space indent in a documented key
order. `--report-json-pretty` prints the same payload pretty-printed
with 2-space indent **and sorted (stable) keys**, so saved reports
diff cleanly from run to run:

```bash
python find_duplicates.py ~/Downloads --report-json-pretty > report.json
```

- It **implies `--json`** — the flag alone is enough; passing both
  gives the same pretty output.
- The `--delete` and `--dry-run` JSON summaries are formatted the
  same way when the flag is set.
- The payload is identical to `--json` (same fields, same values);
  only key order changes. Plain `--json` is unchanged.

### Pretty CSV table with `--report-csv-pretty`

The `--csv` rows (`group_id`, `path`, `size_bytes`, `hash`, `status`)
as a human-readable aligned table instead of comma-separated lines —
columns padded to a common width, ` | ` between them, numeric columns
right-aligned, and newlines/pipes in paths escaped so one duplicate
stays one line:

```bash
# Table to stdout instead of the text report (redirect to save it)
python find_duplicates.py ~/Downloads --report-csv-pretty
python find_duplicates.py ~/Downloads --report-csv-pretty > report.txt

# Table to a file; the text/JSON report still goes to stdout
python find_duplicates.py ~/Downloads --report-csv-pretty report.txt
python find_duplicates.py ~/Downloads --report-csv-pretty report.txt --json
```

```
group_id | path                            | size_bytes | hash     | status
---------+---------------------------------+------------+----------+----------
       1 | /home/user/Downloads/photo.jpg  |     917504 | 9f2c...  | kept
       1 | /home/user/Downloads/backup.jpg |     917504 | 9f2c...  | duplicate
```

- **No `FILE` = stdout.** The table replaces the text report (a
  `--similar-name` section still follows it), so it cannot be combined
  with `--json` / `--report-json-pretty` — both own stdout; that is a
  usage error (exit 2). Put the flag after `PATH`. In
  `--delete`/`--dry-run` text mode the usual summary prints first,
  then the table with the final statuses.
- **`FILE` = file report**, like `--csv`/`--report-html`: same
  preflight (unwritable, directory, FIFO/device, broken-symlink and
  symlink-loop targets refused with exit 2 before scanning or
  deleting), same refusal when the path *is* a duplicate or
  similar-name file (also via symlink/hard link), and it must differ
  from the `--csv` and `--report-html` files. It composes with
  `--json`, `--csv`, `--report-html`, `--similar-name` and
  `--delete`/`--dry-run`; statuses match `--csv` (`kept`/`duplicate`,
  `would_delete`/`would_trash`, `deleted`/`trashed`/`failed`/`gone`).
- With no duplicates the table is just the header and separator.
  Exit codes are unchanged. This is a display format — paths are
  escaped, not CSV-quoted — so use `--csv` for spreadsheets/scripts.

### TSV report with `--report-tsv`

The `--csv` rows (`group_id`, `path`, `size_bytes`, `hash`, `status`)
as tab-separated values, for tools that prefer TSV over CSV:

```bash
# TSV to stdout instead of the text report (redirect to save it)
python find_duplicates.py ~/Downloads --report-tsv
python find_duplicates.py ~/Downloads --report-tsv > report.tsv

# TSV to a file; the text/JSON report still goes to stdout
python find_duplicates.py ~/Downloads --report-tsv report.tsv
python find_duplicates.py ~/Downloads --report-tsv report.tsv --json
```

- **No `FILE` = stdout.** The TSV replaces the text report (a
  `--similar-name` section still follows it), so it cannot be combined
  with `--json` / `--report-json-pretty` or a stdout
  `--report-csv-pretty` — all own stdout; that is a usage error
  (exit 2). Put the flag after `PATH`. In `--delete`/`--dry-run` text
  mode the usual summary prints first, then the TSV with the final
  statuses.
- **`FILE` = file report**, like `--csv`/`--report-html`: same
  preflight (unwritable, directory, FIFO/device, broken-symlink and
  symlink-loop targets refused with exit 2 before scanning or
  deleting), same refusal when the path *is* a duplicate,
  similar-name or `--keep-exact-path` file (also via symlink/hard
  link), and it must differ from the `--csv`, `--report-html` and
  `--report-csv-pretty` files. It composes with `--json`, `--csv`,
  `--report-html`, `--similar-name` and `--delete`/`--dry-run`;
  statuses match `--csv` (`kept`/`duplicate`,
  `would_delete`/`would_trash`, `deleted`/`trashed`/`failed`/`gone`,
  plus `skipped` for a `--keep-exact-path` group with no protected
  copy).
- Backslashes, tabs, carriage returns and newlines inside a path are
  escaped visibly (`\\`, `\t`, `\r`, `\n`), so one file always
  stays one row with exactly five tab-separated fields even when a
  filename contains a literal tab or newline; unescape those
  sequences to recover the real path. With no duplicates the TSV is
  just the header row. Exit codes are unchanged.

### Only same-name duplicates (`--same-name`)

By default any two files with identical content are duplicates, whatever
they are called. `--same-name` narrows that: files are grouped only when
they have the **same basename and** the same size **and** the same
content hash. Identical content under a different name (`photo.jpg` vs
`photo (1).jpg`) is not grouped, reported, or deleted — handy when the
renamed copies are intentional and only true same-name collisions
(e.g. `backup/photo.jpg` vs `photo.jpg`) count.

```bash
python find_duplicates.py ~/Downloads --same-name
python find_duplicates.py ~/Downloads --same-name --delete --keep newest
```

The basename match is **exact and case-sensitive**: `Photo.jpg` and
`photo.jpg` are different names and are never grouped together, because
on a case-sensitive filesystem they are different files and guessing
they were "the same name" could delete a copy you meant to keep
distinct. `--same-name` composes with `--exclude`,
`--min-size`/`--max-size`, `--hash-algo`, `--min-count`,
`--newer-than`/`--older-than`, `--csv` and `--json` (the JSON report
carries `"same_name": true`), and with `--delete` exactly like any
other grouping: one keeper per group survives under the `--keep`
policy, so no group ever loses every copy.

### Similar-name groups (`--similar-name`, report only)

Copies often *look* like copies before you know whether the content
matches: `photo.jpg`, `Photo (1).jpg`, `photo-copy.jpg`.
`--similar-name` additionally reports groups of same-size files whose
basenames normalize to the same name — lower-cased, separators
(space, `-`, `_`, `.` in the stem) unified, and copy markers stripped
(` (1)`, ` (copy)`, ` copy`, `-copy`, `Copy of `; the extension must
still match, so `photo.jpg` never groups with `photo.png`). Each
group is hashed and labelled `identical`, `different`, or `unknown`
(a file could not be hashed):

```bash
python find_duplicates.py ~/Downloads --similar-name
python find_duplicates.py ~/Downloads --similar-name --json
```

```
Similar-name groups (report only — never deleted by --delete; only exact content duplicates above are):
Similar group 1: 3 files, 100 byte(s) each, normalized name 'photo.jpg', content: different — NOT exact duplicates, these files are never auto-deleted
  /home/user/Downloads/Photo (1).jpg
  /home/user/Downloads/photo-copy.jpg
  /home/user/Downloads/photo.jpg
```

**Safety rule: name similarity never makes a file deletable.**
`--delete` only ever removes members of exact content-duplicate
groups, so a similar-name file whose content differs from its
namesakes always survives a delete run — the similar-name section is
there so you can eyeball likely copies, not so the tool can guess.
`--similar-name` cannot be combined with `--same-name` (the opposite
name policy; usage error, exit 2). It composes with the scan filters
(`--exclude`, `--min-size`/`--max-size`, `--min-count`,
`--newer-than`/`--older-than`, `--hash-algo`), `--json` (top-level
`"similar_name": true` plus `"similar_name_groups"` with
`"report_only": true`), `--csv`, `--report-html`, and `--delete`
(exact groups only). In report mode, similar-name groups alone still
exit 1 (candidates found), even when there are no exact duplicates.

### HTML report with `--report-html`

Write a standalone HTML report as well — handy for sharing or
eyeballing in a browser. The text or `--json` report still goes to
stdout:

```bash
python find_duplicates.py ~/Downloads --report-html report.html
python find_duplicates.py ~/Downloads --similar-name --report-html report.html
```

- One self-contained file: inline CSS only, **no external assets and
  no JavaScript**, and every path is HTML-escaped — a file literally
  named `<script>alert(1)&.txt` shows up as text, not markup.
- Exact groups get a table each (path, size, hash, status) with the
  keeper and why it was kept; statuses match `--csv` (`kept` /
  `duplicate`, `would_delete` / `would_trash` with `--dry-run`,
  `deleted` / `trashed` / `failed` / `gone` after a real `--delete`).
  With `--similar-name`, a clearly labelled report-only section
  follows. With no duplicates the report still written, saying so.
- Same guards as `--csv`: an unwritable path (missing parent
  directory, a directory as the target, a broken symlink into a
  missing directory, a symlink loop) is refused with exit 2 *before*
  the scan and any `--delete` run, and a path that *is* one of the
  duplicate or similar-name files (including via symlink or hard
  link) is refused instead of truncating that copy — worst case the
  keeper, the only surviving copy after `--delete`.
- Composes with `--json`, `--csv` (which must be a different file),
  `--similar-name`, and `--delete`/`--dry-run`.

### CSV export with `--csv`

Write the duplicate report as a CSV file as well, one row per duplicate
file, for spreadsheets or further scripting. The text or `--json`
report still goes to stdout; the CSV is an extra artifact:

```bash
python find_duplicates.py ~/Downloads --csv report.csv
```

```csv
group_id,path,size_bytes,hash,status
1,/home/user/Downloads/photo.jpg,917504,9f2c...a41d,kept
1,/home/user/Downloads/photo (1).jpg,917504,9f2c...a41d,duplicate
1,/home/user/Downloads/backup/photo.jpg,917504,9f2c...a41d,duplicate
2,/home/user/Downloads/empty1.txt,0,e3b0...b855,kept
2,/home/user/Downloads/empty2.txt,0,e3b0...b855,duplicate
```

- `group_id` matches the group numbering in the text/`--json` report
  (groups ordered by wasted bytes, largest first), `size_bytes` is the
  size of one copy, and `hash` is the file's content hash under the
  `--hash-algo` in use.
- `status` is `kept` for the copy that would survive a `--delete` run
  under the keep policy (default `first`) and `duplicate` for the rest
  in report mode; with `--delete --dry-run` it is `kept` or
  `would_delete` (`would_trash` with `--trash`); after a real
  `--delete` run it is `kept`, `deleted` / `trashed`, `failed` (the
  file could not be removed and is still there) or `gone` (it had
  already vanished before the run). Under `--keep-exact-path`, every
  copy in a group with no protected copy is `skipped` (nothing in
  that group is deleted).
- With no duplicates the CSV still written, with just the header row.
  An unwritable `--csv` path (missing parent directory, a directory
  as the target, a read-only location, or an existing target that is
  not a regular file — a FIFO would block the write, `/dev/null`
  would discard the report, `/dev/full` would fail it, all discovered
  only after `--delete` had already run) is refused with exit 2
  *before* the scan and any `--delete` run — the report is written
  after deletion, so discovering the problem then would report an
  error over a deletion that already happened. The destination a
  symlink points at is checked too, so a broken symlink into a
  missing directory (or a symlink loop) is refused up front as well.
- A `--csv` path that *is* one of the duplicate files (including via
  a symlink or hard link to one) is refused with exit 2 before
  anything is deleted or written: writing the report there would
  truncate that copy — with `--delete` pointed at the keeper, it
  would destroy the only surviving copy. Pick a different path.
- The CSV is written after the scan (and, with `--delete`, after the
  delete run), so the `status` column always reflects what actually
  happened. Files are hashed once more for the CSV, so a `--csv` run
  does a little extra I/O — only use it when you need the export.

### Progress on large scans

A scan of thousands of files can take a while and otherwise sits silent.
`--progress` prints periodic updates to stderr — every 200 files scanned
and every 50 files hashed — so you can see it is still working:

```bash
python find_duplicates.py ~/Downloads --progress
```

```
progress: scanned 200 files...
progress: scanned 400 files...
progress: hashed 50 files...
```

Progress never goes to stdout, so `--json` output stays parseable and the
text report stays clean.

### Excluding files with `--exclude`

Skip files by glob pattern so they never appear in duplicate groups, size
reports, or `--delete` runs. Patterns match the path relative to the
scanned directory or the file's basename, so `*.log` skips logs at any
depth; a bare directory name skips the whole tree under it. The flag is
repeatable, and each value may hold several patterns separated by commas.
Matching is case-sensitive, and `*` crosses directory separators (so `**`
behaves the same way).

```bash
# Skip all log files, anywhere under the scanned directory
python find_duplicates.py ~/Downloads --exclude "*.log"

# Several patterns: logs, temp files, and the whole node_modules tree
python find_duplicates.py ~/Downloads --exclude "*.log,*.tmp" --exclude node_modules

# Only .tmp files directly under the sub/ directory
python find_duplicates.py ~/Downloads --exclude "sub/*.tmp"
```

The report notes how many files were excluded (`Skipped N file(s)
excluded by --exclude.`), and the JSON report carries the same count as
`skipped_excluded`.

### Deleting duplicates

**Report-only by default.** Deletion happens only when you pass `--delete`
explicitly, and you must also choose which copy survives with `--keep`
(or name it exactly with `--keep-exact-path`, below):

```bash
# Keep the alphabetically-first path in each group, delete the rest
python find_duplicates.py ~/Downloads --delete --keep first

# Keep the most recently modified copy
python find_duplicates.py ~/Downloads --delete --keep newest

# Keep the oldest copy
python find_duplicates.py ~/Downloads --delete --keep oldest

# Keep the copy with the shortest path (ties broken lexicographically)
python find_duplicates.py ~/Downloads --delete --keep shortest-path

# Keep the copy with the largest allocated on-disk size (see below)
python find_duplicates.py ~/Downloads --delete --keep largest
```

The `--keep-oldest`, `--keep-newest`, `--keep-shortest-path` and
`--keep-largest` flags are shorthands for `--keep oldest`,
`--keep newest`, `--keep shortest-path` and `--keep largest`:

```bash
python find_duplicates.py ~/Downloads --delete --keep-oldest
python find_duplicates.py ~/Downloads --delete --keep-newest --trash
python find_duplicates.py ~/Downloads --delete --keep-shortest-path
python find_duplicates.py ~/Downloads --delete --keep-largest
```

`--keep-shortest-path` keeps the surviving copy whose path string is
shortest (character count), which usually means the copy closest to
the top of the tree; equal-length paths are broken lexicographically,
so the choice is deterministic. A copy that vanished or was replaced
by a directory/symlink since the scan can never be the keeper, so a
group never loses its last real copy.

`--keep-largest` needs an honest definition: exact duplicates have
**identical logical size by definition**, so "largest" cannot mean
logical size. It keeps the surviving copy with the largest
**allocated on-disk size** (`st_blocks × 512`) — the one size that
can really differ between copies, e.g. a sparse copy (holes, few
blocks allocated) vs a fully written one. Ties are the common case
(every copy usually allocates the same) and are broken
lexicographically by path, so the choice is deterministic. Where
`st_blocks` is unavailable (e.g. Windows) allocated size falls back
to the logical size, every copy ties, and the lexicographic
tie-break decides — the report's `kept:` reason says which happened
(`largest allocated size (102400 byte(s) on disk; logical size is
identical for exact duplicates, lexicographic tie-break)`). A copy
that vanished or was replaced by a directory/symlink since the scan
can never be the keeper, so a group never loses its last real copy.

- The four flags cannot be used together, and none can be combined
  with `--keep` or `--keep-exact-path` — usage errors (exit 2).
- All four flags require `--delete` (like `--trash` and
  `--dry-run`); without it they are a usage error (exit 2).
- They compose with `--exclude`, `--min-size`, `--max-size`,
  `--min-count`, `--hash-algo`, `--dry-run`, `--trash`,
  `--report-json-pretty`, `--report-csv-pretty`, `--report-tsv`, and
  `--delete-empty-dirs`.

#### Keep an exact path (`--keep-exact-path PATH`)

When you already know which copy is the real one, name it:

```bash
# Keep exactly this copy; delete the other copies of its group
python find_duplicates.py ~/Downloads --delete --keep-exact-path ~/Downloads/photo.jpg

# Repeatable: protect several paths (even in the same group)
python find_duplicates.py ~/Downloads --delete \
    --keep-exact-path ~/Downloads/photo.jpg \
    --keep-exact-path ~/Backup/photo.jpg

# Preview first
python find_duplicates.py ~/Downloads --delete --dry-run \
    --keep-exact-path ~/Downloads/photo.jpg
```

- In each duplicate group containing a protected path, that copy is
  the keeper and the unprotected copies are deleted/trashed. If a
  group contains several protected paths, **all of them are kept**.
  Paths are compared after resolving relative/`./`/`..` components
  and symlinked directories, so a different spelling of the same file
  still matches; the final component is literal, and a symlinked
  `--keep-exact-path` is refused — name the real copy, not an alias.
- **A group containing none of the protected paths is skipped
  entirely** — nothing in it is deleted — rather than guessing a
  different keeper that might be the copy you meant to protect
  elsewhere. Its rows are `skipped` in `--csv`/`--report-tsv`/
  `--report-csv-pretty`/`--report-html`, the summary prints
  `kept: none (... group skipped ...)`, and the JSON summary counts
  `skipped_groups`. A protected path is never deleted, and a
  protected copy that vanished or was replaced by a
  directory/symlink since the scan cannot be the keeper (its group
  is skipped unless another protected copy survives).
- `--keep-exact-path` requires `--delete` (use `--delete --dry-run`
  to preview) and cannot be combined with `--keep` or the other keep
  flags. Each protected path must exist and be a regular file when
  the run starts — a typo, directory, FIFO/device or symlink is a
  usage error (exit 2) before anything is scanned or deleted. A
  protected path that ends up in no duplicate group (not a
  duplicate, excluded, or outside the filters) protects nothing and
  is warned about. Report files (`--csv`, `--report-tsv`,
  `--report-html`, `--report-csv-pretty`) may not point at a
  protected file either.

Before anything is deleted, the report already says which copy would
survive and why: the text report adds a `kept:` line to every group,
and the `--json` report adds a `"kept"` field per group (the surviving
path) alongside `"kept_policy"` and `"kept_reason"`:

```
Group 1: 3 files, 917504 byte(s) each, ...
  /home/user/Downloads/photo.jpg
  /home/user/Downloads/photo (1).jpg
  /home/user/Downloads/backup/photo.jpg
  kept: /home/user/Downloads/photo.jpg (oldest by modification time (2026-11-02T09:14:31))
```

The `--delete` summary (text and `--json`) lists the same kept files
(`"kept_files"` in JSON), and `--dry-run` previews them before anything
is removed. Pass `--keep oldest`, `--keep newest`,
`--keep shortest-path` or `--keep largest` in report mode (without
`--delete`) to preview
a different policy's keepers — the report's `kept:` line then reads
e.g. `kept: /home/user/Downloads/photo.jpg (shortest path (32
characters, lexicographic tie-break))`, and the JSON group carries
`"kept_policy": "shortest-path"`.

There is no undo. Check the report first, back up anything important, and
only then run `--delete`.

Preview a delete before doing it with `--dry-run`: it prints exactly
what `--delete` would remove — which files, how many bytes would be
freed (or held in the trash with `--trash`), and, with
`--delete-empty-dirs`, which directories would be removed — without
deleting, trashing, or removing anything. `--json` prints the same
preview as a JSON object with `"dry_run": true`.

```bash
python find_duplicates.py ~/Downloads --delete --keep first --dry-run
python find_duplicates.py ~/Downloads --delete --keep first --dry-run --json
```

A copy that disappears between the scan and the delete run (deleted by
another process) no longer breaks the run: the keeper is re-chosen
among the copies that still exist, so the last surviving copy is never
deleted by mistake and `--keep newest` / `--keep oldest` no longer
crash on the missing file.

### Move to trash instead of deleting

Add `--trash` to send the removed copies to the system trash instead of
deleting them permanently, so a mistake can be undone from the trash:

```bash
python find_duplicates.py ~/Downloads --delete --keep first --trash
```

- If [`send2trash`](https://pypi.org/project/Send2Trash/) is installed it is
  used; otherwise the tool moves files into the freedesktop trash folder
  (`~/.local/share/Trash/files`, with a `.trashinfo` file so file managers
  can offer "Restore").
- Name collisions in the trash are resolved by renaming (`photo (2).jpg`).
- **A file that cannot be trashed is left in place and reported — it is
  never silently permanently deleted.**
- Moving files to the trash does **not** free disk space until the trash
  is emptied. The `--delete --trash` summary reports trashed bytes
  separately and never counts them as freed.
- `--trash` requires `--delete`; without `--delete` it is a usage error.

### Prune empty directories after deleting

Deleting the last file in a folder leaves an empty directory behind.
Add `--delete-empty-dirs` to remove those too, deepest first, so a
parent that only becomes empty once its subdirectories are gone is
removed as well:

```bash
python find_duplicates.py ~/Downloads --delete --keep first --delete-empty-dirs
```

```
Deleted 2 duplicate file(s), freed 200 byte(s) (kept: first). Removed 2 empty directorie(s).
```

- The scanned directory itself is never removed, even if it ends up
  empty, and non-empty directories are left alone. Directories that
  were already empty before the run are removed as well.
- A directory that cannot be removed (permission denied, or not empty
  after all) is warned about and skipped — never fatal.
- With `--json` the delete summary carries the count as
  `removed_empty_dirs`.
- `--delete-empty-dirs` requires `--delete`; without `--delete` it is a
  usage error.

## Exit codes

| Code | Meaning |
| ---- | ------- |
| 0 | No duplicates found (or a `--delete` run completed) |
| 1 | Duplicates found, or `--similar-name` groups found (report mode only) |
| 2 | Usage / input error (missing path, not a directory, bad `--min-size` / `--max-size` / `--min-count`, `--csv` / `--report-html` / `--report-csv-pretty` / `--report-tsv` path overwriting a scanned or `--keep-exact-path` file or not a regular file, `--report-csv-pretty` / `--report-tsv` to stdout with `--json` (or with each other), `--similar-name` with `--same-name`, conflicting `--keep` / `--keep-oldest` / `--keep-newest` / `--keep-shortest-path` / `--keep-largest` / `--keep-exact-path`, a `--keep-exact-path` that is missing, a symlink, or not a regular file) |

## Honest limits

- **Content only, not meaning.** Two files with identical bytes are
  duplicates; two photos that look the same but differ by one byte are not.
  There is no fuzzy, perceptual, or image-similarity matching.
  `--similar-name` is name-only and report-only: it flags likely
  copies for you to check, and never deletes anything by itself.
- **Trash is the safe default for removal.** `--delete --trash` moves
  removed copies to the system trash instead of deleting them permanently
  (send2trash when installed, otherwise `~/.local/share/Trash`). Plain
  `--delete` still removes files permanently with `unlink()` — run the
  report first.
- **Hard links are not duplicates.** Two names for the same inode are the
  same file, not two copies, so they are never grouped together (and
  removing one would free no space).
- **Empty files count as duplicates.** All zero-byte files have the same
  (empty) content, so they are grouped together. Use `--min-size 1` to skip
  them.
- **Symlinks are skipped.** Symlinked files and directories are not followed
  or reported, so a symlink is never treated as a second copy and a symlink
  loop cannot hang the scan.
- **Non-regular files are skipped.** FIFOs, Unix sockets, and device nodes
  are not hashed or reported — opening a FIFO for reading blocks until a
  writer appears, so scanning one used to hang the whole run. The report
  counts them as skipped non-regular files.
- **Same name, different content is not a duplicate.** Only byte-identical
  files are grouped; a file that was edited after being copied is a
  different file to this tool.
- **Unreadable files are skipped with a warning**, not hashed and not
  reported. A duplicate you cannot read will not show up.
- **An unreadable scan root is an error.** If the directory itself
  cannot be listed (e.g. permission denied), the run exits 2 with an
  error instead of reporting "No duplicate files found." for a tree
  that was never looked at.
- **Timestamps decide `--keep newest/oldest`.** If two copies have identical
  modification times, the tie is broken by the order Python's `max`/`min`
  encounters them (first in path order wins); do not rely on it for exact
  ties. `--keep shortest-path` compares path-string lengths (not directory
  depth) and breaks ties lexicographically, so it is fully deterministic.
  `--keep largest` compares allocated on-disk size (`st_blocks × 512`),
  not logical size (identical within a group); equal allocation — the
  usual case — also breaks lexicographically. Allocated size depends on
  the filesystem (sparse files, compression, copy-on-write), so it says
  how the copy is stored, not that its content is "more complete" —
  the content is byte-identical either way.
- **A copy replaced after the scan is left alone.** If a duplicate's path
  has become a symlink, directory, FIFO or other non-regular file by the
  time `--delete` runs, it is warned about and skipped — never unlinked,
  trashed, or counted as freed space — and it can never be chosen as the
  keeper either. The keeper is also re-checked before every removal:
  if it vanishes or is replaced while an earlier extra is being
  removed, removal stops for that group so the last copies survive.
- **Not a backup tool.** It finds duplicates; it does not verify that the
  surviving copy is the "right" one, check file integrity beyond the hash,
  or protect against deleting the only copy if the keeper is later removed.
