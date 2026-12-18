# 配置

## 服务配置

`run --config CONFIG` 始终加载 TOML、YAML 或 JSON 格式的服务配置。服务配置包含可选的顶层运行时默认值，以及以机器人名称为键的 `bots` 表。单机器人就是只有一个条目的服务配置；语录内容放在独立的语录配置文件或 SQLite 语录库中。

```toml
# 可选的顶层运行时默认值，单个机器人条目可以覆盖
# upload_chat_id = -1001234567890
# url_prefix = "https://media.example.org/clips/"
# page_size = 10
# admin_ids = [123456789]
# show_source_in_message = false
# show_source_in_inline = true

[bots.rain]
catalog = "rain/catalog.toml"   # 或 "rain/catalog.sqlite3"
token_env = "RAIN_BOT_TOKEN"    # 或 token = "replace-me"
```

每个 `bots.<name>` 条目包含：

- `catalog`：语录内容配置文件或 `catalog.sqlite3` 数据库路径，相对于服务配置文件所在目录。语录配置文件内部的路径仍相对于该语录配置文件。
- `token_env`（环境变量名）或 `token`（字面值）二选一。凭据不要写进语录内容文件；推荐使用 `token_env`。
- 可选的运行时覆盖字段：`upload_chat_id`、`admin_ids`、`url_prefix`、`page_size`（1–50）、`show_source_in_message`、`show_source_in_inline`。它们覆盖同名顶层默认值。内置默认值为 `page_size = 10`、`admin_ids = []`、`show_source_in_message = false`、`show_source_in_inline = true`，默认没有 `upload_chat_id` 和 `url_prefix`。

机器人名称必须匹配 `^[A-Za-z0-9._-]+$`，且不能是 `.` 或 `..`。未知字段会报错。同一个服务中的机器人共享事件循环和进程，但各自维护独立的语录目录和 Telegram 客户端。运行或校验所有机器人：

```bash
uv run subquote-bot --config bots.toml --check
uv run subquote-bot --config bots.toml
```

`--check` 会离线校验所有语录目录，不要求设置 `token_env` 指向的环境变量；不会连接 Telegram，也不会验证 token、远程链接或音频编码。当选项位于最前面时可以省略 `run` 子命令，因此 `subquote-bot --config bots.toml` 与 `subquote-bot run --config bots.toml` 等价。

同一个服务中的所有机器人共享服务配置文件旁的 `subquote-bot.sqlite3` 上传缓存，缓存记录按 Telegram 机器人 ID 区分，因此每个机器人只使用自己的 `file_id`。服务配置文件所在目录必须可写。

## 语录内容文件

语录配置文件支持 TOML（`.toml`）、YAML（`.yaml` 或 `.yml`）和 JSON（`.json`）。其中只包含语录来源和内容解析设置；不接受 token、运行时设置或 `quotes_db`，未知字段会报错。

```toml
quote_files = ["quotes/rain.txt"]   # 字符串或列表，文件或目录
subtitles = ["subs/episode01.ass"]  # 字符串或列表，文件或目录
quotes = [
    "等雨停了，我们就出发。",
    { text = "你听，风把夏天吹回来了。", work = "天气之子" },
]
# subtitle_encoding = "gb18030"
# include_styles = ["Default"]
# exclude_styles = ["OP*", "ED*", "Screen*"]
# audio_mode = "voice"
```

语录来源按以下顺序加载：

1. `quote_files`
2. `subtitles`
3. `quotes`

每条语录都会去掉首尾空白；文本文件中的空行会被跳过，完全相同的内存条目只保留一次。

### 文本文件

`quote_files` 接受单个路径或路径列表。每个路径可以是文件或目录；目录会按排序顺序递归扫描 `.txt` 文件。显式路径保持输入顺序，重复解析到同一文件时只读取一次。文件为 UTF-8（支持 BOM），一行一句，每条最长 4096 个字符；相对路径以语录配置文件所在目录为基准。`preprocess` manifest 使用相同字段和路径展开规则，因此纯文本既可以作为小型内存目录直接运行，也可以导入大型 SQLite 目录。

### 字幕与歌词

`subtitles` 接受单个路径或路径列表。每个路径可以是 SRT、ASS 或 LRC 文件，也可以是按这些扩展名递归扫描的目录。显式路径保持输入顺序；目录匹配结果按排序顺序处理，重复解析路径只读取一次。每个字幕事件或歌词行按文件顺序生成一条语录；仅发送文本时时间戳会被忽略。多行字幕用空格连接，格式标签会被去掉，空白、ASS 注释和绘图会被跳过；LRC 中同一时间戳的多行（如双语歌词）会自动合并。

字幕编码默认自动检测（UTF-8、UTF-16、GB18030、Big5、Shift_JIS 等），可用配置中的 `subtitle_encoding` 强制指定。只读取字幕不需要安装 FFmpeg。

ASS 样式过滤使用大小写不敏感通配符：`exclude_styles = ["OP*", "ED*", "Screen*"]` 会跳过 OP、ED 和屏幕字样式，`include_styles` 只保留匹配样式。过滤只对 ASS 生效，其他格式原样通过；如果过滤后没有 ASS 对白，报错会列出可用样式。如需按字幕时间轴切出语音或音频，详见[预处理](preprocessing.md)。

### 内联语录

`quotes` 是由纯文本字符串或对象组成的列表，对象可带有 `text`、`audio`、`work`、`episode`、`timestamp` 字段。文本条目最长 4096 个字符。对象可以附带来源信息，用于署名和搜索，详见下文“语音与音频语录”。

### 目录音频模式

语录内容文件中的 `audio_mode` 可以是 `"voice"`（语音条，`.ogg`）或 `"audio"`（音频卡片，`.mp3`）。未配置时由文件扩展名决定：`.ogg` 为语音条，`.mp3` 为音频卡片。`preprocess --audio-mode` 在生成切片时选择格式。`url_prefix` 属于服务配置的运行时设置，不是语录内容字段。

## SQLite 语录目录

数十万句规模的多番剧聚合目录使用 [`preprocess`](preprocessing.md) 生成的 SQLite 数据库。直接在机器人条目中引用 `catalog.sqlite3`，不再需要包装配置或 `quotes_db` 字段：

```toml
[bots.anime]
catalog = "anime/catalog.sqlite3"
token_env = "ANIME_BOT_TOKEN"
page_size = 20
url_prefix = "https://media.example.org/anime/"
# upload_chat_id = -1001234567890
```

语录直接存放在 SQLite 中，启动无需全量加载进内存：关键词搜索使用 FTS5 `trigram` 索引（对 1–2 字短词自动走精确子串回退），空查询随机抽取使用主键拒绝采样（O(1) 延迟）。`catalog.sqlite3` 采用 WAL 模式，通过 `preprocess` 在线追加新番后无需重启机器人即可搜索。它与运行时缓存库 `subquote-bot.sqlite3` 分离，便于同步新番而不覆盖服务端已缓存的 Telegram `file_id`。

机器人的 `catalog` 要么是内存加载的语录内容文件，要么是 SQLite 语录库，两种后端不再混排。运行时覆盖项写在机器人条目（或服务配置顶层），同一个 SQLite 目录可以被多个机器人共享并使用不同的显示和上传设置。如需向大型 SQLite 目录加入手写或纯文本语录，请把它们放进 `preprocess` manifest 后重建数据库。

目录管理命令只接受目录路径或 SQLite 数据库文件：

```bash
uv run subquote-bot catalog stats --catalog config/anime
uv run subquote-bot catalog verify --catalog config/anime/catalog.sqlite3
```

## 机器人命令

机器人会自动注册斜杠命令，并在私聊或已加入的群组中响应。Inline 模式仍是搜索和发送语录的主要方式，命令主要用于快速使用和查看状态：

- `/start`：简短介绍、内联用法示例和仓库地址。
- `/help`：命令列表、搜索提示和仓库地址。
- `/stats`：语录、音频、来源总数以及按作品汇总的分组（最多显示 20 组）。配置 `admin_ids` 后仅这些 Telegram 用户 ID 可用；不配置则所有用户可用。
- `/works [页码]`：分页浏览所有作品分组及语录/音频数量，每页 25 组。回复附带“上一页/下一页”内联按钮，点击后原地编辑消息内容。
- `/random [关键词]`：立即发送一条随机语录，可选关键词与内联搜索语法相同。本地切片按需惰性上传；如果上传或发送失败，会退化为发送纯文本。
- `/id`：显示当前 chat ID 和你的 user ID。在机器人私聊中发送即可获取配置 `upload_chat_id` 所需的会话 ID。
- `/version`：显示当前运行的 subquote-bot 版本和仓库地址。

这些命令均为只读，无需额外配置。命令回复会根据用户的 Telegram 语言代码切换：`zh-*` 使用中文，其他语言以及未设置语言时默认使用英文。机器人启动时会通过 Telegram 的 `setMyCommands` 注册默认语言（英文）与 `zh` 的命令菜单；如果请求失败，命令仍可正常使用。

`admin_ids = [123456789]` 可写在服务配置顶层作为默认值，也可写在 `[bots.<name>]` 条目上。

## 搜索与分页

搜索支持 Unicode 大小写折叠和 NFC 规范化，因此 `STRASSE` 可以匹配 `Straße`，发送时仍保留原文。以空白分隔的关键词必须全部作为子串出现，顺序任意。匹配结果保持目录中的原始顺序，并在滚动时分页。

空查询会随机抽取一组 `page_size` 条语录，组内不重复；再次触发会重新抽取。`page_size` 默认为 10，可在服务配置顶层或机器人条目上设为 1 至 50。例如 `@你的机器人用户名 雨 出发` 会匹配同时包含 `雨` 和 `出发` 的语录。

## 语音与音频语录

在语录内容文件的 `quotes` 中使用带 `audio` 字段的对象：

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

`text` 用于搜索，并作为消息说明或 inline 标题，音频条目最长 1024 个字符。省略时使用去掉扩展名的文件名。

语录对象还可以附带可选的 `work`、`episode`、`timestamp` 字符串。它们同样参与搜索，并默认显示在 inline 搜索结果中：文本结果使用描述字段，语音条结果把来源追加到标题，音频结果使用演出者字段。最终发送的正文和消息说明默认不显示来源；在机器人条目或服务配置顶层设置 `show_source_in_message = true` 后，会以 ` · ` 分隔在正文下方追加一行斜体 HTML，例如 `<i>天气之子 · S01E02 · 00:12:34</i>`。设置 `show_source_in_inline = false` 可以隐藏 inline 结果中的来源。

消息和说明使用 Telegram HTML 解析模式，并对语录文本做必要的转义。格式化后的文本与元数据必须不超过音频条目 1024 字符、文本条目 4096 字符的上限。`preprocess` 会根据匹配到的媒体或字幕文件名以及字幕开始时间填充这些字段，也可以在目录中手动修改或删除。

| `audio` 值 | 用法 |
| --- | --- |
| 完整 HTTP(S) URL | 按 `audio_mode` 作为远程[语音条](https://core.telegram.org/bots/api#inlinequeryresultvoice)（`.ogg`）或[音频](https://core.telegram.org/bots/api#inlinequeryresultaudio)（`.mp3`）使用 |
| 配置了 `url_prefix` 的相对路径 | 拼到 `url_prefix` 下；上例会解析为 `https://media.example.org/clips/天气/rain.ogg` |
| 未配置 `url_prefix` 的相对路径，或本地绝对路径 | 相对路径以语录配置文件所在目录为基准，首次被 inline 查询命中时通过 [sendVoice](https://core.telegram.org/bots/api#sendvoice) / [sendAudio](https://core.telegram.org/bots/api#sendaudio) 惰性上传，之后用缓存的 `file_id` 返回结果 |

远程 URL 必须是 Telegram 能直接访问的绝对 `http://` 或 `https://` 地址，并提供正确格式的文件：语音条需 OGG Opus，音频需 MP3。[inline 结果中的 URL 对用户可见](https://core.telegram.org/bots/api#inlinequeryresult)，请勿使用包含私密凭据的地址。`url_prefix` 不能包含查询参数或片段，相对音频路径也必须位于该前缀之下。SQLite 目录中的相对切片路径相对于 `catalog.sqlite3` 所在目录解析（配置了 `url_prefix` 时则拼到该前缀下）。

### 本地上传

本地音频需要配置 `upload_chat_id`：可以是数字聊天 ID，或具有发帖权限的频道用户名（如 `"@my_channel"`）。可在服务配置顶层设置默认值，也可在每个机器人条目上设置。高频使用时推荐设为 Bot Owner 与机器人的私聊（先向机器人发送 `/start`），因为 Telegram 对私聊的频率上限高于群组和频道（群组/频道限制约 20 条/分钟）。

**机器人启动时不会全量上传切片**，而是在某条语录首次被 inline 查询抽中或搜中时按需惰性上传，并带有并发限制和同一文件去重，保证并发查询只上传一次。如果 Telegram 返回较长的 `RetryAfter` 洪水等待，或一页内容超出 inline 查询响应预算，机器人会立即返回本页已缓存或已上传的条目；如果还没有任何音频就绪，则退化为纯文本结果，避免 inline 查询过期。

文件必须非空、不超过 50 MB，并使用与所选模式匹配的 `.ogg` 或 `.mp3`。生成的 `file_id` 绑定到该机器人，可在任意群组或私聊复用。所有能查询机器人的用户都可以搜索并发送这些语录。

上传结果缓存在服务配置文件旁的 `subquote-bot.sqlite3` 中（与目录内的 `catalog.sqlite3` 分离），因此该目录必须可写。一个服务配置中的所有机器人共享同一个缓存文件，记录按 Telegram 机器人 ID 区分。相同机器人和文件内容摘要会复用上传结果（SQLite 目录命中缓存时无需读盘；音频模式还按标题以及 inline 中显示的来源信息区分）。需要强制重新上传时，请在停机后移走缓存文件。服务配置拥有所有机器人和上传缓存。

## 选项优先级

- token 只来自每个 `[bots.<name>]` 条目：`token_env` 或 `token` 二选一。不存在隐式 `BOT_TOKEN` 环境变量回退，也没有命令行 token 选项。
- 运行时设置按机器人解析：机器人条目值 > 服务配置顶层值 > 内置默认值。适用于 `upload_chat_id`、`admin_ids`、`url_prefix`、`page_size`、`show_source_in_message`、`show_source_in_inline`。
- 语录来源、`subtitle_encoding`、ASS 样式过滤和目录 `audio_mode` 来自语录内容文件；`preprocess` 在生成 SQLite 目录时接受自己的字幕、样式过滤和音频模式选项。
- `--check` 离线校验服务配置及其引用的所有语录目录，不需要设置 token 环境变量、token 或 upload chat ID，也不会验证远程链接或音频编码。
