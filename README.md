# subquote-bot

English | [简体中文](README.zh.md)

[![GitHub Actions Workflow Status](https://img.shields.io/github/actions/workflow/status/ak1ra-lab/subquote-bot/.github%2Fworkflows%2Fpublish-to-pypi.yaml)](https://github.com/ak1ra-lab/subquote-bot/actions/workflows/publish-to-pypi.yaml)
[![PyPI - Version](https://img.shields.io/pypi/v/subquote-bot)](https://pypi.org/project/subquote-bot/)
[![Docs](https://img.shields.io/badge/docs-online-0a7ea4)](https://ak1ra-lab.github.io/subquote-bot/)

Type `@your_bot` and a space in any Telegram chat to sample a random set of quotes. Add keywords to filter, then pick a result to send text, a voice message, or an audio track.

- Load UTF-8 text files, SRT / ASS / LRC subtitles and lyrics (with automatic encoding detection and ASS style filters), or TOML / YAML / JSON catalogs.
- Search Unicode text with case folding and NFC normalization; multi-term queries require all terms and paginate results.
- Slice Opus voice clips (`.ogg`, default) or MP3 audio clips (`.mp3`) from local media with FFmpeg into sharded content-addressed clips and an incremental SQLite FTS5 `catalog.sqlite3`, with declarative `--manifest` builds, `styles` inspection, and lazy per-query Telegram uploads.
- Inspect, verify, and export catalogs with `catalog stats`, `sources`, `verify`, `export` (JSON / JSONL / plain text), `remove`, and `gc`.
- Use localized slash commands (`/start`, `/help`, `/stats`, `/works`, `/random`, `/id`, `/version`), with the repository link in usage/version replies and optional `admin_ids` access control for `/stats`.
- Run multiple bots in one process sharing a single runtime and upload cache, with content-only catalogs kept separate from credentials.

## Quick start

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/). Create a bot with `/newbot` in [@BotFather](https://t.me/BotFather), enable inline mode with [`/setinline`](https://core.telegram.org/bots/inline), set `BOT_TOKEN`, and run:

```bash
uv sync --locked
cat > catalog.toml <<'EOF'
quotes = [
    "It is raining outside again.",
    "One more stop and we reach the sea.",
]
EOF
cat > bots.toml <<'EOF'
[bots.main]
catalog = "catalog.toml"
token_env = "BOT_TOKEN"
EOF
export BOT_TOKEN='replace-me'
uv run subquote-bot --config bots.toml
```

Validate the service configuration and catalog offline without credentials:

```bash
uv run subquote-bot --config bots.toml --check
```

## Documentation

Full documentation is available in [docs/](docs/) in English and Simplified Chinese:

- [Getting started](docs/getting-started.md) / [简体中文](docs/getting-started.zh.md): installation, running, and Docker Compose
- [Configuration](docs/configuration.md) / [简体中文](docs/configuration.zh.md): catalogs, subtitles and lyrics, search, voice and audio
- [Preprocessing](docs/preprocessing.md) / [简体中文](docs/preprocessing.zh.md): slicing clips with FFmpeg and matching media
- [Development](docs/development.md) / [简体中文](docs/development.zh.md): tests, lint, type checks, and builds
