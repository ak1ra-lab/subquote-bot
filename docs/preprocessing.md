# Preprocessing

## Requirements and usage

`preprocess` extracts a voice or audio clip for each valid subtitle cue and
populates a SQLite-backed catalog directory (`catalog.sqlite3` and sharded clip
files under `clips/`). It accepts one or more `.srt`, `.ass`, or `.lrc` files
or directories (searched recursively), or a declarative `--manifest` file, and
you can run it repeatedly against the same `--output` directory to append new
series or update existing episodes. FFmpeg must be on `PATH`; voice mode needs
`libopus` and audio mode needs `libmp3lame`.

Preprocessing is fully offline: it never sends Telegram messages, and generated
catalogs contain only quote and media settings (no tokens, upload chat IDs, or
URL prefixes). Use the catalog directly with `BOT_TOKEN` or `--token` for a
single bot, or reference it from a multi-bot service configuration.

```bash
# Auto-match media beside each subtitle (files or directories, recursively)
uv run subquote-bot preprocess \
  --subtitles series_a/ \
  --output config/anime

# Append another series to the same catalog using 4 parallel FFmpeg workers
uv run subquote-bot preprocess \
  --subtitles series_b/*.ass \
  --work "Series B" \
  --workers 4 \
  --output config/anime

# Use one explicit media file and output .mp3 audio cards
uv run subquote-bot preprocess \
  --subtitles episode01.ass \
  --media episode01.mkv \
  --audio-mode audio \
  --output config/episode01

# Rebuild declaratively from a manifest and remove dropped sources
uv run subquote-bot preprocess \
  --manifest manifest.toml \
  --prune

uv run subquote-bot --config config/anime/catalog.sqlite3 --check
```

The command logs progress every 50 clips and prints `Wrote <catalog.sqlite3>`
when finished. Each subtitle file is committed in its own SQLite transaction,
so large multi-series runs can be resumed cleanly after an interruption. If the
first run on a new directory fails before committing any source, the newly
created directory is removed so no partial output is left behind.

## How clips and catalog data are stored

Generated directories use a content-addressed layout:

```text
config/anime/
├── catalog.sqlite3             # sources, quotes, and FTS5 trigram search index
└── clips/
    ├── 00/
    │   └── 00a1b2c3...ogg
    └── ...
```

- Clips are encoded deterministically (`ffmpeg -bitexact`), hashed with
  SHA-256, and stored under `clips/<hash[:2]>/<hash>.<ext>` (256 buckets).
  Identical clips are automatically deduplicated on disk and never overwritten
  by sequential numbering shifts.
- Each quote row in `catalog.sqlite3` stores its text, source metadata,
  timestamp range, relative clip path, SHA-256 digest, and audio mode. A single
  catalog can freely mix voice clips, MP3 audio clips, and text-only episodes.
- `catalog.sqlite3` can be passed directly to `--config` (with `BOT_TOKEN` or
  `--token` for a single bot) or referenced directly from `[bots.<name>]` in
  `bots.toml`. If you need custom single-bot settings (`page_size`,
  `url_prefix`, `show_source_*`), add a small `config.toml` / `config.json`
  with `quotes_db = "catalog.sqlite3"`—or set those overrides directly on the
  bot entry in `bots.toml`.

Each generated entry carries source metadata:

- `work` and `episode`: normalized from the matched media filename with
  [Guessit](https://github.com/guessit-io/guessit), falling back to the
  subtitle filename. Use `--work NAME` to override the detected work title.
- `timestamp`: the cue start time, formatted as `HH:MM:SS`.

Generated metadata is shown in inline search results by default, while final
sent text and captions omit it by default. Set `show_source_in_message = true`
in `bots.toml` (or an optional catalog config file) to append the attribution
below the quote as one compact italic HTML line separated by ` · `, and set
`show_source_in_inline = false` to hide it from inline results. The plain text
is always used for search:

```text
Le café est ouvert.

Show · S01E02 · 00:01:20
```

Telegram does not support arbitrary font sizes, so the bot uses HTML parse mode
and wraps only the optional attribution line in `<i>` tags. The text and
metadata share the Telegram caption or text limit, so preprocessing fails if
the formatted result is too long.

Cues with invalid time ranges, such as a zero duration, inverted start/end, or
negative start, are skipped with a warning. If every cue is invalid, no output
is created.

## Declarative manifests and ASS style inspection

Different fansub groups use different ASS style names for main dialogue (for
example `Default`, `*Default`, or `Text - CN`), while OP/ED karaoke styles can
have thousands of cues. Use `subquote-bot styles` to summarize all ASS dialogue
styles across files or directories before writing filters:

```bash
uv run subquote-bot styles subs/
```

To make multi-series catalogs reproducible and easy to rebuild, describe your
sources in a TOML, YAML, or JSON manifest and pass it to `preprocess --manifest`:

```toml
# Optional defaults shared by all [[sources]] entries
output = "config/anime"
include_styles = ["Default"]
# audio_mode = "voice"
# audio_track = 0

[[sources]]
subtitles = "subs/series-a"
# inherits include_styles = ["Default"]

[[sources]]
subtitles = "subs/series-b"
include_styles = ["Text - CN", "Text - CN - UP"]
work = "Series B"

[[sources]]
subtitles = ["subs/series-c/ep01.ass", "subs/series-c/ep02.ass"]
include_styles = [] # override top-level default to keep all styles
```

Relative `output`, `subtitles`, and `media` paths resolve against the
manifest's directory. CLI `--output` overrides `output` from the manifest, and
`--prune` removes any sources already in `catalog.sqlite3` that are no longer
present in the current run.

`~` and `~user` paths are expanded in manifests (`output`, `subtitles`, and
`media`, as strings or lists) and in CLI path arguments such as `--manifest`,
`--output`, `--subtitles`, and `--media`. Relative manifest paths still resolve
against the manifest's directory and relative CLI paths against the current
working directory; environment variables like `$VAR` are not expanded. Missing
path errors show the expanded path that was checked.

## Incremental updates and re-running

`catalog.sqlite3` tracks each ingested subtitle file by its Unicode-normalized
filename (`subtitle_name`) together with its subtitle SHA-256, a fast media
fingerprint, and preprocessing options:

- **Unchanged subtitles**: skipped immediately with zero FFmpeg calls, even if
  the subtitle file was moved to a different parent directory.
- **Edited subtitle text, style filters, or `--work`** (same media, track, and
  audio mode): existing clips with unchanged `(start, end)` timestamps are
  reused directly without re-running FFmpeg, and the source's quotes are
  atomically replaced.
- **New episodes or new series**: appended to `catalog.sqlite3` without
  touching existing entries. Because the database uses WAL mode, a running bot
  picks up newly committed quotes automatically without restarting.
- **`--prune`**: removes existing catalog sources not included in the current
  run (useful when rebuilding declaratively with `--manifest`).
- **`--force`**: bypasses fingerprint checks and re-extracts clips.
- **`--workers N`**: extracts clips in parallel across `N` FFmpeg workers.

## Managing large catalogs

Use `subquote-bot catalog` to inspect or clean up a SQLite catalog. `--catalog`
accepts the catalog directory, its `config.json`, or `catalog.sqlite3` directly:

```bash
# Show per-work source, quote, and audio counts
uv run subquote-bot catalog stats --catalog config/anime

# List each imported subtitle with counts and metadata to verify an import
uv run subquote-bot catalog sources --catalog config/anime
uv run subquote-bot catalog sources --catalog config/anime --work "Show A"

# Verify database integrity, FTS index, counts, and local clip files/digests
uv run subquote-bot catalog verify --catalog config/anime

# Export everything or one work/source as JSON or a readable plain-text report
uv run subquote-bot catalog export --catalog config/anime --format txt --output anime.txt
uv run subquote-bot catalog export --catalog config/anime --work "Show A" --output show-a.json
uv run subquote-bot catalog export --catalog config/anime --format jsonl --output quotes.jsonl
uv run subquote-bot catalog export --catalog config/anime --source "ep01.ass" --format txt

# Remove one work (or pass --source "<subtitle_filename>" for one subtitle)
uv run subquote-bot catalog remove --catalog config/anime --work "Old Show"

# Preview and delete unreferenced clips, then compact FTS5 + SQLite
uv run subquote-bot catalog gc --catalog config/anime --dry-run
uv run subquote-bot catalog gc --catalog config/anime --vacuum
```

`catalog sources` prints one line per imported subtitle (work, episode, media
name, audio mode, quote/audio counts, and update time), which is the quickest
way to confirm what was imported without opening SQLite directly.

`catalog verify` checks SQLite and FTS5 integrity, source `quote_count`
consistency, orphan quotes, missing local clip files, and clip SHA-256 digest
mismatches; remote URLs are skipped. It prints every issue and exits with status
1 when verification fails.

`catalog export` writes to stdout by default. If `--format` is omitted, the
format is inferred from `--output` (`.json`, `.jsonl`/`.ndjson`, or `.txt`), defaulting to plain text
for stdout. JSON exports include `schema_version`, `totals`, source metadata,
and every quote field (including timestamps and audio paths). JSONL exports one
`{"source": ..., "quote": ...}` object per line for streaming or scripted
processing. Plain-text exports include totals, `=== Work: ... ===` and
`Source: ...` headers with source metadata, numbered quote lines with
episode/timestamp prefixes, and audio paths. Exports are intended for
inspection, backups, or scripting rather than round-tripping; use
`preprocess --manifest` for reproducible rebuilds.

Replacing or removing a source does not immediately delete files under `clips/`
so shared hashes and live bots are never disrupted; run `catalog gc` whenever
you want to reclaim disk space from orphan clips.

## Matching media files

When `--media` is omitted, each subtitle is matched against video and audio
files in its own directory using the same rules as a player:

1. Exact stem match (after Unicode normalization and case folding).
2. Stem after stripping trailing dot-separated suffixes, such as
   `Show.E03.chs` matching `Show.E03.mkv`.
3. Shared prefix, such as `Anime - 01 [1080p]` matching
   `Anime - 01 [1080p]_chs.lrc`.
4. Reverse prefix after stripping known language suffixes such as
   `.zh-Hans.forced` or `.chs`, such as `Show.E03.chs.srt` matching
   `Show.E03.1080p.BluRay.mkv`.

If no media file matches, a warning is logged and the subtitle falls back to
text-only quotes. If multiple media files match ambiguously, preprocessing
fails and asks you to specify `--media`.

Pass `--media` as a directory or a list of files to require matches, for example
when subtitles and media live in separate directories. Missing paths, unmatched
subtitles, or ambiguous matches are errors when `--media` is explicit. A single
subtitle with a single media file pairs directly.

Use `--include-style` / `--exclude-style` (case-insensitive globs, matching the
catalog's `include_styles` / `exclude_styles` settings) to keep or skip ASS
styles before extraction.

## Audio mode and track selection

- `--audio-mode voice` (default): mono 48 kHz Opus in `.ogg`, sent as a Telegram
  voice message.
- `--audio-mode audio`: MP3 in `.mp3`, sent as an audio player card.
- `--audio-track N`: select an audio track by zero-based index; the default is
  `0`, and `--audio-track 1` selects the second track.

## Local uploads or public URLs

Generated catalog entries always use relative paths such as
`clips/ab/<sha256>.ogg` relative to `catalog.sqlite3`, so the whole output
directory is portable and can be moved, `rsync`'d, or mounted into a container.
Text-only runs still populate `catalog.sqlite3` without creating a `clips/`
directory.

Local clips need an upload chat at runtime. Pass it when starting a single bot
via `--upload-chat-id` or `UPLOAD_CHAT_ID` (precedence: `--upload-chat-id` >
`UPLOAD_CHAT_ID` > catalog `upload_chat_id`), or set `upload_chat_id` on the
bot entry in a multi-bot `bots.toml`. Startup does not upload clips upfront;
each local clip is uploaded lazily the first time an inline query returns it
and its Telegram `file_id` is cached in `subquote-bot.sqlite3`. See
[Local uploads](configuration.md#local-uploads) for chat recommendations and
cache details.

```bash
export BOT_TOKEN='replace-me'
uv run subquote-bot --config config/anime/catalog.sqlite3 --upload-chat-id -1001234567890
```

To host clips yourself later, set `url_prefix = "https://media.example.org/anime/"`
on the bot entry in `bots.toml` (or in a small catalog config referencing
`quotes_db = "catalog.sqlite3"`). Entries such as `clips/ab/<sha256>.ogg` then
resolve to `https://media.example.org/anime/clips/ab/<sha256>.ogg`
(content-addressed and immutable for CDN caching). Publish `clips/` under that
URL and keep `catalog.sqlite3` local.
