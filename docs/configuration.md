# Configuration

## Service configuration

`run --config CONFIG` always loads a service configuration file in TOML, YAML,
or JSON format. It contains top-level optional runtime defaults and a `bots`
table keyed by bot name. A single bot is simply a service configuration with one
entry. Catalog content lives in a separate catalog file or SQLite catalog
database.

```toml
# Optional runtime defaults shared by bots (individual entries can override)
# upload_chat_id = -1001234567890
# url_prefix = "https://media.example.org/clips/"
# page_size = 10
# admin_ids = [123456789]
# show_source_in_message = false
# show_source_in_inline = true

[bots.rain]
catalog = "rain/catalog.toml"   # or "rain/catalog.sqlite3"
token_env = "RAIN_BOT_TOKEN"    # or token = "replace-me"
```

Each `bots.<name>` entry has:

- `catalog`: path to a catalog content configuration file or directly to a
  `catalog.sqlite3` database, relative to the service configuration file.
  Paths inside a catalog configuration file still resolve relative to that
  catalog file.
- Exactly one of `token_env` (environment variable name) or `token` (literal
  value). Keep credentials out of catalog files; `token_env` is recommended.
- Optional runtime overrides: `upload_chat_id`, `admin_ids`, `url_prefix`,
  `page_size` (1–50), `show_source_in_message`, and `show_source_in_inline`.
  These take precedence over the same top-level defaults. Built-in defaults are
  `page_size = 10`, `admin_ids = []`, `show_source_in_message = false`,
  `show_source_in_inline = true`, and no `upload_chat_id` or `url_prefix`.

Bot names must match `^[A-Za-z0-9._-]+$` and cannot be `.` or `..`. Unknown
keys are rejected. Bots in one service share an event loop and process but keep
their own catalog and Telegram client. Run and validate all bots with:

```bash
uv run subquote-bot --config bots.toml --check
uv run subquote-bot --config bots.toml
```

`--check` validates every catalog offline without requiring `token_env`
variables to be set. It does not contact Telegram or validate tokens, remote
URLs, or audio codecs. The `run` subcommand is optional when options come
first, so `subquote-bot --config bots.toml` and
`subquote-bot run --config bots.toml` are equivalent.

All bots share one upload cache, `subquote-bot.sqlite3`, beside the service
configuration file. Cache rows are keyed by Telegram bot ID, so each bot only
uses its own `file_id`s. For a service configuration to work, its directory
must be writable.

## Catalog content files

Catalog files use TOML (`.toml`), YAML (`.yaml` or `.yml`), or JSON (`.json`).
They contain only quote sources and content parsing settings. Tokens, runtime
settings, and `quotes_db` are not accepted; unknown keys are rejected.

```toml
quote_files = ["quotes/rain.txt"]   # string or list, files or directories
subtitles = ["subs/episode01.ass"]  # string or list, files or directories
quotes = [
    "等雨停了，我们就出发。",
    { text = "你听，风把夏天吹回来了。", work = "天气之子" },
]
# subtitle_encoding = "gb18030"
# include_styles = ["Default"]
# exclude_styles = ["OP*", "ED*", "Screen*"]
# audio_mode = "voice"
```

Catalog quote sources load in this order:

1. `quote_files`
2. `subtitles`
3. `quotes`

Every quote is stripped of leading and trailing whitespace. Text file blank
lines are skipped, and completely identical in-memory entries are kept once.

### Text files

`quote_files` accepts one path or a list of paths. Each path may be a file or a
directory; directories are scanned recursively for `.txt` files in sorted
order. Explicit paths keep their input order and duplicate resolved paths are
read once. Files use UTF-8 with optional BOM, one quote per line, at most 4096
characters per quote. Relative paths resolve against the catalog file's
directory. The same field and expansion rules are used by `preprocess`
manifests, so plain text can be served directly from a small catalog or
ingested into a large SQLite catalog.

### Subtitles and lyrics

`subtitles` accepts one path or a list of paths. Each path may be an SRT, ASS,
or LRC file or a directory scanned recursively for those extensions. Explicit
paths keep their input order; directory matches are sorted, and duplicate
resolved paths are read once. Each subtitle cue or lyric line becomes one quote
in file order; timestamps are ignored when sending text-only quotes. Multiline
cues are joined with spaces, formatting tags are removed, and empty cues, ASS
comments, and drawings are skipped. LRC lines with the same timestamp, such as
bilingual lyrics, are merged.

Subtitle encoding is detected automatically (UTF-8, UTF-16, GB18030, Big5,
Shift_JIS, and others). Override it with `subtitle_encoding` in the catalog.
Reading subtitles does not require FFmpeg.

ASS style filters use case-insensitive glob patterns: `exclude_styles = ["OP*",
"ED*", "Screen*"]` drops opening, ending, and sign styles. `include_styles`
keeps only matching styles. Filters apply only to ASS; other formats pass
through. If filters leave no ASS dialogue, the error lists the available
styles. See [Preprocessing](preprocessing.md) to cut timed clips from
subtitles instead of sending them as text.

### Inline quotes

`quotes` is a list of plain strings or objects with optional `text`, `audio`,
`work`, `episode`, and `timestamp` fields. Text entries are limited to 4096
characters. Objects may carry source metadata useful for attribution and
search as described under [Voice and audio quotes](#voice-and-audio-quotes).

### Catalog audio mode

`audio_mode` in a catalog content file can be `"voice"` (voice message,
`.ogg`) or `"audio"` (audio card, `.mp3`). When omitted, the file extension
selects the mode: `.ogg` is voice and `.mp3` is audio. `preprocess --audio-mode`
selects the format when generating clips. `url_prefix` is a runtime setting on
the service configuration, not a catalog field.

## SQLite catalogs

Large multi-series catalogs (tens or hundreds of thousands of quotes) use a
SQLite database generated by [`preprocess`](preprocessing.md). Reference a
`catalog.sqlite3` directly from a bot entry; no wrapper config file or
`quotes_db` field is needed:

```toml
[bots.anime]
catalog = "anime/catalog.sqlite3"
token_env = "ANIME_BOT_TOKEN"
page_size = 20
url_prefix = "https://media.example.org/anime/"
# upload_chat_id = -1001234567890
```

Quotes stay in SQLite instead of RAM, using an FTS5 `trigram` index for fast
CJK and Latin substring search (with exact fallback for 1–2 character terms)
and `O(1)` primary-key sampling for random rolls. Because `catalog.sqlite3`
opens in WAL mode, adding new series via `preprocess` becomes searchable
without restarting the bot. It is kept separate from `subquote-bot.sqlite3` so
syncing an updated catalog never overwrites cached Telegram `file_id`s.

A bot's `catalog` is either an in-memory catalog content file or a SQLite
catalog; the two backends are not mixed. Runtime overrides belong on the bot
entry (or service top-level), so the same SQLite catalog can be reused by
several bots with different display or upload settings. To add hand-written or
plain-text quotes to a large catalog, include them in the `preprocess`
manifest and rebuild the database.

Catalog management commands accept a catalog directory or a SQLite database
file:

```bash
uv run subquote-bot catalog stats --catalog config/anime
uv run subquote-bot catalog verify --catalog config/anime/catalog.sqlite3
```

## Bot commands

The bot registers its slash commands automatically and answers them in private
chats and in groups where it is a member. Inline mode remains the main way to
search and send quotes; commands are convenience and inspection helpers:

- `/start` — short introduction, inline usage examples, and repository link.
- `/help` — command reference, search tips, and repository link.
- `/stats` — total quotes, audio clips, sources, and a per-work breakdown (up to
  20 work groups are shown). Set `admin_ids` to restrict this command to
  specific Telegram user IDs; when omitted it is available to everyone.
- `/works [page]` — browse all work groups with quote/audio counts, 25 per page.
  Replies include Previous/Next inline buttons that edit the message in place.
- `/random [keywords]` — immediately send one random quote, optionally filtered
  with the same keyword search syntax as inline mode. Local clips upload lazily;
  if an upload or send fails, the bot falls back to sending the quote text.
- `/id` — show the current chat ID and your user ID. Send it in a private chat
  with the bot to obtain the chat ID for `upload_chat_id`.
- `/version` — show the running subquote-bot version and repository link.

Commands are read-only and need no extra configuration. Replies follow the
user's Telegram language code: Chinese for `zh-*` languages, and English by
default otherwise (including when no language is set). The command menu is
published with Telegram's `setMyCommands` at startup for the default language
(English) and `zh`; if those requests fail, the commands still work.

`admin_ids = [123456789]` can be set as a service top-level default or on an
individual `[bots.<name>]` entry.

## Search and pagination

Search matches Unicode text with case folding and NFC normalization, so
`STRASSE` finds `Straße`, while the original text is preserved when sent.
Whitespace-separated terms must all appear as substrings, in any order.
Matches keep their original catalog order and are paged as you scroll.

An empty query returns a random group of `page_size` quotes with no duplicates
within the page; triggering it again draws a new random group. `page_size`
defaults to 10 and can be set from 1 to 50 on the service configuration top
level or on a bot entry. For example, `@your_bot 雨 出发` matches quotes
containing both `雨` and `出发`.

## Voice and audio quotes

Use an object with an `audio` field inside `quotes` in a catalog content file:

```toml
# bots.toml
upload_chat_id = -1001234567890
url_prefix = "https://media.example.org/clips/"

[bots.rain]
catalog = "rain/catalog.toml"
token_env = "RAIN_BOT_TOKEN"
```

```toml
# rain/catalog.toml
audio_mode = "voice"

quotes = [
    "一句纯文本",
    { text = "海浪", audio = "https://cdn.example.org/waves.ogg" },
    { text = "雨声", audio = "天气/rain.ogg" },
    { text = "晚安", audio = "/srv/clips/night.ogg" },
    {
        text = "等雨停了，我们就出发。",
        work = "天气之子",
        episode = "S01E02",
        timestamp = "00:12:34",
    },
]
```

`text` is used for search and as the message caption or inline title, up to 1024
characters for audio entries. If omitted, the filename without its extension is
used.

Quote objects can also carry optional `work`, `episode`, and `timestamp`
strings. They are included in search and shown in inline query results by
default: text results use the description, voice results append the source to
the title, and audio results use the performer field. Final sent text and
captions omit the source by default; set `show_source_in_message = true` on the
bot entry or service top level to append a separate italic HTML line joined by
` · `, for example `<i>天气之子 · S01E02 · 00:12:34</i>`. Set
`show_source_in_inline = false` to hide the source from inline results.

Messages and captions use Telegram HTML parse mode, with quote text escaped as
needed. The formatted plain text and metadata must fit within the
1024-character caption limit for audio entries or the 4096-character limit for
text entries. `preprocess` fills these fields from the matched media or
subtitle filename and the cue start time; you can also edit or remove them in
the catalog.

| `audio` value | How it is used |
| --- | --- |
| Full HTTP(S) URL | Sent as a remote [voice](https://core.telegram.org/bots/api#inlinequeryresultvoice) (`.ogg`) or [audio](https://core.telegram.org/bots/api#inlinequeryresultaudio) (`.mp3`) result according to `audio_mode` |
| Relative path with `url_prefix` | Joined under `url_prefix`; the example above resolves to `https://media.example.org/clips/天气/rain.ogg` |
| Relative path without `url_prefix`, or absolute local path | Resolved relative to the catalog configuration file directory (relative paths only), uploaded lazily on first inline query with [sendVoice](https://core.telegram.org/bots/api#sendvoice) or [sendAudio](https://core.telegram.org/bots/api#sendaudio), then returned by cached `file_id` |

Remote URLs must be absolute `http://` or `https://` URLs reachable by Telegram
and must point to the right format: OGG Opus for voice, MP3 for audio. URLs in
inline results are visible to users, so do not include private credentials.
`url_prefix` cannot contain a query or fragment, and relative audio paths must
stay under it. For SQLite catalogs, relative clip paths in `catalog.sqlite3`
resolve against the database's directory (or under `url_prefix` when set).

### Local uploads

Local audio requires `upload_chat_id`: a numeric chat ID or a channel username
with posting permission, such as `"@my_channel"`. Set it as a service top-level
default or on each bot entry. A private DM chat with the bot owner (after
sending `/start` to the bot) is recommended for busy bots because Telegram
allows a higher message rate in private chats than in groups or channels (~20
messages/minute).

Clips are **not** uploaded in bulk at startup. Instead, each local clip is
uploaded lazily the first time an inline query rolls or matches it, with
bounded concurrency and single-flight deduplication so concurrent queries for
the same clip only upload once. If Telegram returns a long `RetryAfter` flood
wait or a page exceeds the inline query response budget, the bot immediately
returns whichever items on the page are already cached or uploaded—falling back
to text-only results if no audio items are ready yet—instead of letting the
inline query expire.

Files must be nonempty, at most 50 MB, and use `.ogg` or `.mp3` matching the
selected mode. The resulting `file_id` is bound to the bot and can be reused in
any other group or private chat. All users who can query the bot can search and
send these quotes.

Upload results are cached in `subquote-bot.sqlite3` beside the service
configuration file (separate from any catalog's `catalog.sqlite3`), so that
directory must be writable. For a service configuration all bots share the one
cache file, with rows keyed by Telegram bot ID. The same bot and file content
digest reuse the cached upload (without re-reading the clip from disk for SQLite
catalogs); audio mode also keys the cache by title and the inline source
metadata when it is shown. To force a new upload, stop the bot and remove the
cache file. The service configuration owns all bots and their upload cache.

## Option precedence

- Tokens come only from each `[bots.<name>]` entry: exactly one of `token_env`
  or `token`. There is no implicit `BOT_TOKEN` environment fallback and no CLI
  token option.
- Runtime settings resolve per bot: bot entry value > service top-level value >
  built-in default. This applies to `upload_chat_id`, `admin_ids`, `url_prefix`,
  `page_size`, `show_source_in_message`, and `show_source_in_inline`.
- Quote sources, `subtitle_encoding`, ASS style filters, and catalog
  `audio_mode` come from the catalog content file. `preprocess` accepts its own
  subtitle, style, and audio mode options when generating a SQLite catalog.
- `--check` validates the service configuration and every referenced catalog
  offline. It does not require token environment variables, tokens, or upload
  chat IDs, and it does not validate remote URLs or audio codecs.
