# Configuration

## Catalogs and loading order

Configuration files can be TOML (`.toml`), YAML (`.yaml` or `.yml`), or JSON
(`.json`). They may contain the bot token and quotes in one file; do not commit
real tokens. Unknown keys are rejected.

```toml
token = "replace-me"
page_size = 10
quotes = [
    "等雨停了，我们就出发。",
    "你听，风把夏天吹回来了。",
    "窗外又下雨了。",
]
```

Save it as `config.toml`, then check or start the bot:

```bash
uv run subquote-bot --config config.toml --check
uv run subquote-bot --config config.toml
```

Catalogs load sources in this order:

1. `quotes_file`
2. `subtitles`
3. `quotes`

`quotes_file`, `subtitles`, and relative local audio paths in a configuration
file resolve relative to the configuration file's directory. Paths passed
directly on the command line resolve relative to the current directory. Every
quote is stripped of leading and trailing whitespace. Blank lines in a text file
are skipped, and completely identical entries are kept once.

### Text sources

- `quotes_file`: path to a UTF-8 text file (a BOM is accepted) with one quote
  per line. It can be combined with subtitles and inline `quotes`; file contents
  come first. Each quote is limited to 4096 characters.
- `quotes`: a list of plain strings or `{ text = "..." }` objects. Inline text
  entries are also limited to 4096 characters.

### Subtitles and lyrics

`--subtitles` accepts one or more SRT, ASS, or LRC files, or configure
`subtitles` in a catalog. Each subtitle cue or lyric line becomes one quote in
file order; timestamps are ignored when sending text-only quotes. Multiline
cues are joined with spaces, formatting tags are removed, and empty cues, ASS
comments, and drawings are skipped. LRC lines with the same timestamp, such as
bilingual lyrics, are merged.

Subtitle encoding is detected automatically (UTF-8, UTF-16, GB18030, Big5,
Shift_JIS, and others). Override it with `--subtitle-encoding gb18030` or
`subtitle_encoding` in the catalog. Reading subtitles does not require FFmpeg.

```toml
subtitles = ["episode01.srt", "episode02.ass", "song.lrc"]
# subtitle_encoding = "gb18030"
# ASS style filters (case-insensitive globs)
# exclude_styles = ["OP*", "ED*", "Screen*"]
```

ASS style filters use `--include-style` and `--exclude-style` on the command
line, or `include_styles` and `exclude_styles` in the catalog. Patterns are
case-insensitive globs: `--exclude-style 'OP*' 'ED*' 'Screen*'` drops opening,
ending, and sign styles. Filters apply only to ASS; other formats pass through.
If filters leave no ASS dialogue, the error lists the available styles.

See [Preprocessing](preprocessing.md) to cut timed clips from subtitles instead
of sending them as text.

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
`"voice"` (voice message, `.ogg`) or `"audio"` (audio card, `.mp3`). The CLI
`--audio-mode` overrides the catalog setting. When no mode is configured, the
file extension selects it: `.ogg` is voice and `.mp3` is audio.

```toml
url_prefix = "https://media.example.org/clips/"
upload_chat_id = -1001234567890
audio_mode = "voice"

quotes = [
    "一句纯文本",
    { text = "海浪", audio = "https://cdn.example.org/waves.ogg" },
    { text = "雨声", audio = "天气/rain.ogg" },
    { text = "晚安", audio = "/srv/clips/night.ogg" },
]
```

`text` is used for search and as the message caption or inline title, up to 1024
characters. If omitted, the filename without its extension is used.

| `audio` value | How it is used |
| --- | --- |
| Full HTTP(S) URL | Sent as a remote [voice](https://core.telegram.org/bots/api#inlinequeryresultvoice) (`.ogg`) or [audio](https://core.telegram.org/bots/api#inlinequeryresultaudio) (`.mp3`) result according to `audio_mode` |
| Relative path with `url_prefix` | Joined under `url_prefix`; the example above resolves to `https://media.example.org/clips/天气/rain.ogg` |
| Relative path without `url_prefix`, or absolute local path | Resolved relative to the config directory (relative paths only), uploaded with [sendVoice](https://core.telegram.org/bots/api#sendvoice) or [sendAudio](https://core.telegram.org/bots/api#sendaudio) at startup, then returned by `file_id` |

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

Upload results are cached in `.subquote-bot.sqlite3` beside the configuration
file, so that directory must be writable. The same bot and file content reuse
the cached upload; audio mode also keys the cache by title. To force a new
upload, stop the bot and remove the cache file.

## Option precedence

- Token: `--token` > `BOT_TOKEN` > catalog `token`.
- Upload chat: `--upload-chat-id` > `UPLOAD_CHAT_ID` > catalog
  `upload_chat_id`.
- Audio mode: `--audio-mode` > catalog `audio_mode` > file extension.
- Style filters and subtitle encoding: command-line options override catalog
  values when provided.

`--check` validates the catalog, quotes, subtitles, and local clip paths and
sizes offline without a token or upload chat ID. It does not contact Telegram
or validate remote URLs, tokens, or audio codecs.
