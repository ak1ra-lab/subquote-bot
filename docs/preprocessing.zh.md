# 预处理

## 环境要求与用法

`preprocess` 会为每条有效字幕切出一个语音或音频文件，并生成基于 SQLite 的语录目录（包含 `catalog.sqlite3` 以及分桶存放在 `clips/` 下的切片文件）。它支持同时传入一个或多个 `.srt`、`.ass`、`.lrc` 文件或目录（自动递归扫描），也支持通过声明式 `--manifest` 配置文件批量构建，并且可以对同一个 `--output` 目录**反复执行**以增量追加新番或更新已有剧集。manifest 还支持 `quote_files` 纯文本来源，以无时间戳、无音频的方式导入 SQLite。需要提取切片时 PATH 中需要 FFmpeg；语音条模式需要 `libopus`，音频卡片模式需要 `libmp3lame`。

预处理完全离线：不会发送 Telegram 消息，生成的目录文件只包含语录和媒体设置（不含 token、上传聊天 ID 或 URL 前缀）。在服务配置的 `[bots.<name>]` 条目中引用生成的 `catalog.sqlite3`（设置 `catalog = "config/anime/catalog.sqlite3"` 并提供 `token` 或 `token_env`），详见[配置](configuration.md)。

```bash
# 自动递归扫描目录中的字幕并匹配同目录媒体，输出 .ogg 语音条
uv run subquote-bot preprocess \
  --subtitles series_a/ \
  --output config/anime

# 向同一目录追加另一部番剧，指定作品名并开启 4 线程并行切片
uv run subquote-bot preprocess \
  --subtitles series_b/*.ass \
  --work "番剧 B" \
  --workers 4 \
  --output config/anime

# 只保留混合语言目录中的简体中文字幕
uv run subquote-bot preprocess \
  --subtitles series_a/ \
  --include-language chs \
  --output config/anime

# 显式指定单个媒体文件，输出 .mp3 音频卡片
uv run subquote-bot preprocess \
  --subtitles episode01.ass \
  --media episode01.mkv \
  --audio-mode audio \
  --output config/episode01

# 按声明式 manifest 重建目录，并清理已从清单中移除的来源
uv run subquote-bot preprocess \
  --manifest manifest.toml \
  --prune
```

```toml
# bots.toml
[bots.anime]
catalog = "config/anime/catalog.sqlite3"
token_env = "ANIME_BOT_TOKEN"
```

```bash
uv run subquote-bot --config bots.toml --check
```

命令每处理 50 个切片会输出一次进度，完成后打印 `Wrote <catalog.sqlite3>`。每个字幕文件按独立 SQLite 事务提交，批量处理数十上百部番剧时支持断点续跑；如果全新目录在尚未提交任何字幕前失败，会自动清理新建目录，不留残缺文件。

## 切片与目录存储方式

生成后的目录采用内容寻址 + 哈希分桶结构：

```text
config/anime/
├── catalog.sqlite3             # sources、quotes 与 FTS5 trigram 全文索引
└── clips/
    ├── 00/
    │   └── 00a1b2c3...ogg
    └── ...
```

- 切片使用 `ffmpeg -bitexact` 确定性编码并计算 SHA-256，按哈希前两位分桶保存到 `clips/<hash[:2]>/<hash>.<ext>`（256 个子目录），避免单目录文件过多；内容相同的片段自动去重，彻底消除顺序编号覆盖问题。
- `catalog.sqlite3` 中的每条语录都记录台词、来源信息、起止时间、相对路径、SHA-256 摘要和音频模式，同一目录可自由混合 `.ogg` 语音条、`.mp3` 音频卡片与纯文本剧集。
- `catalog.sqlite3` 直接在服务配置的 `[bots.<name>]` 条目中引用（`catalog = "config/anime/catalog.sqlite3"`）。`page_size`、`url_prefix`、`show_source_*`、`upload_chat_id`、`admin_ids` 等运行时设置写在机器人条目或服务配置顶层，不再需要包装配置。

生成的每条语录会携带来源信息：

- `work` 与 `episode`：使用 [Guessit](https://github.com/guessit-io/guessit) 从匹配到的媒体文件名归一化得到；没有匹配媒体时回退到字幕文件名。可通过 `--work NAME` 手动覆盖识别出的作品名。
- `timestamp`：该句台词的起始时间，格式为 `HH:MM:SS`。

生成的来源信息默认显示在 inline 搜索结果中，最终发送的正文和消息说明默认不显示。可在机器人条目或服务配置顶层设置 `show_source_in_message = true`，以 ` · ` 分隔在台词下方追加一行斜体 HTML 署名；设置 `show_source_in_inline = false` 可隐藏在 inline 结果中的来源。纯文本始终用于搜索：

```text
Le café est ouvert.

Show · S01E02 · 00:01:20
```

Telegram 不支持任意字号，因此机器人使用 HTML 解析模式发送内容，只用 `<i>` 标签包裹可选的署名行。台词与来源信息共用 Telegram 的消息说明或文本长度上限；如果拼接后超长，预处理会报错。

无效时间段（如时长为 0、起止倒置或起始为负）会输出警告并跳过。如果所有字幕都无效，不会创建输出目录。

## 声明式清单（Manifest）与 ASS 样式检视

不同字幕组对正文使用的 ASS 样式名各不相同（如 `Default`、`*Default`、`Text - CN`），而 OP/ED 卡拉 OK 特效往往有上千条事件。编写过滤规则前，可以先用 `subquote-bot styles` 快速汇总文件或目录下所有 ASS 的样式、条数与样例台词：

```bash
uv run subquote-bot styles subs/
```

为了让多部番剧的目录可复现、易于重建，可以把各部番的路径与样式配置写入 TOML、YAML 或 JSON 清单，再交给 `preprocess --manifest` 执行：

```toml
# 可选的顶层默认值，对所有 [[sources]] 生效
output = "config/anime"
include_styles = ["Default"]
# audio_mode = "voice"
# audio_track = 0

[[sources]]
subtitles = "subs/series-a"
# 继承顶层 include_styles = ["Default"]

[[sources]]
subtitles = "subs/series-b"
include_styles = ["Text - CN", "Text - CN - UP"]
work = "番剧 B"

[[sources]]
subtitles = ["subs/series-c/ep01.ass", "subs/series-c/ep02.ass"]
include_styles = [] # 显式覆盖顶层默认值，保留全部样式
```

每个 `[[sources]]` 条目必须且只能指定 `subtitles` 或 `quote_files` 之一：

- `subtitles`：字幕/歌词文件或目录，目录递归扫描 `.srt`、`.ass`、`.lrc`，可搭配 `media` 提取音频切片。
- `quote_files`：纯文本文件或目录，目录递归扫描 `.txt`，一行一句、跳过空行，使用与语录目录 `quote_files` 相同的 UTF-8/BOM、首尾空白裁剪和 4096 字符限制。每个文本文件作为独立纯文本来源写入，`work` 会应用于其中的语录；不能与 `media`、时间戳/音频、`subtitle_encoding`、ASS 样式过滤、语言过滤、路径过滤或音轨/音频模式选项同用。

```toml
[[sources]]
quote_files = "quotes/" # 递归扫描 .txt 文件
work = "纯文本"
```

清单中相对路径的 `output`、`subtitles`、`quote_files` 和 `media` 均相对于清单文件所在目录解析。命令行传入 `--output` 可覆盖清单中的 `output`；搭配 `--prune` 会删除 `catalog.sqlite3` 中不在本次运行范围内的旧来源。直接使用 `preprocess --subtitles` 仍只处理字幕输入；纯文本来源请使用 manifest。

清单中的 `output`、`subtitles`、`quote_files`、`media`（字符串和列表形式）以及命令行路径参数（如 `--manifest`、`--output`、`--subtitles`、`--media` 等）均支持 `~` 与 `~user` 路径展开。清单中的相对路径仍相对于清单文件所在目录解析，命令行相对路径仍相对于当前工作目录解析；不支持也不需要展开 `$VAR` 环境变量。路径缺失时报错会显示展开后的实际路径，便于排查。

### 字幕路径筛选

语言筛选无法区分正片与同语言的额外内容（如预告、特典、MV 等）。可以在顶层或来源级配置通用的字幕路径筛选，直接指向整个目录并按模式保留或排除候选字幕文件，无需写死任何作品、字幕组或目录名称：

- `include_paths`：仅保留至少匹配一个 glob 模式的字幕文件；空列表表示不启用包含筛选。
- `exclude_paths`：排除匹配任意一个 glob 模式的字幕文件；排除优先于包含。

来源未填写或设为 `null` 时继承顶层配置；来源显式写 `[]` 会把顶层的 `include_paths` 或 `exclude_paths` 清空为“不过滤”。两个列表都为空时不做任何路径过滤，保持原有行为不变。

匹配规则：

- 目录型 `subtitles` 输入会计算候选文件相对于该输入目录的 POSIX 相对路径（使用 `/` 分隔），例如 `Web Preview/ep01.chs.ass`、`Bonus/extra.chs.ass`；显式文件型输入只使用文件名 basename。basename 始终可用于匹配。
- 不含 `/` 的模式可匹配任意子目录中的 basename（如 `*.lrc`、`*Preview*`）；含 `/` 的模式匹配完整相对路径（如 `Web Preview/*`、`Bonus/*`、`Preview*/**`）。
- `*` 匹配单个路径段内任意字符，`?` 匹配单个路径段内单个字符，`[abc]` / `[a-z]` 为字符类（`[!abc]` / `[^abc]` 表示取反）。`**` 匹配零个或多个路径段：`**/Bonus/**` 同时匹配 `Bonus/a.ass` 与 `X/Bonus/a.ass`，`Preview*/**` 匹配任意层级的预览目录内容。
- 路径与模式统一做 Unicode NFC 规范化，默认大小写敏感（遵循实际文件路径）。匹配基于展开后的用户可见路径，而不是解析后的绝对真实路径，因此符号链接路径按输入写法匹配。

路径过滤在递归展开路径之后、语言过滤/内容检测、媒体匹配、重复字幕文件名检查、字幕读取、cue 提取与哈希计算之前执行。被路径排除的文件不会触发语言内容检测读取，也不会参与重名冲突检查；媒体文件不参与路径过滤。路径过滤和语言过滤组合后如果某个来源没有任何剩余字幕文件，预处理会抛出清晰错误，信息包含作品/来源上下文、路径与语言过滤配置、检测策略和原始 `subtitles` 输入。

```toml
# 用于指向包含正片和额外内容的整个目录的通用清单
output = "~/config/anime"
include_languages = ["zh-Hans"]
exclude_paths = ["Preview*/**", "Web Preview/*", "Bonus/*", "MV/*", "SP/*"]

[[sources]]
subtitles = "~/media/anime/show-a"
work = "番剧 A"

[[sources]]
subtitles = "~/media/anime/show-b"
include_paths = ["Season01/*"] # 白名单保留正片路径
exclude_paths = [] # 对该来源清空顶层排除规则
```

命令行提供可重复/多值的 `--include-path` 与 `--exclude-path`，语义与清单字段一致，且不能与 `--manifest` 同时使用：

```bash
uv run subquote-bot preprocess \
  --subtitles ~/media/anime/show-a \
  --include-language zh-Hans \
  --exclude-path "Preview*/**" "Bonus/*" "MV/*" \
  --output ~/config/anime
```

### 字幕语言筛选

当同一目录下混合了多个语言版本（例如 `episode.chs.ass` 与 `episode.cht.ass`）时，可以通过清单字段及对应的命令行选项直接按语言筛选文件，无需逐个列出字幕文件。顶层与每个来源均支持以下配置：

- `include_languages`：只保留至少匹配列表中一种语言的文件；空列表表示不启用包含筛选。
- `exclude_languages`：排除匹配列表中任意一种语言的文件；排除优先于包含。
- `language_detection`：`"auto"`（默认）、`"filename"` 或 `"content"`。

来源未填写或设为 `null` 的字段继承顶层配置；来源显式写 `include_languages = []` 或 `exclude_languages = []` 会把顶层配置清空为“不过滤”。`language_detection` 只接受三个枚举值（没有空列表形式），来源级取值会覆盖顶层值。

```toml
# 用于混合语言字幕目录的通用清单
output = "~/config/anime"
include_languages = ["zh-Hans"]

[[sources]]
subtitles = "~/media/anime/show-a" # 递归展开目录，并按语言筛选
work = "番剧 A"

[[sources]]
subtitles = "~/media/anime/show-b"
include_languages = ["chs", "jpn"] # 别名会自动归一化
exclude_languages = ["eng"] # 排除优先于包含

[[sources]]
subtitles = "~/media/anime/show-c"
include_languages = [] # 对该来源清空顶层筛选
```

语言标签在 Unicode NFC 规范化后按大小写不敏感、独立分隔词元的方式匹配，不做容易误伤标题的简单子串匹配。标签可来自文件名主干（如 `.chs.ass`、`name-chs.ass`、`chs_annotated.ass`、`chs_min_caption.ass`、`.jpn.lrc`、`.chi.2.ass` 等后缀或变体），也可来自父目录名（如 `chs/`、`BD_chs/`、`TV_cht/`）。复合标签（`chs&jap`、`jpsc`、`chs_cht`）按“包含其中这些语言标签的集合”处理：包含筛选匹配任意一项即可，排除筛选匹配任意一项即排除。

| 语言 | 常见标签与别名 |
| --- | --- |
| 简体中文 | `chs`、`sc`、`zhs`、`zh-Hans`、`zh_cn`、`zh-cn`、`zh-sg`、`gb`、`cn` |
| 繁体中文 | `cht`、`tc`、`zht`、`zh-Hant`、`zh_tw`、`zh-tw`、`zh-hk`、`big5`、`tw` |
| 中文（通用） | `zh`、`chi`、`zho` |
| 日文 | `ja`、`jp`、`jpn`、`jap` |
| 韩文 | `ko`、`kor`、`kr` |
| 英文 | `en`、`eng`、`en-us`、`en-gb` |
| 法文 / 德文 / 西班牙文 | `fr`/`fra`/`fre`、`de`/`deu`/`ger`、`es`/`spa` |
| 俄文 / 阿拉伯文 | `ru`/`rus`、`ar`/`ara` |
| 葡萄牙文 / 意大利文 | `pt`/`por`、`it`/`ita` |

三种检测策略含义如下：

- `"filename"`：只使用文件名与父目录标签，不读取字幕内容。
- `"content"`：忽略文件名/路径标签，读取 `.srt`、`.ass`、`.lrc` 解码后的可见文本，依据 Unicode 脚本统计启发式（汉字、平假名/片假名、谚文、拉丁字母、西里尔字母、阿拉伯字母等）检测语言。字幕文件编码（UTF-8、GBK、Big5 等）绝不会作为语言判断依据。每个文件可返回多种语言（例如中英双语），结果确定且可复现；文本过短或仅有符号时视为未识别。
- `"auto"`（默认）：优先使用文件名/路径标签；未识别出任何标签时才回退到内容检测。

内容检测能识别常见语言族，包括中文 `zh`、含假名的日文 `ja`、韩文 `ko`、英文/拉丁字母 `en`、西里尔俄文 `ru`、阿拉伯文 `ar` 等。它不会对简体与繁体中文伪造高置信度区分，内容检测得到的中文统一报告为通用 `zh`，简繁区分主要依赖文件名或目录标签。通用 `zh` 与 `zh-Hans` / `zh-Hant` 筛选兼容，因此未标记文件通过内容识别为中文时可以满足 `include_languages = ["zh-Hans"]`，不会出现永远无法匹配的情况。不含足够假名的全汉字日文可能被归类为中文。

未识别到语言的文件行为明确：没有启用 `include_languages` 时保留（除非匹配排除项）；只配置 `exclude_languages` 且未匹配排除项时保留；配置了非空 `include_languages` 时，所选策略识别不出语言即视为不匹配而排除。

语言过滤发生在路径过滤之后，媒体匹配、重复字幕文件名检查、字幕读取、cue 提取与哈希计算之前。被过滤掉的字幕不会被解析，媒体文件不参与语言过滤。如果某个来源过滤后没有任何剩余字幕文件，预处理会抛出清晰错误，信息包含作品/来源上下文、语言过滤器、检测策略与原始 `subtitles` 输入。

命令行提供可重复/多值的 `--include-language`、`--exclude-language` 以及 `--language-detection`，语义与清单字段一致，且不能与 `--manifest` 同时使用。

## 增量追加与重复执行

`catalog.sqlite3` 会按经 Unicode 规范化的来源文件名（`subtitle_name` 也保存文本文件名）记录每个来源文件的 SHA-256、媒体快速指纹以及预处理参数：

- **字幕、媒体与参数均未变化**：直接跳过该集，不调用 FFmpeg；即使把字幕移动到其他父目录也不会重复导入。
- **仅修改字幕文本、ASS 样式过滤、路径筛选、语言筛选或 `--work`**（媒体、音轨和音频模式未变）：按 `(start, end)` 时间段直接复用磁盘已有切片，跳过 FFmpeg，仅在单事务内原子替换该集语录。`include_paths`、`exclude_paths`、`include_languages`、`exclude_languages` 与 `language_detection` 都会计入参数哈希。
- **新增剧集或新番剧**：直接追加写入 `catalog.sqlite3`，不影响已有数据；由于使用 WAL 模式，运行中的机器人无需重启即可搜到新追加的语录。
- **`--prune`**：移除数据库中不在本次运行内的旧来源（适合搭配 `--manifest` 做声明式重建）。
- **`--force`**：忽略指纹缓存，强制重新切片并更新。
- **`--workers N`**：使用 `N` 个并发线程执行 FFmpeg 切片，大幅加快多部番剧处理速度。

## 管理大型目录

可使用 `subquote-bot catalog` 查看统计、删除指定番剧或清理孤儿切片。`--catalog` 可直接传入目录路径或 `catalog.sqlite3`：

```bash
# 按作品汇总剧集数、语录数和音频数
uv run subquote-bot catalog stats --catalog config/anime

# 列出每个已导入字幕的来源、计数与元数据，快速确认导入情况
uv run subquote-bot catalog sources --catalog config/anime
uv run subquote-bot catalog sources --catalog config/anime --work "番剧 A"

# 校验数据库完整性、FTS 索引、计数与本地切片文件/摘要
uv run subquote-bot catalog verify --catalog config/anime

# 导出全部或指定作品/来源为 JSON 或可读纯文本报告
uv run subquote-bot catalog export --catalog config/anime --format txt --output anime.txt
uv run subquote-bot catalog export --catalog config/anime --work "番剧 A" --output show-a.json
uv run subquote-bot catalog export --catalog config/anime --format jsonl --output quotes.jsonl
uv run subquote-bot catalog export --catalog config/anime --source "ep01.ass" --format txt

# 删除整部作品（或用 --source "<字幕文件名>" 删除单集字幕）
uv run subquote-bot catalog remove --catalog config/anime --work "旧番"

# 预览并清理未被 quotes 引用的孤儿切片，同时压缩 FTS5 与 SQLite
uv run subquote-bot catalog gc --catalog config/anime --dry-run
uv run subquote-bot catalog gc --catalog config/anime --vacuum
```

`catalog sources` 会为每个已导入字幕输出一行（作品、集数、媒体文件名、音频模式、语录/音频计数与更新时间），无需直接打开 SQLite 即可最快确认导入结果。

`catalog verify` 会校验 SQLite 与 FTS5 索引完整性、来源 `quote_count` 是否与实际语录数一致、孤儿语录、缺失的本地切片文件以及切片 SHA-256 摘要是否匹配；远程 URL 会跳过。校验失败时会列出全部问题并以状态码 1 退出。

`catalog export` 默认输出到标准输出。省略 `--format` 时会根据 `--output` 扩展名（`.json`、`.jsonl`/`.ndjson` 或 `.txt`）推断格式，没有扩展名或输出到标准输出时默认为纯文本。JSON 导出包含 `schema_version`、`totals`、来源元数据以及每条语录的全部字段（包括时间戳和音频路径）；JSONL 每行输出一个 `{"source": ..., "quote": ...}` 对象，便于流式或脚本处理；纯文本导出包含总计、`=== Work: ... ===` 与 `Source: ...` 来源信息头、带集数/时间前缀的编号台词行以及音频路径。导出用于查看、备份或脚本处理，并非可直接重新导入的清单；可复现重建请使用 `preprocess --manifest`。

更新或删除字幕来源时不会即时删除 `clips/` 下的文件，以免影响共享哈希或正在运行的机器人；需要回收磁盘空间时显式执行 `catalog gc` 即可。

## 匹配媒体文件

省略 `--media` 时，会像播放器一样在字幕同目录匹配视频或音频文件：

1. 精确同名（经过 Unicode 规范化和大小写折叠）。
2. 去掉末尾以点分隔的后缀后同名，例如 `Show.E03.chs` 匹配 `Show.E03.mkv`。
3. 以媒体名为前缀，例如 `Anime - 01 [1080p]` 匹配 `Anime - 01 [1080p]_chs.lrc`。
4. 剥离已知语言后缀（如 `.zh-Hans.forced`、`.chs`）后反向按前缀匹配，例如 `Show.E03.chs.srt` 匹配 `Show.E03.1080p.BluRay.mkv`。

找不到对应媒体时会输出警告，该字幕退化为仅提取纯文本；多个候选冲突时会报错并提示用 `--media` 指定。

字幕和媒体分目录存放时，可把 `--media` 设为媒体所在目录或文件列表，显式传入时要求每个字幕都能匹配。路径不存在、字幕未匹配或候选冲突都会报错。单个字幕配单个媒体文件时会直接配对。

预处理前可用 `--include-style` / `--exclude-style`（大小写不敏感通配符，与配置中的 `include_styles` / `exclude_styles` 一致）保留或跳过指定 ASS 样式。

## 音频模式与音轨选择

- `--audio-mode voice`（默认）：生成单声道 48 kHz Opus `.ogg`，以 Telegram 语音条发送。
- `--audio-mode audio`：生成 `.mp3`，以音乐播放器卡片发送。
- `--audio-track N`：按从 0 开始的音轨序号选择音轨，默认为 `0`；`--audio-track 1` 选择第二条音轨。

## 本地上传与公开外链

目录中始终保存相对于 `catalog.sqlite3` 的路径（如 `clips/ab/<sha256>.ogg`），整个目录可直接打包、`rsync` 同步或挂载到容器中。纯文本预处理同样写入 `catalog.sqlite3`，不创建 `clips/` 目录。

本地切片运行时需要上传聊天。可在服务配置顶层设置 `upload_chat_id` 默认值，也可在机器人条目上覆盖。**机器人启动时不会全量上传切片**，而是在某条语录首次被 inline 查询抽中或搜中时按需惰性上传，并将 Telegram `file_id` 缓存在 `subquote-bot.sqlite3` 中；聊天建议和缓存行为见[配置](configuration.md)中的本地上传部分。

```toml
# bots.toml
upload_chat_id = -1001234567890

[bots.anime]
catalog = "config/anime/catalog.sqlite3"
token_env = "ANIME_BOT_TOKEN"
```

```bash
uv run subquote-bot --config bots.toml
```

如需自行托管切片，后续在机器人条目或服务配置顶层加上 `url_prefix = "https://media.example.org/anime/"` 即可。`clips/ab/<sha256>.ogg` 会解析为 `https://media.example.org/anime/clips/ab/<sha256>.ogg`（基于内容哈希，天然适合 CDN 长缓存）。将 `clips/` 发布到该地址下，`catalog.sqlite3` 保留在本地即可。
