# Preprocessing

## Requirements and usage

`preprocess` extracts a voice or audio clip for each valid subtitle cue and
populates a SQLite-backed catalog directory (`catalog.sqlite3` and sharded clip
files under `clips/`). It accepts one or more `.srt`, `.ass`, or `.lrc` files
or directories (searched recursively), or a declarative `--manifest` file, and
you can run it repeatedly against the same `--output` directory to append new
series or update existing episodes. Manifests can also ingest plain text quote
files (`quote_files`) as text-only SQLite sources without timestamps or audio.
FFmpeg must be on `PATH` when extracting clips; voice mode needs `libopus` and
audio mode needs `libmp3lame`.

Preprocessing is fully offline: it never sends Telegram messages, and generated
catalogs contain only quote and media settings (no tokens, upload chat IDs, or
URL prefixes). Reference a generated `catalog.sqlite3` from a bot entry in a
service configuration (`catalog = "config/anime/catalog.sqlite3"` plus `token`
or `token_env`); see [Configuration](configuration.md#service-configuration).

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

# Keep only simplified Chinese subtitles from a mixed-language directory
uv run subquote-bot preprocess \
  --subtitles series_a/ \
  --include-language chs \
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
```

```toml
# bots.toml
[bots.anime]
catalog = "config/anime/catalog.sqlite3"
token_env = "ANIME_BOT_TOKEN"
```

```bash
uv run subquote-bot --config bots.toml --check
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
- `catalog.sqlite3` is referenced directly from a `[bots.<name>]` entry in a
  service configuration (`catalog = "config/anime/catalog.sqlite3"`). Custom
  runtime settings (`page_size`, `url_prefix`, `show_source_*`,
  `upload_chat_id`, `admin_ids`) are set on the bot entry or service top level;
  no wrapper config file is needed.

Each generated entry carries source metadata:

- `work` and `episode`: normalized from the matched media filename with
  [Guessit](https://github.com/guessit-io/guessit), falling back to the
  subtitle filename. Use `--work NAME` to override the detected work title.
- `timestamp`: the cue start time, formatted as `HH:MM:SS`.

Generated metadata is shown in inline search results by default, while final
sent text and captions omit it by default. Set `show_source_in_message = true`
on the bot entry or service top level to append the attribution below the
quote as one compact italic HTML line separated by ` · `, and set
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

Each `[[sources]]` entry must specify exactly one of `subtitles` or
`quote_files`:

- `subtitles`: subtitle/lyric file(s) or a directory recursively scanned for
  `.srt`, `.ass`, and `.lrc`, optionally paired with `media` for audio clips.
- `quote_files`: plain text file(s) or a directory recursively scanned for
  `.txt`, one quote per non-empty line, using the same UTF-8/BOM, whitespace
  trimming, blank-line skipping, and 4096-character limits as catalog
  `quote_files`. Each text file becomes its own text-only source; `work` is
  applied to its quotes, while timestamps, audio, `media`, subtitle encoding,
  ASS style filters, language filters, path filters, and audio track/mode
  options cannot be used with `quote_files`.

```toml
[[sources]]
quote_files = "quotes/" # recursively scan .txt files
work = "Plain Quotes"
```

Relative `output`, `subtitles`, `quote_files`, and `media` paths resolve against
the manifest's directory. CLI `--output` overrides `output` from the manifest,
and `--prune` removes any sources already in `catalog.sqlite3` that are no
longer present in the current run. Direct `preprocess --subtitles` remains for
subtitle inputs; use a manifest for plain text sources.

`~` and `~user` paths are expanded in manifests (`output`, `subtitles`,
`quote_files`, and `media`, as strings or lists) and in CLI path arguments such as `--manifest`,
`--output`, `--subtitles`, and `--media`. Relative manifest paths still resolve
against the manifest's directory and relative CLI paths against the current
working directory; environment variables like `$VAR` are not expanded. Missing
path errors show the expanded path that was checked.

### Subtitle path filtering

Language filtering cannot separate main-episode subtitles from same-language
extras such as previews, bonuses, or music videos. Use top-level or per-source
path filters to keep or exclude candidate subtitle files by their visible
relative path without hard-coding any show, group, or directory name:

- `include_paths`: keep only subtitle files matching at least one glob pattern.
  An empty list disables the include restriction.
- `exclude_paths`: drop subtitle files matching any glob pattern. Exclusions
  take priority over inclusions.

Source fields inherit top-level values when omitted or `null`; setting a source
field to `[]` explicitly clears a top-level `include_paths` or `exclude_paths`
filter. When both lists are empty, no path filtering is applied and behavior is
unchanged.

Matching rules:

- A directory `subtitles` input produces a POSIX relative path against that
  input directory (`/` separators), for example
  `Web Preview/ep01.chs.ass` or `Bonus/extra.chs.ass`. An explicit file input
  uses only its basename, and basename is always available for matching.
- Patterns without `/` match the basename in any subdirectory (`*.lrc`,
  `*Preview*`). Patterns containing `/` match the full relative path
  (`Web Preview/*`, `Bonus/*`, `Preview*/**`).
- `*` matches any characters within one path segment, `?` matches one
  character in a segment, and `[abc]` / `[a-z]` matches a character class
  (`[!abc]` / `[^abc]` for negation). `**` matches zero or more path segments:
  `**/Bonus/**` matches both `Bonus/a.ass` and `X/Bonus/a.ass`, and
  `Preview*/**` matches preview directory contents at any depth.
- Paths and patterns are normalized with Unicode NFC and matching is
  case-sensitive, following the actual file path. Matching uses the visible
  path produced by expansion, not the resolved real path, so symlink paths are
  matched as written.

Path filtering runs after recursive path expansion and before language
filtering/content detection, media matching, duplicate subtitle-filename
checks, subtitle reads, cue extraction, and hashing. Files excluded by path are
not read for language detection and do not participate in duplicate-name
conflicts; media files are never path-filtered. If path and language filtering
together leave a source with no subtitle files, preprocessing fails with a
clear error including the work/source context, path and language filter
settings, detection strategy, and original `subtitles` input.

```toml
# Generic manifest for a whole directory containing main and extra content
output = "~/config/anime"
include_languages = ["zh-Hans"]
exclude_paths = ["Preview*/**", "Web Preview/*", "Bonus/*", "MV/*", "SP/*"]

[[sources]]
subtitles = "~/media/anime/show-a"
work = "Show A"

[[sources]]
subtitles = "~/media/anime/show-b"
include_paths = ["Season01/*"] # whitelist main paths
exclude_paths = [] # clear top-level excludes for this source
```

The CLI equivalents are repeatable/multi-value `--include-path` and
`--exclude-path` options; they follow the same semantics as manifest fields and
cannot be combined with `--manifest`:

```bash
uv run subquote-bot preprocess \
  --subtitles ~/media/anime/show-a \
  --include-language zh-Hans \
  --exclude-path "Preview*/**" "Bonus/*" "MV/*" \
  --output ~/config/anime
```

### Subtitle language filtering

When a directory mixes several language versions (for example
`episode.chs.ass` and `episode.cht.ass`), manifest options and matching CLI
flags let you filter files by language without listing each subtitle file.
Both top-level and per-source settings are supported:

- `include_languages`: keep only files that match at least one listed language.
  An empty list disables the include restriction.
- `exclude_languages`: drop files that match any listed language. Exclusions
  take priority over inclusions.
- `language_detection`: `"auto"` (default), `"filename"`, or `"content"`.

Source fields inherit top-level values when omitted or `null`; setting a source
field to `[]` explicitly clears top-level `include_languages` or
`exclude_languages` to “no filter”. `language_detection` only accepts the three
enum values (no empty-list form), and a source-level value overrides the
top-level value.

```toml
# Generic manifest for directories containing mixed-language subtitle files
output = "~/config/anime"
include_languages = ["zh-Hans"]

[[sources]]
subtitles = "~/media/anime/show-a" # recursively expanded, filtered by language
work = "Show A"

[[sources]]
subtitles = "~/media/anime/show-b"
include_languages = ["chs", "jpn"] # aliases are normalized
exclude_languages = ["eng"] # exclusion wins over inclusion

[[sources]]
subtitles = "~/media/anime/show-c"
include_languages = [] # clear the top-level filter for this source
```

Language labels are matched case-insensitively after Unicode NFC normalization
as separated tokens, never as arbitrary substrings, so title words are not
mistaken for language tags. Labels may come from the filename stem (suffixes
or variants such as `.chs.ass`, `name-chs.ass`, `chs_annotated.ass`,
`chs_min_caption.ass`, `.jpn.lrc`, `.chi.2.ass`) or parent directory names
(such as `chs/`, `BD_chs/`, `TV_cht/`). Compound labels (`chs&jap`, `jpsc`,
`chs_cht`) describe a set of languages: inclusions match any member and
exclusions remove files containing any excluded language.

| Language | Common labels and aliases |
| --- | --- |
| Chinese, Simplified | `chs`, `sc`, `zhs`, `zh-Hans`, `zh_cn`, `zh-cn`, `zh-sg`, `gb`, `cn` |
| Chinese, Traditional | `cht`, `tc`, `zht`, `zh-Hant`, `zh_tw`, `zh-tw`, `zh-hk`, `big5`, `tw` |
| Chinese, generic | `zh`, `chi`, `zho` |
| Japanese | `ja`, `jp`, `jpn`, `jap` |
| Korean | `ko`, `kor`, `kr` |
| English | `en`, `eng`, `en-us`, `en-gb` |
| French / German / Spanish | `fr`/`fra`/`fre`, `de`/`deu`/`ger`, `es`/`spa` |
| Russian / Arabic | `ru`/`rus`, `ar`/`ara` |
| Portuguese / Italian | `pt`/`por`, `it`/`ita` |

The three detection strategies work as follows:

- `"filename"` uses only filename and parent-directory labels and does not read
  subtitle contents.
- `"content"` ignores filename/path labels and inspects the decoded visible text
  of `.srt`, `.ass`, and `.lrc` files using Unicode script statistics (Han,
  Hiragana/Katakana, Hangul, Latin, Cyrillic, Arabic, and so on). Subtitle
  encoding (UTF-8, GBK, Big5, etc.) is never used as a language signal. A file
  may report multiple languages (for example bilingual Chinese/English) and
  results are deterministic. Very short or punctuation-only text is treated as
  not detected.
- `"auto"` (default) prefers filename/path labels and falls back to content
  detection only when no labels are found.

Content detection can reliably distinguish common language families, including
Chinese (`zh`), Japanese with kana (`ja`), Korean (`ko`), English/Latin (`en`),
Russian Cyrillic (`ru`), and Arabic (`ar`). It deliberately does **not** guess
between simplified and traditional Chinese, so content-derived Chinese is
reported as generic `zh`; simplified/traditional distinctions mainly rely on
filename or directory labels. Generic `zh` is compatible with `zh-Hans` and
`zh-Hant` filters, so an unlabeled Chinese file matching on content can satisfy
`include_languages = ["zh-Hans"]` instead of silently never matching.
All-kanji Japanese text without enough kana may be classified as Chinese.

Files with no recognizable language behave explicitly: they are kept when no
`include_languages` filter is active (unless they match an exclusion), and they
are kept with only `exclude_languages` configured when they do not match an
excluded label. With a non-empty `include_languages` filter, a file that cannot
be identified by the selected strategy does not match and is excluded.

Language filtering runs after path filtering and before media matching,
duplicate subtitle-filename checks, subtitle reads, cue extraction, and
hashing. Filtered-out subtitles are never parsed; media files are never
language-filtered. If a source has no subtitle files left after filtering,
preprocessing fails with a clear error containing the work/source context,
language filters, detection strategy, and original subtitles input.

The CLI equivalents are repeatable/multi-value `--include-language` and
`--exclude-language` options plus `--language-detection`; they follow the same
semantics as manifest fields and cannot be combined with `--manifest`.

## Incremental updates and re-running

`catalog.sqlite3` tracks each ingested source file by its Unicode-normalized
filename (`subtitle_name` also stores text filenames) together with its file
SHA-256, a fast media fingerprint, and preprocessing options:

- **Unchanged subtitles**: skipped immediately with zero FFmpeg calls, even if
  the subtitle file was moved to a different parent directory.
- **Edited subtitle text, style filters, path filters, language filters, or
  `--work`** (same media, track, and audio mode): existing clips with unchanged
  `(start, end)` timestamps are reused directly without re-running FFmpeg, and
  the source's quotes are atomically replaced. `include_paths`, `exclude_paths`,
  `include_languages`, `exclude_languages`, and `language_detection` are part
  of the stored parameter hash.
- **New episodes or new series**: appended to `catalog.sqlite3` without
  touching existing entries. Because the database uses WAL mode, a running bot
  picks up newly committed quotes automatically without restarting.
- **`--prune`**: removes existing catalog sources not included in the current
  run (useful when rebuilding declaratively with `--manifest`).
- **`--force`**: bypasses fingerprint checks and re-extracts clips.
- **`--workers N`**: extracts clips in parallel across `N` FFmpeg workers.

## Managing large catalogs

Use `subquote-bot catalog` to inspect or clean up a SQLite catalog. `--catalog`
accepts the catalog directory or its `catalog.sqlite3` directly:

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

Local clips need an upload chat at runtime. Set `upload_chat_id` as a service
top-level default or on a bot entry in the service configuration; local clips
are uploaded lazily the first time an inline query returns them and their
Telegram `file_id` is cached in `subquote-bot.sqlite3`. See
[Local uploads](configuration.md#local-uploads) for chat recommendations and
cache details.

```toml
# bots.toml
upload_chat_id = -1001234567890

[bots.anime]
catalog = "config/anime/catalog.sqlite3"
token_env = "ANIME_BOT_TOKEN"
```

```bash
uv run subquote-bot --config bots.toml
```

To host clips yourself later, set `url_prefix = "https://media.example.org/anime/"`
on the bot entry or service top level. Entries such as `clips/ab/<sha256>.ogg` then
resolve to `https://media.example.org/anime/clips/ab/<sha256>.ogg`
(content-addressed and immutable for CDN caching). Publish `clips/` under that
URL and keep `catalog.sqlite3` local.
