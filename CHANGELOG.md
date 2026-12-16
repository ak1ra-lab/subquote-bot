# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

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

[Unreleased]: https://github.com/ak1ra-lab/subquote-bot/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/ak1ra-lab/subquote-bot/releases/tag/v0.1.0
