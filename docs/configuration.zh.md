# 配置

## 语录目录与加载顺序

配置文件支持 TOML（`.toml`）、YAML（`.yaml` 或 `.yml`）和 JSON（`.json`）。可以把 token 和语录写在同一个文件里，但请勿提交含真实 token 的配置。未知字段会报错。

```toml
token = "换成你的 token"
page_size = 10
quotes = [
    "等雨停了，我们就出发。",
    "你听，风把夏天吹回来了。",
    "窗外又下雨了。",
]
```

保存为 `config.toml` 后，可以离线检查或启动机器人：

```bash
uv run subquote-bot --config config.toml --check
uv run subquote-bot --config config.toml
```

配置中的来源按以下顺序加载：

1. `quotes_file`
2. `subtitles`
3. `quotes`

配置文件中的 `quotes_file`、`subtitles` 和相对本地音频路径均以配置文件所在目录为基准；命令行直接传入的路径以当前工作目录为基准。每条语录都会去掉首尾空白；文本文件中的空行会被跳过，完全相同的条目只保留一次。

### 文本来源

- `quotes_file`：一行一句的 UTF-8 文本文件（支持 BOM）。可以同时提供字幕和内联 `quotes`，文件内容排在前面。每条最长 4096 个字符。
- `quotes`：纯文本字符串或 `{ text = "..." }` 对象组成的列表。内联文本同样最长 4096 个字符。

### 字幕与歌词

`--subtitles` 可传入一个或多个 SRT、ASS 或 LRC 文件，也可以在配置中填写 `subtitles`。每个字幕事件或歌词行按文件顺序生成一条语录；仅发送文本时时间戳会被忽略。多行字幕用空格连接，格式标签会被去掉，空白、ASS 注释和绘图会被跳过；LRC 中同一时间戳的多行（如双语歌词）会自动合并。

字幕编码默认自动检测（UTF-8、UTF-16、GB18030、Big5、Shift_JIS 等），可用 `--subtitle-encoding gb18030` 或配置中的 `subtitle_encoding` 强制指定。只读取字幕不需要安装 FFmpeg。

```toml
subtitles = ["episode01.srt", "episode02.ass", "song.lrc"]
# subtitle_encoding = "gb18030"
# ASS 样式过滤（大小写不敏感通配符）
# exclude_styles = ["OP*", "ED*", "Screen*"]
```

ASS 样式过滤可在命令行使用 `--include-style` / `--exclude-style`，或在配置中使用 `include_styles` / `exclude_styles`。模式为大小写不敏感通配符，例如 `--exclude-style 'OP*' 'ED*' 'Screen*'` 会跳过 OP、ED 和屏幕字样式。过滤只对 ASS 生效，其他格式原样通过。如果过滤后没有 ASS 对白，报错会列出可用样式。

如需按字幕时间轴切出语音或音频，详见[预处理](preprocessing.md)。

## 搜索与分页

搜索会对 Unicode 文本做大小写折叠和 NFC 规范化，因此 `STRASSE` 可以找到 `Straße`，发送时仍保留原文。用空白分隔的多个关键词须全部作为子串出现，顺序不限。匹配结果保持语录原始顺序，并在向下滚动时继续分页。

空查询会随机抽取一组 `page_size` 条语录，组内不重复；再次触发会重新抽取。`page_size` 默认为 10，可设为 1 至 50。例如 `@你的机器人用户名 雨 出发` 会匹配同时包含 `雨` 和 `出发` 的语录。

## 语音与音频语录

在 `quotes` 中使用带 `audio` 字段的对象。`audio_mode` 可设为 `"voice"`（语音条，`.ogg`）或 `"audio"`（音频卡片，`.mp3`）；命令行的 `--audio-mode` 会覆盖配置。未指定模式时按扩展名判断：`.ogg` 为语音条，`.mp3` 为音频卡片。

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

`text` 用于搜索，并作为消息说明或 inline 标题，最长 1024 个字符；省略时使用去掉扩展名的文件名。

| `audio` 的值 | 处理方式 |
| --- | --- |
| 完整 HTTP(S) URL | 按 `audio_mode` 作为远程[语音条](https://core.telegram.org/bots/api#inlinequeryresultvoice)（`.ogg`）或[音频](https://core.telegram.org/bots/api#inlinequeryresultaudio)（`.mp3`）使用 |
| 配置了 `url_prefix` 的相对路径 | 拼到 `url_prefix` 下；上例会解析为 `https://media.example.org/clips/天气/rain.ogg` |
| 未配置 `url_prefix` 的相对路径，或本地绝对路径 | 相对路径以配置文件所在目录为基准，启动时通过 [sendVoice](https://core.telegram.org/bots/api#sendvoice) / [sendAudio](https://core.telegram.org/bots/api#sendaudio) 上传，之后用 `file_id` 返回结果 |

远程 URL 必须是 Telegram 能直接访问的绝对 `http://` 或 `https://` 地址，并提供正确格式的文件：语音条需 OGG Opus，音频需 MP3。[inline 结果中的 URL 对用户可见](https://core.telegram.org/bots/api#inlinequeryresult)，请勿使用包含私密凭据的地址。`url_prefix` 不能包含查询参数或片段，相对音频路径也必须位于该前缀之下。

### 本地上传

本地音频需要配置 `upload_chat_id`：可以是数字聊天 ID，或具有发帖权限的频道用户名（如 `"@my_channel"`）。建议使用专用私密频道。**首次启动会向该聊天逐条发送切片**，请先确认目标聊天和语录数量。文件必须非空、不超过 50 MB，且扩展名 `.ogg` 或 `.mp3` 与所选模式一致。生成的 `file_id` 绑定到机器人本身，可在任意其他群组和私聊中复用。所有能调用机器人的用户都可以搜索并发送这些语录。

上传结果缓存在配置文件旁的 `.subquote-bot.sqlite3` 中，因此该目录必须可写。相同机器人和文件内容会复用上传结果（音频模式还按标题区分）。需要强制重新上传时，请在停机后移走缓存文件。

## 选项优先级

- token：`--token` > `BOT_TOKEN` > 配置中的 `token`。
- 上传聊天：`--upload-chat-id` > `UPLOAD_CHAT_ID` > 配置中的 `upload_chat_id`。
- 音频模式：`--audio-mode` > 配置中的 `audio_mode` > 文件扩展名。
- 样式过滤和字幕编码：提供命令行选项时覆盖配置中的值。

`--check` 会离线检查配置、语录、字幕以及本地切片的路径和大小，不需要 token 或上传聊天 ID；它不会连接 Telegram，也不会验证远程链接、token 或音频编码。
