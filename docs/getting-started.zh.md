# 入门指南

## 环境要求

需要 Python 3.11 或更高版本和 [uv](https://docs.astral.sh/uv/)。只有运行 `preprocess` 时才需要 FFmpeg，详见[预处理](preprocessing.md)。

## 创建机器人

1. 打开 [@BotFather](https://t.me/BotFather)，发送 `/newbot`，按提示获取机器人 token。
2. 发送 [`/setinline`](https://core.telegram.org/bots/inline)，选择机器人，并设置提示文字，例如「输入关键词，留空随机抽取」。

## 从源码启动

建议设置 `BOT_TOKEN`，避免 token 留在命令历史和进程参数中：

```bash
uv sync --locked
cat > config.toml <<'EOF'
quotes = [
    "窗外又下雨了。",
    "再等一站，就到海边了。",
]
EOF
export BOT_TOKEN='换成你的 token'
uv run subquote-bot --config config.toml
```

也可以传入 `--token`。语录目录文件只包含语录设置，token 通过环境变量、命令行或多机器人服务配置提供。机器人除响应 inline 查询外，也会在私聊或已加入的群组中响应斜杠命令（`/start`、`/help`、`/stats`、`/works`、`/random`、`/id`、`/version`）；仅使用 inline 模式时无需把机器人拉进群。按 Ctrl+C 停止，修改语录后重启生效。

机器人使用长轮询，不需要公网入口。同一 token 只运行一个实例；启动轮询会移除已有的 webhook。模块入口 `uv run python -m subquote_bot` 接受与 `subquote-bot` 相同的参数。

## 离线检查输入

`--check` 会检查配置、语录、字幕以及本地切片的路径和大小，不会连接 Telegram 或上传文件，也不需要 token 或上传聊天 ID；它不会验证 token、远程链接或音频编码。配置中可通过 `quotes_file` 引用纯文本语录文件，或通过 `subtitles` 引用字幕文件。

```bash
uv run subquote-bot --config config.toml --check
```

## 选择语录来源

`run` 统一通过 `--config` 加载配置。配置支持 TOML、YAML 或 JSON 语录目录，可同时组合 `quotes_file`（一行一句的 UTF-8 文本文件）、`subtitles`（一个或多个 SRT、ASS 或 LRC 文件）和 `quotes`；也可以是以机器人名称为键的 `bots` 表形式的多机器人服务配置。单机器人可以用 `--token` 和 `--upload-chat-id` 可选地覆盖运行时凭据和本地上传聊天，多机器人配置不能与这两个选项同用。

`preprocess` 按字幕时间轴从本地媒体切出语音/音频，并生成可直接使用的 `catalog.sqlite3` 目录；详见[预处理](preprocessing.md)。

完整配置项、搜索行为、字幕处理和语音/音频来源见[配置](configuration.md)。

## Docker Compose

创建 `config/config.toml` 并写入至少一条语录，设置 `BOT_TOKEN`（使用本地切片时还需设置 `UPLOAD_CHAT_ID`），然后运行：

```bash
mkdir -p config
cat > config/config.toml <<'EOF'
quotes = ["窗外又下雨了。"]
EOF
docker compose up --build
```

容器将宿主机的 `./config` 挂载到 `/config`。本地切片路径必须在容器内有效。生成的配置使用相对切片路径，因此既可以在宿主机预处理后把输出目录放入 `./config`，也可以在容器内运行预处理：

```bash
docker compose run --rm app preprocess --subtitles /config/episode.ass --media /config/episode.mkv --output /config/episode
docker compose run --rm app --config /config/episode/catalog.sqlite3 --check
```

接下来可以阅读[配置](configuration.md)或[预处理](preprocessing.md)。
