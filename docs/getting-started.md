# Getting started

## Requirements

Use Python 3.11 or later and [uv](https://docs.astral.sh/uv/). FFmpeg is only
needed for `preprocess`; see [Preprocessing](preprocessing.md).

## Create a bot

1. Open [@BotFather](https://t.me/BotFather), send `/newbot`, and follow the
   prompts to get a bot token.
2. Send [`/setinline`](https://core.telegram.org/bots/inline), select the bot,
   and set a placeholder such as "Type keywords or leave empty for a random quote".

## Run from a checkout

Set `BOT_TOKEN` to avoid leaving the token in shell history or process
arguments:

```bash
uv sync --locked
cat > config.toml <<'EOF'
quotes = [
    "窗外又下雨了。",
    "再等一站，就到海边了。",
]
EOF
export BOT_TOKEN='replace-me'
uv run subquote-bot --config config.toml
```

You can also pass `--token`. Catalog files contain only quote settings; tokens
come from the environment, CLI, or a multi-bot service configuration. The bot
answers inline queries and also replies to slash commands (`/start`, `/help`,
`/stats`, `/works`, `/random`, `/id`, `/version`) in private chats or groups
where it is a member; it
does not need to be added to a group just for inline mode. Press Ctrl+C to stop;
restart after changing the catalog.

The bot uses long polling and needs no public endpoint. Run one instance per
token. Starting polling removes any existing webhook. The module entry point
`uv run python -m subquote_bot` accepts the same options as `subquote-bot`.

## Check inputs offline

`--check` validates the catalog, quotes, subtitles, and local clip paths and
sizes without contacting Telegram or uploading files. It needs no token or
upload chat ID and does not validate tokens, remote URLs, or audio codecs.
A catalog can reference a plain text quote file via `quotes_file` or subtitle
files via `subtitles`.

```bash
uv run subquote-bot --config config.toml --check
```

## Choose a catalog

`run` always loads a single `--config` file. It accepts TOML, YAML, or JSON
catalogs that can combine `quotes_file` (a UTF-8 text file with one quote per
line), `subtitles` (SRT, ASS, or LRC files), and inline `quotes`; it can also
point to a multi-bot service configuration with a `bots` table keyed by bot
name.
For a single bot, `--token` and `--upload-chat-id` optionally override runtime
credentials and the local upload chat; they cannot be used with a multi-bot
configuration.

`preprocess` extracts clips from subtitles and local media and writes a ready
`catalog.sqlite3` bundle; see [Preprocessing](preprocessing.md).

See [Configuration](configuration.md) for all settings, search behavior,
subtitle handling, and voice/audio sources.

## Docker Compose

Create `config/config.toml` with at least one quote, set `BOT_TOKEN` (and
`UPLOAD_CHAT_ID` when using local clips), and run:

```bash
mkdir -p config
cat > config/config.toml <<'EOF'
quotes = ["窗外又下雨了。"]
EOF
docker compose up --build
```

The container mounts `./config` at `/config`. Local clip paths must work inside
the container. Generated catalogs use relative clip paths, so you can preprocess
on the host and copy or mount the output directory into `./config`, or run
preprocessing inside the container:

```bash
docker compose run --rm app preprocess --subtitles /config/episode.ass --media /config/episode.mkv --output /config/episode
docker compose run --rm app --config /config/episode/catalog.sqlite3 --check
```

Next: [Configuration](configuration.md) or [Preprocessing](preprocessing.md).
