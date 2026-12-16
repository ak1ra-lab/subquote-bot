# Getting started

## Run from a checkout

Use Python 3.11 or later and uv. Create a bot with `/newbot` in
[@BotFather](https://t.me/BotFather), enable `/setinline`, and set
`BOT_TOKEN` in the environment. The offline check needs no credentials.

```bash
uv sync --group dev
uv run subquote-bot --quotes quotes.txt --check
uv run subquote-bot --config config.toml
```

The bot uses polling. Run a single instance per token. Starting polling removes
any existing webhook. Restart after changing the catalog. The module entry point
`uv run python -m subquote_bot` accepts the same options.

## Audio

Local clips use absolute paths. Supply `--upload-chat-id` when starting the bot. The first start sends clips to that chat and caches Telegram
file IDs beside the config. Use a private chat where the bot can post. All bot
users can access the catalog.

## Docker Compose

Place `config.toml` (and any referenced text file) inside `config/`.
With `BOT_TOKEN` set, run `docker compose up --build`. The container sees
`./config` as `/config`. Use container paths for local audio.
