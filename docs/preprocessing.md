# Preprocessing

## Requirements and usage

`preprocess` extracts a voice or audio clip for each valid subtitle cue and
writes a ready-to-run catalog directory. It accepts one or more `.srt`, `.ass`,
or `.lrc` files (shell globs work) and merges all clips into one `config.json`.
FFmpeg must be on `PATH`; voice mode needs `libopus` and audio mode needs
`libmp3lame`.

Preprocessing is fully offline: it never sends Telegram messages, and generated
catalogs contain only quote and media settings (no tokens, upload chat IDs, or
URL prefixes). Use the catalog directly with `BOT_TOKEN` or `--token` for a
single bot, or reference it from a multi-bot service configuration. The output
directory must be new or empty.

```bash
# Auto-match media beside each subtitle and output .ogg voice clips
uv run subquote-bot preprocess \
  --subtitles episodes/*.ass \
  --output config/series

# Use one explicit media file and output .mp3 audio cards
uv run subquote-bot preprocess \
  --subtitles episode01.ass \
  --media episode01.mkv \
  --audio-mode audio \
  --output config/episode01

uv run subquote-bot --config config/series/config.json --check
```

The command logs progress every 50 clips and prints `Wrote <config.json>` when
finished. Output is staged in a temporary directory and published only after
all clips and `config.json` succeed, so a failure leaves no partial output.

## How clips are generated

Each valid cue creates one clip file such as `clips/000001.ogg` or
`clips/000001.mp3`, numbered in input order. The cue text is used for search
and as the message caption. The same line at different times produces separate
clips with their own recordings. Timestamps must align with the media: the
program seeks directly to the requested audio track and includes music and
ambient sound.

Cues with invalid time ranges, such as a zero duration, inverted start/end, or
negative start, are skipped with a warning. If every cue is invalid, no output
is created. If FFmpeg cannot extract audio, preprocessing stops without
replacing existing files.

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

Generated config entries always use relative paths such as
`clips/000001.ogg` relative to `config.json`, so the whole output directory is
portable and can be moved or mounted into a container. Text-only outputs still
write `config.json` with plain quote strings and no `clips/` directory.

Local clips need an upload chat at runtime. Pass it when starting a single bot
via `--upload-chat-id` or `UPLOAD_CHAT_ID` (precedence: `--upload-chat-id` >
`UPLOAD_CHAT_ID` > catalog `upload_chat_id`), or save `upload_chat_id` in the
catalog. In a multi-bot service configuration, set `upload_chat_id` on the bot
entry. The first startup uploads each clip to that chat and caches its Telegram
`file_id`; see [Local uploads](configuration.md#local-uploads) for chat
requirements and cache behavior.

```bash
uv run subquote-bot --config config/series/config.json --upload-chat-id -1001234567890
```

To host clips yourself later, add `url_prefix = "https://media.example.org/episode01/"`
to the catalog. Entries such as `clips/000001.ogg` then resolve to
`https://media.example.org/episode01/clips/000001.ogg`. Publish the output
directory with its `clips/` subdirectory under that URL and keep `config.json`
local.
