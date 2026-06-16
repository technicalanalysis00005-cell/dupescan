# dupescan

> Fast file deduplication scanner and cleaner for the command line.

`dupescan` walks a directory tree, hashes every file (skipping files
smaller than a threshold), groups identical-content files together,
and tells you exactly how much disk space you could reclaim. With a
flag it can also **hardlink** or **symlink** the duplicates for you.

It uses only the Python standard library, has zero external
dependencies, and runs on Linux, macOS, and Windows.

```
$ dupescan ~/Photos --min-size 1MiB
dupescan v1.0.0 - scanning /home/maruga/Photos

   # Group     Size   Copies      Wasted  Hash
  ----------------------------------------------
   1     1   12.4 MiB       3    24.8 MiB  9f1c4ab2e7d10a83
      keep  /home/maruga/Photos/2024/IMG_0001.heic
      drop  /home/maruga/Photos/2024-backup/IMG_0001.heic
      drop  /home/maruga/Photos/export/IMG_0001.heic
   2     2    8.1 MiB       2    8.1 MiB  3b9a2c1d4e5f6071
      keep  /home/maruga/Photos/vacation/sunset.jpg
      drop  /home/maruga/Photos/old/sunset.jpg
   ...

Summary: 14 groups, 32 files, 187.4 MiB reclaimable
```

## Why another dedup tool?

| Feature | dupescan | rdfind | fdupes | jdupes |
|---|---|---|---|---|
| Zero dependencies | yes | no (C build) | no (C build) | no (C build) |
| JSON output | yes | no | no | no |
| Built-in symlink mode | yes | no | no | no |
| Built-in hardlink mode | yes | partial | yes | yes |
| Color terminal output | yes | no | no | no |
| Exclude globs | yes | yes | yes | yes |
| Pure Python (easy to hack) | yes | no | no | no |

## Installation

```bash
# Option 1: copy the script
curl -L https://raw.githubusercontent.com/technicalanalysis00005-cell/dupescan/main/dupescan.py \
     -o ~/.local/bin/dupescan
chmod +x ~/.local/bin/dupescan

# Option 2: clone and run
git clone https://github.com/technicalanalysis00005-cell/dupescan
cd dupescan
python3 dupescan.py /path/to/scan
```

Requires Python 3.7 or newer. No `pip install` needed.

## Usage

```
dupescan PATH [options]

positional:
  PATH                       root directory to scan

options:
  -m, --min-size N           skip files smaller than N bytes (default: 1)
  -e, --exclude PATTERN      glob pattern to exclude (repeatable)
      --json                 emit machine-readable JSON
      --no-progress          disable the hashing progress bar
      --follow-symlinks      follow symlinks while walking
      --hardlink             replace duplicates with hardlinks to a keeper
      --symlink              replace duplicates with relative symlinks
      --delete               delete duplicate files (DANGEROUS)
      --dry-run              show what would happen without changing anything
  -V, --version              show version and exit
```

### Examples

**Find duplicates and just look:**

```bash
dupescan ~/Documents
```

**Skip tiny files and noisy patterns:**

```bash
dupescan ~/code --min-size 4096 --exclude "*.log" --exclude "node_modules"
```

**Pipe to JSON for further processing:**

```bash
dupescan ~/Photos --json | jq '.wasted_bytes'
dupescan ~/Photos --json | jq '.groups[0].files'
```

**Preview a hardlink cleanup:**

```bash
dupescan ~/Photos --hardlink --dry-run
```

**Actually hardlink the duplicates (safe — reclaims space without data loss):**

```bash
dupescan ~/Photos --hardlink
```

**Replace duplicates with symlinks (preserves the tree shape but tiny on disk):**

```bash
dupescan ~/archive --symlink
```

## How it works

1. **Walk** the directory tree, skipping entries that fail `stat()`,
   are not regular files, or are smaller than `--min-size`. By default
   `.git`, `__pycache__`, and `.DS_Store` are excluded. Add more with
   `--exclude` (glob patterns, applied to every directory entry name).
2. **Group by size.** Files with a unique size cannot be duplicates
   of anything, so they are skipped from the hashing pass — this is
   what makes the scanner fast on large trees.
3. **SHA-256** every remaining file in 64 KiB chunks.
4. **Group by hash.** Anything that ends up in a group of one is
   unique; groups of two or more are reported as duplicates.
5. **Pick a keeper** (lexicographically smallest path) and show the
   rest as `drop` candidates.

When `--hardlink`, `--symlink`, or `--delete` is set, the tool acts
on every `drop` file. `--dry-run` is strongly recommended for the
first run on a tree you care about.

### Reclaim modes

- **`--hardlink`** — the duplicate inode is removed and a hardlink
  pointing at the keeper's inode is created in its place. Data is
  preserved as long as the keeper exists. **Recommended** for media
  libraries and backups. Works only on the same filesystem.
- **`--symlink`** — the duplicate is replaced with a relative
  symlink to the keeper. Cross-filesystem safe. Be aware that some
  tools do not follow symlinks transparently.
- **`--delete`** — the duplicate is removed permanently. Refuses to
  run unless `--dry-run` is set, as a safety belt.

## Output

### Human (default)

A colorized table of every duplicate group, the keeper path, the
drop paths, and a summary line. Colors are auto-disabled when stdout
is not a TTY (e.g. when piped).

### JSON

```json
{
  "root": "/home/maruga/Photos",
  "files_scanned": 4218,
  "groups": [
    {
      "hash": "9f1c4ab2e7d10a83...",
      "size": 13002342,
      "wasted": 26004684,
      "files": [
        "/home/maruga/Photos/2024/IMG_0001.heic",
        "/home/maruga/Photos/2024-backup/IMG_0001.heic",
        "/home/maruga/Photos/export/IMG_0001.heic"
      ]
    }
  ],
  "wasted_bytes": 196478213
}
```

## Performance

- Time-bound, not I/O-bound, on modern SSDs. The hashing pass is
  single-threaded; on a 2020-era laptop you can expect roughly
  300–500 MiB/s of SHA-256 throughput.
- The size pre-filter is the single biggest win. A 100k-file tree
  where only 2k files share sizes with another file will hash only
  those 4k candidates instead of all 100k.
- Memory usage stays modest: only file paths and sizes are held in
  RAM, file contents are streamed.

## Limitations

- Single-threaded hashing. A future version could shard the work
  across processes, but the current design trades peak speed for
  zero dependencies and a tiny memory footprint.
- Does not detect near-duplicates (similar images, slightly modified
  documents). For those, see `fdupes --recurse --sameline` or
  perceptual hashers.
- Hardlinks require the duplicates and the keeper to live on the
  same filesystem; `dupescan` does not auto-detect mount boundaries.

## Testing

```bash
# Build a fake tree with known duplicates
mkdir -p /tmp/dupescan-test/{a,b,c}
echo "hello dupescan" > /tmp/dupescan-test/a/file.txt
echo "hello dupescan" > /tmp/dupescan-test/b/file.txt
echo "unique content"   > /tmp/dupescan-test/c/unique.txt

# Should find exactly one duplicate group
python3 dupescan.py /tmp/dupescan-test

# Cleanup
rm -rf /tmp/dupescan-test
```

## License

MIT - see [LICENSE](LICENSE).
