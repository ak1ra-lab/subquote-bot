# Getting started

## Requirements

Use Python 3.11 or later and [uv](https://docs.astral.sh/uv/). FFmpeg is only
needed for `preprocess` clip extraction; see [Preprocessing](preprocessing.md).

## Create a bot

1. Open [@BotFather](https://t.me/BotFather), send `/newbot`, and follow the
   prompts to get a bot token.
2. Send [`/setinline`](https://t.me/BotFather), select the bot, and set a
   placeholder such as "Type keywords or leave empty for a random quote".

## Run from a checkout

A service configuration describes one or more bots. Each bot references a
catalog content file or a preprocessed `catalog.sqlite3`, and provides a token
via `token_env` (recommended) or `token`. Keep credentials in the service
configuration or its environment, not in catalog content files:

```bash
uv sync --locked
cat > catalog.toml <<'EOF'
quotes = [
    "窗外又下雨了。",
    "再等一站，就到海边了。",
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

A single bot is simply a service configuration with one `[bots.<name>]` entry.
Optional runtime defaults such as `upload_chat_id`, `page_size`, `url_prefix`,
and `show_source_*` can be set at the service top level or overridden per bot.
The bot answers inline queries and also replies to slash commands (`/start`,
`/help`, `/stats`, `/works`, `/random`, `/id`, `/version`) in private chats or
groups where it is a member; `/start`, `/help`, and `/version` include the
repository link. It does not need to be added to a group just for inline mode.
Press Ctrl+C to stop; restart after changing configuration.

The bot uses long polling and needs no public endpoint. Run one instance per
token. Starting polling removes any existing webhook. The module entry point
`uv run python -m subquote_bot` accepts the same options as `subquote-bot`.

## Check inputs offline

`--check` validates the service configuration, every referenced catalog,
quotes, subtitles, and local clip paths and sizes without contacting Telegram
or uploading files. It needs no token or upload chat ID and does not validate
tokens, remote URLs, or audio codecs. A catalog content file can reference
plain text quote files or directories via `quote_files`, subtitle files or
directories via `subtitles`, and inline `quotes`.

```bash
uv run subquote-bot --config bots.toml --check
```

## Choose a catalog

`run --config CONFIG` always loads a service configuration with a `bots` table
(TOML, YAML, or JSON). Single-bot and multi-bot setups use the same format.
Each bot's `catalog` points to either:

- a catalog content file that combines `quote_files` (plain text files or
  directories scanned recursively for `.txt`), `subtitles` (SRT, ASS, or LRC
  files or directories), and inline `quotes`; or
- a `catalog.sqlite3` prepared by `preprocess` for large catalogs, audio clips,
  or incremental updates.

Runtime settings (`upload_chat_id`, `admin_ids`, `url_prefix`, `page_size`,
`show_source_in_message`, `show_source_in_inline`) belong in the service
configuration, not in catalog content files. Tokens come only from each bot's
`token` or `token_env`; there is no implicit `BOT_TOKEN` fallback or CLI token
option. See [Configuration](configuration.md) for all settings and behavior.

`preprocess` extracts clips from subtitles and local media, or ingests plain
text files from a manifest, and writes a ready `catalog.sqlite3` bundle; see
[Preprocessing](preprocessing.md).

## Docker Compose

Create a catalog content file and a service configuration in `config/`, set
`BOT_TOKEN`, and run:

```bash
mkdir -p config
cat > config/catalog.toml <<'EOF'
quotes = ["窗外又下雨了。"]
EOF
cat > config/config.toml <<'EOF'
[bots.main]
catalog = "catalog.toml"
token_env = "BOT_TOKEN"
# upload_chat_id = -1001234567890
EOF
export BOT_TOKEN='replace-me'
docker compose up --build
```

The container mounts `./config` at `/config`. Local clip paths must work inside
the container. Generated catalogs use relative clip paths, so you can preprocess
on the host and copy or mount the output directory into `./config`, or run
preprocessing inside the container:

```bash
docker compose run --rm app preprocess --subtitles /config/episode.ass --media /config/episode.mkv --output /config/episode
```

Reference the generated database from a service configuration and validate it:

```bash
cat > config/episode-bot.toml <<'EOF'
[bots.episode]
catalog = "episode/catalog.sqlite3"
token_env = "BOT_TOKEN"
EOF
docker compose run --rm app --config /config/episode-bot.toml --check
```

Next: [Configuration](configuration.md) or [Preprocessing](preprocessing.md).
