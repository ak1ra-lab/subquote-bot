# 预处理

## 环境要求与用法

`preprocess` 会为每条有效字幕切出一个语音或音频文件，并生成可直接运行的配置目录。它支持同时传入一个或多个 `.srt`、`.ass` 或 `.lrc` 文件（可配合 shell glob），并将所有切片合并输出到同一份 `config.json`。需要 PATH 中有 FFmpeg；语音条模式需要 `libopus`，音频卡片模式需要 `libmp3lame`。

预处理完全离线：不会发送 Telegram 消息，也不会把环境变量中的 token 写入生成的配置。输出目录必须尚不存在或为空。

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

每条有效字幕对应一个切片文件，如 `clips/000001.ogg` 或 `clips/000001.mp3`，按输入顺序编号。字幕原文用作搜索内容和消息说明。不同时间的相同台词会保留各自的录音。时间戳需与媒体对齐：程序直接跳到指定音轨截取对应片段，包含配乐和环境音。

无效时间段（如时长为 0、起止倒置或起始为负）会输出警告并跳过。如果所有字幕都无效，不会创建输出目录。FFmpeg 完全取不到音频时会停止，并保留原有文件。

## 匹配媒体文件

省略 `--media` 时，会像播放器一样在字幕同目录匹配视频或音频文件：

1. 精确同名（经过 Unicode 规范化和大小写折叠）。
2. 去掉末尾以点分隔的后缀后同名，例如 `Show.E03.chs` 匹配 `Show.E03.mkv`。
3. 以媒体名为前缀，例如 `Anime - 01 [1080p]` 匹配 `Anime - 01 [1080p]_chs.lrc`。
4. 剥离已知语言后缀（如 `.zh-Hans.forced`、`.chs`）后反向按前缀匹配，例如 `Show.E03.chs.srt` 匹配 `Show.E03.1080p.BluRay.mkv`。

找不到对应媒体时会输出警告，该字幕退化为仅提取纯文本；多个候选冲突时会报错并提示用 `--media` 指定。

字幕和媒体分目录存放时，可把 `--media` 设为媒体所在目录或文件列表，显式传入时要求每个字幕都能匹配。路径不存在、字幕未匹配或候选冲突都会报错。单个字幕配单个媒体文件时会直接配对。

ASS 样式过滤与直接加载字幕一致：预处理前可用 `--include-style` / `--exclude-style`（大小写不敏感通配符）保留或跳过指定样式。

## 音频模式与音轨选择

- `--audio-mode voice`（默认）：生成单声道 48 kHz Opus `.ogg`，以 Telegram 语音条发送。
- `--audio-mode audio`：生成 `.mp3`，以音乐播放器卡片发送。
- `--audio-track N`：按从 0 开始的音轨序号选择音轨，默认为 `0`；`--audio-track 1` 选择第二条音轨。

## 本地上传与公开外链

不传 `--url-prefix` 时，生成的配置使用相对于 `config.json` 的路径（如 `clips/000001.ogg`），整个输出目录可直接打包移动或挂载到容器中。

本地切片启动时需要上传聊天。可以在预处理时用 `--upload-chat-id` 写入配置，也可以在启动时通过 `--upload-chat-id` 或环境变量 `UPLOAD_CHAT_ID` 传入（优先级：`--upload-chat-id` > `UPLOAD_CHAT_ID` > 配置中的 `upload_chat_id`）。首次启动会逐条上传切片并缓存 Telegram `file_id`；聊天要求和缓存行为见[配置](configuration.md)中的本地上传部分。

```bash
uv run subquote-bot --config config/series/config.json --upload-chat-id -1001234567890
```

如需自行托管切片，请改用 `--url-prefix https://media.example.org/episode01/`。生成的条目会使用 `000001.ogg` 这样的相对文件名，并按该前缀解析。只需把 `clips/` 目录中的文件发布到这个地址下，`config.json` 保留在本地即可。预处理时 `--upload-chat-id` 和 `--url-prefix` 互斥。
