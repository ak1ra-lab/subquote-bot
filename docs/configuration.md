# Configuration

## Catalog files

Catalogs can be TOML (`.toml`), YAML (`.yaml` or `.yml`), or JSON (`.json`).
They contain quotes, subtitle, audio, and search settings, but no bot tokens.
Unknown keys are rejected.

```toml
page_size = 10
quotes = [
    "等雨停了，我们就出发。",
    "你听，风把夏天吹回来了。",
    "窗外又下雨了。",
]
```

Save it as `config.toml`, then check or start a single bot:

```bash
uv run subquote-bot --config config.toml --check
export BOT_TOKEN='replace-me'
uv run subquote-bot --config config.toml
```

A file with a top-level `bots` table is a multi-bot service configuration
instead; see [Multiple bots in one process](#multiple-bots-in-one-process).
Otherwise `--config` loads the file as a catalog.

Catalogs load sources in this order:

1. `quotes_file`
2. `subtitles`
3. `quotes`

`quotes_file`, `subtitles`, and relative local audio paths resolve relative to
the catalog file's directory. Every quote is stripped of leading and trailing
whitespace. Blank lines in a text file are skipped, and completely identical
entries are kept once.

### Text sources

- `quotes_file`: path to a UTF-8 text file (a BOM is accepted) with one quote
  per line. It can be combined with subtitles and inline `quotes`; file contents
  come first. Each quote is limited to 4096 characters.
- `quotes`: a list of plain strings or `{ text = "..." }` objects. Inline text
  entries are also limited to 4096 characters. Objects may include optional
  `work`, `episode`, and `timestamp` metadata as described under
  [Voice and audio quotes](#voice-and-audio-quotes).

### Subtitles and lyrics

Configure `subtitles` in a catalog with one or more SRT, ASS, or LRC files.
Each subtitle cue or lyric line becomes one quote in file order; timestamps are
ignored when sending text-only quotes. Multiline cues are joined with spaces,
formatting tags are removed, and empty cues, ASS comments, and drawings are
skipped. LRC lines with the same timestamp, such as bilingual lyrics, are
merged.

Subtitle encoding is detected automatically (UTF-8, UTF-16, GB18030, Big5,
Shift_JIS, and others). Override it with `subtitle_encoding` in the catalog, or
with `--subtitle-encoding` for `preprocess`. Reading subtitles does not require
FFmpeg.

```toml
subtitles = ["episode01.srt", "episode02.ass", "song.lrc"]
# subtitle_encoding = "gb18030"
# ASS style filters (case-insensitive globs)
# exclude_styles = ["OP*", "ED*", "Screen*"]
```

ASS style filters use `include_styles` and `exclude_styles` in the catalog, or
`--include-style` and `--exclude-style` with `preprocess`. Patterns are
case-insensitive globs: `exclude_styles = ["OP*", "ED*", "Screen*"]` drops
opening, ending, and sign styles. Filters apply only to ASS; other formats pass
through. If filters leave no ASS dialogue, the error lists the available
styles.

See [Preprocessing](preprocessing.md) to cut timed clips from subtitles instead
of sending them as text.

## Multiple bots in one process

A service configuration runs several bots in one process so they share the
Python runtime and loaded libraries. It uses the same TOML, YAML, or JSON
formats and has a top-level `bots` table keyed by bot name:

```toml
[bots.rain]
catalog = "rain/config.json"
token_env = "RAIN_BOT_TOKEN"

[bots.night]
catalog = "night/config.json"
token = "replace-me"
# upload_chat_id = -1001234567890
```

In YAML or JSON the same structure is a `bots` mapping keyed by bot name.

Each table key is the bot name used in logs and errors. Names must match
`^[A-Za-z0-9._-]+$` and cannot be `.` or `..`. Each bot table has:

- `catalog`: path to a catalog file, relative to the service configuration.
  Paths inside the catalog still resolve relative to that catalog's directory.
- Exactly one of `token_env` (environment variable name) or `token` (literal
  value). Prefer `token_env` so credentials stay out of configuration files.
- Optional `upload_chat_id` to override the catalog setting for local clips.

All bots in one service share a `subquote-bot.sqlite3` upload cache beside the
service configuration file. Cache rows are keyed by Telegram bot ID, so each bot
only uses its own `file_id`s.

Run and check all bots from one file:

```bash
uv run subquote-bot --config bots.toml --check
uv run subquote-bot --config bots.toml
```

The block above is a minimal example. All bots share one event loop and
process, and each keeps its own catalog, upload cache, and Telegram client.
When `--config` is a multi-bot file, single-bot options `--token` and
`--upload-chat-id` cannot be combined with it. Offline `--check` validates every
catalog and does not require `token_env` variables to be set.

## Search and pagination

Search matches Unicode text with case folding and NFC normalization, so
`STRASSE` finds `Straße`, while the original text is preserved when sent.
Whitespace-separated terms must all appear as substrings, in any order.
Matches keep their original catalog order and are paged as you scroll.

An empty query returns a random group of `page_size` quotes with no duplicates
within the page; triggering it again draws a new random group. `page_size`
defaults to 10 and can be set from 1 to 50. For example,
`@your_bot 雨 出发` matches quotes containing both `雨` and `出发`.

## Voice and audio quotes

Use an object with an `audio` field inside `quotes`. `audio_mode` can be
`"voice"` (voice message, `.ogg`) or `"audio"` (audio card, `.mp3`) in the
catalog; `preprocess --audio-mode` selects the format when generating clips.
When no mode is configured, the file extension selects it: `.ogg` is voice and
`.mp3` is audio.

```toml
url_prefix = "https://media.example.org/clips/"
upload_chat_id = -1001234567890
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
characters. If omitted, the filename without its extension is used.

Quote objects can also carry optional `work`, `episode`, and `timestamp`
strings. They are included in search and shown in inline query results by
default: text results use the description, voice results append the source to
the title, and audio results use the performer field. Final sent text and
captions omit the source by default; set `show_source_in_message = true` in the
catalog to append a separate italic HTML line joined by ` · `, for example
`<i>天气之子 · S01E02 · 00:12:34</i>`. Set `show_source_in_inline = false` to
hide the source from inline results.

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
| Relative path without `url_prefix`, or absolute local path | Resolved relative to the catalog directory (relative paths only), uploaded with [sendVoice](https://core.telegram.org/bots/api#sendvoice) or [sendAudio](https://core.telegram.org/bots/api#sendaudio) at startup, then returned by `file_id` |

Remote URLs must be absolute `http://` or `https://` URLs reachable by Telegram
and must point to the right format: OGG Opus for voice, MP3 for audio. URLs in
inline results are visible to users, so do not include private credentials.
`url_prefix` cannot contain a query or fragment, and relative audio paths must
stay under it.

### Local uploads

Local audio requires `upload_chat_id`: a numeric chat ID or a channel username
with posting permission, such as `"@my_channel"`. A dedicated private channel is
recommended. The first startup actually sends each clip to that chat; confirm
the target chat and quote count first. Files must be nonempty, at most 50 MB,
and use `.ogg` or `.mp3` matching the selected mode. The resulting `file_id` is
bound to the bot and can be reused in any other group or private chat. All users
who can query the bot can search and send these quotes.

Upload results are cached in `subquote-bot.sqlite3` beside the top-level
`--config` file, so that directory must be writable. For a multi-bot service
configuration all bots share the one cache file beside `bots.toml`, with rows
keyed by Telegram bot ID. The same bot and file content reuse the cached upload;
audio mode also keys the cache by title and the inline source metadata when it
is shown. To force a new upload, stop the bot and remove the cache file.

## Option precedence

For a single bot loaded from a catalog:

- Token: `--token` > `BOT_TOKEN`. Catalog files do not accept a token.
- Upload chat: `--upload-chat-id` > `UPLOAD_CHAT_ID` > catalog
  `upload_chat_id`.
- Audio mode, style filters, subtitle encoding, `url_prefix`, and quote sources
  come from the catalog. `preprocess` accepts its own subtitle, style, and audio
  mode options when generating a catalog.

For a multi-bot service configuration, each entry resolves `token` or
`token_env`, and its optional `upload_chat_id` overrides its catalog. Single-bot
CLI overrides (`--token`, `--upload-chat-id`) are rejected.

`--check` validates the catalog, quotes, subtitles, and local clip paths and
sizes offline without a token or upload chat ID. It does not contact Telegram
or validate remote URLs, tokens, or audio codecs. For a multi-bot configuration
it checks every catalog without requiring credential environment variables.
