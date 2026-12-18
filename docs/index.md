# subquote-bot

Type your bot's username and a space in any Telegram chat to draw a random set
of quotes. Add keywords to search, then select a result to send text, a voice
message, or an audio track.

- Load UTF-8 text, SRT, ASS or LRC subtitles/lyrics (with automatic encoding
  detection), or a TOML, YAML or JSON catalog.
- Search Unicode text with case folding and NFC normalization. All search terms
  must match. Each page holds 10 results by default.
- Extract Opus voice clips (`.ogg`, default) or MP3 audio clips (`.mp3`) from
  local media with FFmpeg, or use public media URLs.
- Use slash commands (`/start`, `/help`, `/stats`, `/works`, `/random`, `/id`, `/version`) with repository links in usage and version replies.
- Inspect or export catalogs with `catalog sources` and `catalog export`.
- Run multiple bots in one process with separate catalogs and credentials.

## Documentation

- [Getting started](getting-started.md) - install, create a bot, and run it
  locally or with Docker Compose.
- [Configuration](configuration.md) - catalogs, subtitles and lyrics, search,
  voice and audio quotes.
- [Preprocessing](preprocessing.md) - extract clips from subtitles with FFmpeg
  and prepare uploadable bundles.
- [Development](development.md) - tests, lint, type checks and builds.
