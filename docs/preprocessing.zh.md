# 预处理

## 环境要求与用法

`preprocess` 会为每条有效字幕切出一个语音或音频文件，并生成可直接运行的配置目录。它支持同时传入一个或多个 `.srt`、`.ass` 或 `.lrc` 文件（可配合 shell glob），并将所有切片合并输出到同一份 `config.json`。需要 PATH 中有 FFmpeg；语音条模式需要 `libopus`，音频卡片模式需要 `libmp3lame`。

预处理完全离线：不会发送 Telegram 消息，生成的目录文件只包含语录和媒体设置（不含 token、上传聊天 ID 或 URL 前缀）。单机器人可直接配合 `BOT_TOKEN` 或 `--token` 使用该目录，也可以在多机器人服务配置中引用它。输出目录必须尚不存在或为空。

```bash
# 自动匹配每集字幕同目录下的媒体，输出 .ogg 语音条
uv run subquote-bot preprocess \
  --subtitles episodes/*.ass \
  --output config/series

# 显式指定单个媒体文件，输出 .mp3 音频卡片
uv run subquote-bot preprocess \
  --subtitles episode01.ass \
  --media episode01.mkv \
  --audio-mode audio \
  --output config/episode01

uv run subquote-bot --config config/series/config.json --check
```

命令每处理 50 个切片会输出一次进度，完成后打印 `Wrote <config.json>`。所有切片和 `config.json` 会先写入临时目录，全部成功后才发布到输出目录，失败时不会留下残缺文件。

## 切片的生成方式

每条有效字幕对应一个切片文件，如 `clips/000001.ogg` 或 `clips/000001.mp3`，按输入顺序编号。不同时间的相同台词会保留各自的录音。时间戳需与媒体对齐：程序直接跳到指定音轨截取对应片段，包含配乐和环境音。

生成的每条语录还会携带来源信息：

- `work` 与 `episode`：使用 [Guessit](https://github.com/guessit-io/guessit) 从匹配到的媒体文件名归一化得到；没有匹配媒体时回退到字幕文件名。例如 `Show.S01E02.1080p.mkv` 会得到 `work = "Show"`、`episode = "S01E02"`，`Anime - 01 [1080p].wav` 会得到 `work = "Anime"`、`episode = "E01"`。
- `timestamp`：该句台词的起始时间，格式为 `HH:MM:SS`。

这些字段会写入 `config.json`，仅含文本的输出也一样：

```json
{
  "text": "Le café est ouvert.",
  "audio": "clips/000001.ogg",
  "work": "Show",
  "episode": "S01E02",
  "timestamp": "00:01:20"
}
```

生成的来源信息默认显示在 inline 搜索结果中，最终发送的正文和消息说明默认不显示。可在目录配置中设置 `show_source_in_message = true`，以 ` · ` 分隔在台词下方追加一行斜体 HTML 署名；设置 `show_source_in_inline = false` 可隐藏在 inline 结果中的来源。纯文本始终用于搜索：

```text
Le café est ouvert.

Show · S01E02 · 00:01:20
```

Telegram 不支持任意字号，因此机器人使用 HTML 解析模式发送内容，只用 `<i>` 标签包裹可选的署名行。台词与来源信息共用 Telegram 的消息说明或文本长度上限；如果拼接后超长，预处理会报错。

无效时间段（如时长为 0、起止倒置或起始为负）会输出警告并跳过。如果所有字幕都无效，不会创建输出目录。FFmpeg 完全取不到音频时会停止，并保留原有文件。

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

生成的配置始终使用相对于 `config.json` 的路径（如 `clips/000001.ogg`），整个输出目录可直接打包移动或挂载到容器中。只有纯文本时仍会写出包含 `text` 和来源信息的语录对象，不创建 `clips/` 目录。

本地切片启动时需要上传聊天。单机器人可在启动时通过 `--upload-chat-id` 或环境变量 `UPLOAD_CHAT_ID` 传入（优先级：`--upload-chat-id` > `UPLOAD_CHAT_ID` > 配置中的 `upload_chat_id`），也可以在配置中保存 `upload_chat_id`。多机器人服务配置中，在机器人条目上设置 `upload_chat_id`。首次启动会逐条上传切片并缓存 Telegram `file_id`；聊天要求和缓存行为见[配置](configuration.md)中的本地上传部分。

```bash
uv run subquote-bot --config config/series/config.json --upload-chat-id -1001234567890
```

如需自行托管切片，后续在配置中加上 `url_prefix = "https://media.example.org/episode01/"` 即可。`clips/000001.ogg` 这样的条目会解析为 `https://media.example.org/episode01/clips/000001.ogg`。将输出目录连同 `clips/` 子目录发布到该地址下，`config.json` 保留在本地即可。
