# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.0] - 2026-12-16

### Added

- Single-process multi-bot runtime configured via named `[bots.<name>]` tables
  sharing one event loop, lazy-loaded dependencies, and a unified upload cache.
- Single-service Ansible deployment playbook and systemd service template under
  `ansible/`.
- Automatic `work`, `episode`, and cue start `timestamp` metadata extraction
  with Guessit during `preprocess`, searchable inline and configurable via
  `show_source_in_inline` and `show_source_in_message` (HTML italic attribution
  and audio `performer` tagging).

### Changed

- **Breaking:** Separated credentials from content-only catalog files; catalogs
  no longer accept `token`.
- **Breaking:** Simplified `run` to load quotes exclusively via `--config`, and
  changed `preprocess` to write content-only catalogs with relative `clips/`
  paths.
- **Breaking:** Unified the Telegram upload cache (`subquote-bot.sqlite3`)
  beside the top-level `--config` file, keyed by Telegram bot ID.

### Removed

- **Breaking:** Removed `run` CLI flags `--quotes`, `--subtitles`,
  `--subtitle-encoding`, `--include-style`, `--exclude-style`, and
  `--audio-mode`, as well as `preprocess` flags `--upload-chat-id` and
  `--url-prefix`.

## [0.1.0] - 2026-12-16

### Added

- Telegram inline quote bot with Unicode NFC + casefold multi-term search,
  paginated matches, random sampling on empty queries, and resilient long
  polling.
- Support for UTF-8 text files, TOML/YAML/JSON catalogs, and SRT/ASS/LRC
  subtitles and lyrics with automatic encoding detection and ASS style globs.
- `preprocess` CLI using FFmpeg to slice timed subtitles into Opus voice clips
  (`.ogg`, default) or MP3 audio clips (`.mp3`) with automatic media matching,
  relative clip paths, and cached Telegram `file_id` uploads.
- Offline `--check` validation, Docker Compose setup, and bilingual English and
  Simplified Chinese documentation.

[Unreleased]: https://github.com/ak1ra-lab/subquote-bot/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/ak1ra-lab/subquote-bot/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/ak1ra-lab/subquote-bot/releases/tag/v0.1.0
