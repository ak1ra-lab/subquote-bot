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
export BOT_TOKEN='replace-me'
uv run subquote-bot --quotes quotes.txt
```

You can also pass `--token`, or store `token` in a config file. The bot only
answers inline queries, so it does not need to be added to a group. Press Ctrl+C
to stop; restart after changing the catalog.

The bot uses long polling and needs no public endpoint. Run one instance per
token. Starting polling removes any existing webhook. The module entry point
`uv run python -m subquote_bot` accepts the same options as `subquote-bot`.

## Check inputs offline

`--check` validates the catalog, quotes, subtitles, and local clip paths and
sizes without contacting Telegram or uploading files. It needs no token or
upload chat ID and does not validate tokens, remote URLs, or audio codecs.

```bash
uv run subquote-bot --quotes quotes.txt --check
uv run subquote-bot --subtitles dialogue.srt dialogue.ass --check
uv run subquote-bot --config config.toml --check
```

## Choose a catalog

- `--quotes FILE`: UTF-8 text file with one quote per line.
- `--subtitles FILE...`: one or more SRT, ASS, or LRC files.
- `--config FILE`: TOML, YAML, or JSON catalog that can combine `quotes_file`,
  `subtitles`, and `quotes`.
- `preprocess`: extract clips from subtitles and local media and write a ready
  `config.json` bundle; see [Preprocessing](preprocessing.md).

See [Configuration](configuration.md) for all settings, search behavior,
subtitle handling, and voice/audio sources.

## Docker Compose

Place `config.toml` and any referenced quote files into `config/`, set
`BOT_TOKEN` (and `UPLOAD_CHAT_ID` when using local clips), and run:

```bash
docker compose up --build
```

The container mounts `./config` at `/config`. Local clip paths must work inside
the container. Generated catalogs use relative clip paths, so you can preprocess
on the host and copy or mount the output directory into `./config`, or run
preprocessing inside the container:

```bash
docker compose run --rm app preprocess --subtitles /config/episode.ass --media /config/episode.mkv --output /config/episode
docker compose run --rm app --config /config/episode/config.json --check
```

Next: [Configuration](configuration.md) or [Preprocessing](preprocessing.md).
