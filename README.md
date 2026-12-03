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

Group 1: 3 files, 917504 bytes each (1835008 bytes wasted)
  /home/user/Downloads/photo.jpg
  /home/user/Downloads/photo (1).jpg
  /home/user/Downloads/backup/photo.jpg

Group 2: 2 files, 0 bytes each (0 bytes wasted)
  /home/user/Downloads/empty1.txt
  /home/user/Downloads/empty2.txt
```

Ignore small files, or get machine-readable output:

```bash
python find_duplicates.py ~/Downloads --min-size 1024
python find_duplicates.py ~/Downloads --json
```

### Deleting duplicates

**Report-only by default.** Deletion happens only when you pass `--delete`
explicitly, and you must also choose which copy survives with `--keep`:

```bash
# Keep the alphabetically-first path in each group, delete the rest
python find_duplicates.py ~/Downloads --delete --keep first

# Keep the most recently modified copy
python find_duplicates.py ~/Downloads --delete --keep newest

# Keep the oldest copy
python find_duplicates.py ~/Downloads --delete --keep oldest
```

There is no undo. Check the report first, back up anything important, and
only then run `--delete`.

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
- `--trash` requires `--delete`; without `--delete` it is a usage error.

## Exit codes

| Code | Meaning |
| ---- | ------- |
| 0 | No duplicates found (or a `--delete` run completed) |
| 1 | Duplicates found (report mode only) |
| 2 | Usage / input error (missing path, not a directory, bad `--min-size`) |

## Honest limits

- **Content only, not meaning.** Two files with identical bytes are
  duplicates; two photos that look the same but differ by one byte are not.
  There is no fuzzy, perceptual, or image-similarity matching.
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
- **Same name, different content is not a duplicate.** Only byte-identical
  files are grouped; a file that was edited after being copied is a
  different file to this tool.
- **Unreadable files are skipped with a warning**, not hashed and not
  reported. A duplicate you cannot read will not show up.
- **Timestamps decide `--keep newest/oldest`.** If two copies have identical
  modification times, the tie is broken by the order Python's `max`/`min`
  encounters them (first in path order wins); do not rely on it for exact
  ties.
- **Not a backup tool.** It finds duplicates; it does not verify that the
  surviving copy is the "right" one, check file integrity beyond the hash,
  or protect against deleting the only copy if the keeper is later removed.
