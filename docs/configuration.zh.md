# 配置

## 语录目录文件

语录目录支持 TOML（`.toml`）、YAML（`.yaml` 或 `.yml`）和 JSON（`.json`）。其中只包含语录、字幕、音频和搜索设置，不包含机器人 token。未知字段会报错。

```toml
page_size = 10
quotes = [
    "等雨停了，我们就出发。",
    "你听，风把夏天吹回来了。",
    "窗外又下雨了。",
]
```

保存为 `config.toml` 后，可以离线检查或启动单个机器人：

```bash
uv run subquote-bot --config config.toml --check
export BOT_TOKEN='换成你的 token'
uv run subquote-bot --config config.toml
```

如果文件顶层包含 `bots` 表，则它是多机器人服务配置，详见下文“单进程运行多个机器人”。否则 `--config` 会将文件作为语录目录加载。

目录文件中的来源按以下顺序加载：

1. `quotes_file`
2. `subtitles`
3. `quotes`
4. `quotes_db`（由 `preprocess` 生成的 SQLite 语录库，通过 FTS5 按需查询，不会把全部语录加载进内存）

配置中的 `quotes_db`、`quotes_file`、`subtitles` 和相对本地音频路径均以该目录文件所在目录为基准。每条语录都会去掉首尾空白；文本文件中的空行会被跳过，完全相同的内存条目只保留一次。

### SQLite 语录数据库

数十万句规模的多番剧聚合目录使用 [`preprocess`](preprocessing.md) 生成的 `catalog.sqlite3`。既可以直接传给 `--config`（单机器人需同时提供 `BOT_TOKEN` 或 `--token`），也可以在 `bots.toml` 中直接引用；如果单机器人需要覆盖显示选项或混排手写语录，也可以在配置文件中通过 `quotes_db` 引用：

```bash
uv run subquote-bot --config anime/catalog.sqlite3 --check
export BOT_TOKEN='换成你的 token'
uv run subquote-bot --config anime/catalog.sqlite3
```

语录直接存放在 SQLite 中，启动无需全量加载进内存：关键词搜索使用 FTS5 `trigram` 索引（对 1–2 字短词自动走精确子串回退），空查询随机抽取使用主键拒绝采样（O(1) 延迟）。`catalog.sqlite3` 采用 WAL 模式，在线追加新番后无需重启机器人即可搜索。它与运行时缓存库 `subquote-bot.sqlite3` 分离，便于 `rsync` 同步新番而不覆盖服务端已缓存的 Telegram `file_id`。

### 文本来源

- `quotes_file`：一行一句的 UTF-8 文本文件（支持 BOM）。可以同时提供字幕和内联 `quotes`，文件内容排在前面。每条最长 4096 个字符。
- `quotes`：纯文本字符串或 `{ text = "..." }` 对象组成的列表。内联文本同样最长 4096 个字符。对象还可以附带可选的 `work`、`episode`、`timestamp` 来源信息，详见下文“语音与音频语录”。

### 字幕与歌词

在配置中填写 `subtitles`，可指定一个或多个 SRT、ASS 或 LRC 文件。每个字幕事件或歌词行按文件顺序生成一条语录；仅发送文本时时间戳会被忽略。多行字幕用空格连接，格式标签会被去掉，空白、ASS 注释和绘图会被跳过；LRC 中同一时间戳的多行（如双语歌词）会自动合并。

字幕编码默认自动检测（UTF-8、UTF-16、GB18030、Big5、Shift_JIS 等），可用配置中的 `subtitle_encoding` 强制指定；`preprocess` 可使用 `--subtitle-encoding`。只读取字幕不需要安装 FFmpeg。

```toml
subtitles = ["episode01.srt", "episode02.ass", "song.lrc"]
# subtitle_encoding = "gb18030"
# ASS 样式过滤（大小写不敏感通配符）
# exclude_styles = ["OP*", "ED*", "Screen*"]
```

ASS 样式过滤可在配置中使用 `include_styles` / `exclude_styles`，或在 `preprocess` 中使用 `--include-style` / `--exclude-style`。模式为大小写不敏感通配符，例如 `exclude_styles = ["OP*", "ED*", "Screen*"]` 会跳过 OP、ED 和屏幕字样式。过滤只对 ASS 生效，其他格式原样通过。如果过滤后没有 ASS 对白，报错会列出可用样式。

如需按字幕时间轴切出语音或音频，详见[预处理](preprocessing.md)。

## 机器人命令

机器人会自动注册斜杠命令，并在私聊或已加入的群组中响应。Inline 模式仍是搜索和发送语录的主要方式，命令主要用于快速使用和查看状态：

- `/start`：简短介绍和内联用法示例。
- `/help`：命令列表与搜索提示。
- `/stats`：语录、音频、来源总数以及按作品汇总的分组（最多显示 20 组）。配置 `admin_ids` 后仅这些 Telegram 用户 ID 可用；不配置则所有用户可用。
- `/works [页码]`：分页浏览所有作品分组及语录/音频数量，每页 25 组。回复附带“上一页/下一页”内联按钮，点击后原地编辑消息内容。
- `/random [关键词]`：立即发送一条随机语录，可选关键词与内联搜索语法相同。本地切片按需惰性上传；如果上传或发送失败，会退化为发送纯文本。
- `/id`：显示当前 chat ID 和你的 user ID。在机器人私聊中发送即可获取配置 `upload_chat_id` 所需的会话 ID。
- `/version`：显示当前运行的 subquote-bot 版本。

这些命令均为只读，无需额外配置。命令回复会根据用户的 Telegram 语言代码切换：`zh-*` 使用中文，其他语言以及未设置语言时默认使用英文。机器人启动时会通过 Telegram 的 `setMyCommands` 注册默认语言（英文）与 `zh` 的命令菜单；如果请求失败，命令仍可正常使用。

`admin_ids = [123456789]` 可写在语录目录配置文件中，也可写在 `bots.toml` 的单个机器人条目上。

## 单进程运行多个机器人

服务配置可以在一个进程中同时运行多个机器人，让它们共享 Python 运行时和已加载的库。格式同样是 TOML、YAML 或 JSON，顶层使用以机器人名称为键的 `bots` 表：

```toml
[bots.rain]
catalog = "rain/catalog.sqlite3"
token_env = "RAIN_BOT_TOKEN"

[bots.night]
catalog = "night/config.json"
token = "换成你的 token"
# upload_chat_id = -1001234567890
# url_prefix = "https://media.example.org/night/"
# page_size = 15
# show_source_in_message = true
# show_source_in_inline = true
```

YAML 或 JSON 中对应的是以机器人名称为键的 `bots` mapping。

每个表的键就是用于日志和错误信息的机器人名称，必须匹配 `^[A-Za-z0-9._-]+$`，且不能是 `.` 或 `..`。每个机器人表包含：

- `catalog`：语录目录配置文件或 `catalog.sqlite3` 路径，相对于服务配置所在目录；目录内部的路径仍相对于该目录所在目录。
- `token_env`（环境变量名）或 `token`（字面值）二选一。建议使用 `token_env`，避免把凭据写入配置文件。
- 可选覆盖项：`upload_chat_id`、`admin_ids`、`url_prefix`、`page_size`、`show_source_in_message`、`show_source_in_inline`（当 `catalog` 直接指向 `catalog.sqlite3` 时无需额外写一层 `config.json`）。

同一服务中的所有机器人共享服务配置文件旁的 `subquote-bot.sqlite3` 上传缓存。缓存记录按 Telegram 机器人 ID 区分，每个机器人只使用自己的 `file_id`。

运行或离线检查所有机器人：

```bash
uv run subquote-bot --config bots.toml --check
uv run subquote-bot --config bots.toml
```

上面的代码块就是最小示例。所有机器人共享一个事件循环和进程，但各自维护独立的语录目录、上传缓存和 Telegram 客户端。当 `--config` 指向多机器人配置时，不能同时使用单机器人选项 `--token` 和 `--upload-chat-id`。离线 `--check` 会验证每个目录，且不要求设置 `token_env` 指向的环境变量。

## 搜索与分页

搜索会对 Unicode 文本做大小写折叠和 NFC 规范化，因此 `STRASSE` 可以找到 `Straße`，发送时仍保留原文。用空白分隔的多个关键词须全部作为子串出现，顺序不限。匹配结果保持语录原始顺序，并在向下滚动时继续分页。

空查询会随机抽取一组 `page_size` 条语录，组内不重复；再次触发会重新抽取。`page_size` 默认为 10，可设为 1 至 50。例如 `@你的机器人用户名 雨 出发` 会匹配同时包含 `雨` 和 `出发` 的语录。

## 语音与音频语录

在 `quotes` 中使用带 `audio` 字段的对象。可在配置中将 `audio_mode` 设为 `"voice"`（语音条，`.ogg`）或 `"audio"`（音频卡片，`.mp3`）；生成切片时由 `preprocess --audio-mode` 选择格式。未指定模式时按扩展名判断：`.ogg` 为语音条，`.mp3` 为音频卡片。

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

`text` 用于搜索，并作为消息说明或 inline 标题，最长 1024 个字符；省略时使用去掉扩展名的文件名。

语录对象还可以附带可选的 `work`、`episode`、`timestamp` 字符串。它们同样参与搜索，并默认显示在 inline 搜索结果中：文本结果使用描述字段，语音条结果把来源追加到标题，音频结果使用演出者字段。最终发送的正文和消息说明默认不显示来源，以保持台词的简洁；在配置中设置 `show_source_in_message = true` 后，会以 ` · ` 分隔在正文下方追加一行斜体 HTML，例如 `<i>天气之子 · S01E02 · 00:12:34</i>`。设置 `show_source_in_inline = false` 可以隐藏 inline 结果中的来源。

消息和消息说明使用 Telegram HTML 解析模式发送，台词正文中的特殊字符会自动转义。拼接后的纯文本正文与来源信息必须符合长度上限：音频条目的消息说明最多 1024 个字符，纯文本最多 4096 个字符。`preprocess` 会自动从匹配到的媒体或字幕文件名和字幕起始时间填入这些字段；也可以在配置中直接修改或删除。

| `audio` 的值 | 处理方式 |
| --- | --- |
| 完整 HTTP(S) URL | 按 `audio_mode` 作为远程[语音条](https://core.telegram.org/bots/api#inlinequeryresultvoice)（`.ogg`）或[音频](https://core.telegram.org/bots/api#inlinequeryresultaudio)（`.mp3`）使用 |
| 配置了 `url_prefix` 的相对路径 | 拼到 `url_prefix` 下；上例会解析为 `https://media.example.org/clips/天气/rain.ogg` |
| 未配置 `url_prefix` 的相对路径，或本地绝对路径 | 相对路径以目录文件所在目录为基准，首次被 inline 查询命中时通过 [sendVoice](https://core.telegram.org/bots/api#sendvoice) / [sendAudio](https://core.telegram.org/bots/api#sendaudio) 惰性上传，之后用缓存的 `file_id` 返回结果 |

远程 URL 必须是 Telegram 能直接访问的绝对 `http://` 或 `https://` 地址，并提供正确格式的文件：语音条需 OGG Opus，音频需 MP3。[inline 结果中的 URL 对用户可见](https://core.telegram.org/bots/api#inlinequeryresult)，请勿使用包含私密凭据的地址。`url_prefix` 不能包含查询参数或片段，相对音频路径也必须位于该前缀之下。

### 本地上传

本地音频需要配置 `upload_chat_id`：可以是数字聊天 ID，或具有发帖权限的频道用户名（如 `"@my_channel"`）。高频使用时推荐设为 Bot Owner 与机器人的私聊（先向机器人发送 `/start`），因为 Telegram 对私聊的频率上限高于群组和频道（群组/频道限制约 20 条/分钟）。

**机器人启动时不会批量上传本地切片**，而是在某条语录首次被 inline 查询抽中或搜中时按需惰性上传，并配合有限并发与 single-flight 去重（并发命中同一条时只上传一次）。如果触发较长的 Telegram `RetryAfter` 限流或接近 inline 查询超时上限，机器人会优先返回本页已缓存或已上传成功的音频条；若整页一条都没就绪，则降级返回纯文本结果，避免查询超时无响应。

文件必须非空、不超过 50 MB，且扩展名 `.ogg` 或 `.mp3` 与所选模式一致。生成的 `file_id` 绑定到机器人本身，可在任意其他群组和私聊中复用。所有能调用机器人的用户都可以搜索并发送这些语录。

上传结果缓存在顶层 `--config` 文件旁的 `subquote-bot.sqlite3` 中（与目录内的 `catalog.sqlite3` 分离），因此该目录必须可写。多机器人服务配置中，所有机器人共享 `bots.toml` 旁的同一个缓存文件，记录按 Telegram 机器人 ID 区分。相同机器人和文件内容摘要会复用上传结果（SQLite 目录命中缓存时无需读盘；音频模式还按标题以及 inline 中显示的来源信息区分）。需要强制重新上传时，请在停机后移走缓存文件。

## 选项优先级

对于通过单个语录目录启动的机器人：

- token：`--token` > `BOT_TOKEN`；语录目录文件不接受 token。
- 上传聊天：`--upload-chat-id` > `UPLOAD_CHAT_ID` > 配置中的 `upload_chat_id`。
- 音频模式、样式过滤、字幕编码、`url_prefix` 和语录来源均来自配置；`preprocess` 在生成目录时接受自己的字幕、样式过滤和音频模式选项。

多机器人服务配置中，每个条目通过 `token` 或 `token_env` 解析 token，可选的 `upload_chat_id` 覆盖其目录中的设置；不能同时使用单机器人命令行覆盖项（`--token`、`--upload-chat-id`）。

`--check` 会离线检查配置、语录、字幕以及本地切片的路径和大小，不需要 token 或上传聊天 ID；它不会连接 Telegram，也不会验证远程链接、token 或音频编码。对于多机器人配置，它会检查所有目录，且不要求提供凭据环境变量。
