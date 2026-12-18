# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.6.0] - 2026-12-18

### Added

- Repository links in `/start`, `/help`, and `/version` replies.
- Plain text `quote_files` support in `preprocess --manifest` `[[sources]]`,
  recursively scanning `.txt` files into text-only SQLite sources, and the same
  `quote_files` and `subtitles` string/list/directory expansion rules in
  catalog content files.
- Optional service-level runtime defaults (`upload_chat_id`, `admin_ids`,
  `url_prefix`, `page_size`, `show_source_in_message`, `show_source_in_inline`)
  that individual bot entries can override.

### Changed

- **Breaking:** `run --config` now always requires a service configuration with
  a `[bots.<name>]` table, including for a single bot. Catalog content files
  contain only quote sources and parsing settings; runtime settings live in the
  service configuration.
- **Breaking:** bot tokens come only from each entry's `token` or `token_env`.
  `run --token`, implicit `BOT_TOKEN`/`UPLOAD_CHAT_ID` environment fallbacks,
  and the `--upload-chat-id` CLI option were removed.
- **Breaking:** catalog `quotes_file` was renamed to `quote_files` and accepts
  a path or list of files/directories; `subtitles` also accepts paths or
  recursively scanned directories.
- Catalog management commands accept only a catalog directory or
  `catalog.sqlite3` path, not wrapper configuration files.
- Docker Compose no longer passes `UPLOAD_CHAT_ID` automatically; set
  `upload_chat_id` in the service configuration when using local clips.

### Removed

- **Breaking:** the catalog `quotes_db` wrapper field and mixed in-memory +
  SQLite `CompositeQuoteStore`; point a bot's `catalog` directly at
  `catalog.sqlite3` instead.

## [0.5.0] - 2026-12-17

### Added

- Subtitle language filtering for `preprocess` manifests and CLI, including
  `include_languages`/`exclude_languages`/`language_detection` settings,
  `--include-language`/`--exclude-language`/`--language-detection` options,
  filename/path label aliases, and deterministic Unicode script content
  detection.
- Generic glob-style subtitle path filtering for `preprocess` manifests and
  CLI with `include_paths`/`exclude_paths`,
  `--include-path`/`--exclude-path`, basename and POSIX relative-path matching,
  NFC normalization, and globstar `**` semantics.
- `~` and `~user` path expansion for manifest `output`/`subtitles`/`media`
  fields and CLI path arguments.
- Localized `/version` slash command showing the running package version.
- Inline Previous/Next buttons for `/works` pagination that edit the reply in
  place instead of requiring `/works <page>`.

### Fixed

- Reject `url_prefix` values containing query strings or fragments for all
  catalog configurations.
- Unblock concurrent local-clip upload waiters when the owning upload is
  cancelled.
- Forward `UPLOAD_CHAT_ID` into the Docker Compose container.

## [0.4.0] - 2026-12-16

### Added

- Recursive directory scanning for `preprocess --subtitles` and explicit
  `--media`, declarative TOML/YAML/JSON `--manifest` files with `--prune`, and
  the `styles` subcommand to inspect ASS dialogue styles before preprocessing.
- `catalog sources`, `catalog verify` (SQLite/FTS5 integrity, quote counts,
  orphan quotes, missing clip files, and SHA-256 verification), and
  `catalog export` (JSON, JSONL/NDJSON, and plain text).
- Interactive slash commands (`/start`, `/help`, `/stats`, `/works [page]`,
  `/random [keywords]`, `/id`) with localized English (default) and Chinese
  (`zh-*`) replies, startup `setMyCommands` registration, and optional
  `admin_ids` access control for `/stats`.
- Ansible `catalog` tag for catalog-only syncs and `just deploy` /
  `just sync-catalog` recipes.

### Changed

- Published the bilingual MkDocs documentation to GitHub Pages from the docs
  workflow and pointed documentation links at the Pages site.
- Updated GitHub Actions pins (`setup-uv` v10.4.2 and
  `gh-action-pypi-publish` v1.14.3), refreshed `uv.lock`, and bumped `uv` to
  0.13.16 for Docker and pre-commit.

### Fixed

- Opted into `python-telegram-bot` `timedelta` `retry_after` handling
  (`PTB_TIMEDELTA=1`) to avoid `PTBDeprecationWarning` on Telegram flood-wait
  responses, and ensured round-trip tests close SQLite upload caches on
  shutdown.

## [0.3.0] - 2026-12-16

### Added

- SQLite FTS5 `trigram` catalog database (`catalog.sqlite3`) and `QuoteStore`
  abstraction supporting WAL live updates, short-term exact fallback, and
  `O(1)` primary-key random sampling.
- Incremental `preprocess` tracking by Unicode-normalized `subtitle_name`,
  subtitle SHA-256, and fast media fingerprint, with clip reuse across edited
  subtitles, `--work` override, `--force`, and `--workers` parallel FFmpeg
  extraction.
- `catalog stats`, `catalog remove`, and `catalog gc` (`--dry-run`, `--vacuum`)
  management subcommands.
- Direct `catalog.sqlite3` loading via `--config` or multi-bot service configs
  with per-bot overrides (`page_size`, `url_prefix`, `show_source_in_inline`,
  `show_source_in_message`).

### Changed

- **Breaking:** `preprocess` now writes `catalog.sqlite3` and deterministic
  (`-bitexact`) SHA-256 content-addressed clips under
  `clips/<xx>/<sha256>.<ext>` instead of flat `config.json` with sequential
  clip filenames.
- Replaced eager startup bulk uploads with lazy per-query Telegram uploads
  using bounded concurrency, single-flight deduplication, and text fallback on
  `RetryAfter` flood waits or response-budget exhaustion.
- Ansible deployment now renders native `bots.yaml`, defaults to syncing
  `catalog.sqlite3`, and excludes SQLite WAL/SHM sidecars and temporary staging
  clips from `rsync`.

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

[Unreleased]: https://github.com/ak1ra-lab/subquote-bot/compare/v0.6.0...HEAD
[0.6.0]: https://github.com/ak1ra-lab/subquote-bot/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/ak1ra-lab/subquote-bot/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/ak1ra-lab/subquote-bot/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/ak1ra-lab/subquote-bot/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/ak1ra-lab/subquote-bot/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/ak1ra-lab/subquote-bot/releases/tag/v0.1.0
