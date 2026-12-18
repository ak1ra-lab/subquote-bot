# 入门指南

## 环境要求

需要 Python 3.11 或更高版本和 [uv](https://docs.astral.sh/uv/)。只有运行 `preprocess` 提取切片时才需要 FFmpeg，详见[预处理](preprocessing.md)。

## 创建机器人

1. 打开 [@BotFather](https://t.me/BotFather)，发送 `/newbot`，按提示获取机器人 token。
2. 发送 [`/setinline`](https://t.me/BotFather)，选择机器人，并设置提示文字，例如「输入关键词，留空随机抽取」。

## 从源码启动

服务配置描述一个或多个机器人。每个机器人引用一个语录内容文件或预处理生成的 `catalog.sqlite3`，并通过 `token_env`（推荐）或 `token` 提供凭据；凭据放在服务配置或其环境变量中，不要写进语录内容文件：

```bash
uv sync --locked
cat > catalog.toml <<'EOF'
quotes = [
    "窗外又下雨了。",
    "再等一站，就到海边了。",
]
EOF
cat > bots.toml <<'EOF'
[bots.main]
catalog = "catalog.toml"
token_env = "BOT_TOKEN"
EOF
export BOT_TOKEN='换成你的 token'
uv run subquote-bot --config bots.toml
```

单机器人就是只包含一个 `[bots.<name>]` 条目的服务配置。`upload_chat_id`、`page_size`、`url_prefix`、`show_source_*` 等运行时默认值可写在服务配置顶层，也可被每个机器人覆盖。机器人除响应 inline 查询外，也会在私聊或已加入的群组中响应斜杠命令（`/start`、`/help`、`/stats`、`/works`、`/random`、`/id`、`/version`）；其中 `/start`、`/help`、`/version` 会附带仓库地址。仅使用 inline 模式时无需把机器人拉进群。按 Ctrl+C 停止，修改配置后重启生效。

机器人使用长轮询，不需要公网入口。同一 token 只运行一个实例；启动轮询会移除已有的 webhook。模块入口 `uv run python -m subquote_bot` 接受与 `subquote-bot` 相同的参数。

## 离线检查输入

`--check` 会检查服务配置、其引用的所有语录目录、语录、字幕以及本地切片的路径和大小，不会连接 Telegram 或上传文件，也不需要 token 或上传聊天 ID；它不会验证 token、远程链接或音频编码。语录内容文件可通过 `quote_files` 引用纯文本文件或目录，通过 `subtitles` 引用字幕文件或目录，并可通过 `quotes` 提供内联语录。

```bash
uv run subquote-bot --config bots.toml --check
```

## 选择语录来源

`run --config CONFIG` 始终加载包含 `bots` 表的服务配置（支持 TOML、YAML 或 JSON），单机器人和多机器人使用相同格式。每个机器人的 `catalog` 可以是：

- 语录内容文件：可组合 `quote_files`（递归扫描 `.txt` 的纯文本文件或目录）、`subtitles`（SRT、ASS 或 LRC 文件或目录）和内联 `quotes`；或
- 由 `preprocess` 生成的 `catalog.sqlite3`：适合大型目录、音频切片和增量更新。

运行时设置（`upload_chat_id`、`admin_ids`、`url_prefix`、`page_size`、`show_source_in_message`、`show_source_in_inline`）写在服务配置中，不写在语录内容文件中。token 只来自每个机器人的 `token` 或 `token_env`，不存在隐式 `BOT_TOKEN` 回退，也没有命令行 token 选项。完整配置项与行为见[配置](configuration.md)。

`preprocess` 会从字幕和本地媒体提取切片，或从 manifest 导入纯文本文件，并生成可直接使用的 `catalog.sqlite3` 目录；详见[预处理](preprocessing.md)。

## Docker Compose

在 `config/` 中创建语录内容文件和服务配置，设置 `BOT_TOKEN` 后运行：

```bash
mkdir -p config
cat > config/catalog.toml <<'EOF'
quotes = ["窗外又下雨了。"]
EOF
cat > config/config.toml <<'EOF'
[bots.main]
catalog = "catalog.toml"
token_env = "BOT_TOKEN"
# upload_chat_id = -1001234567890
EOF
export BOT_TOKEN='换成你的 token'
docker compose up --build
```

容器将宿主机的 `./config` 挂载到 `/config`。本地切片路径必须在容器内有效。生成的配置使用相对切片路径，因此既可以在宿主机预处理后把输出目录放入 `./config`，也可以在容器内运行预处理：

```bash
docker compose run --rm app preprocess --subtitles /config/episode.ass --media /config/episode.mkv --output /config/episode
```

在服务配置中引用生成的数据库并校验：

```bash
cat > config/episode-bot.toml <<'EOF'
[bots.episode]
catalog = "episode/catalog.sqlite3"
token_env = "BOT_TOKEN"
EOF
docker compose run --rm app --config /config/episode-bot.toml --check
```

接下来可以阅读[配置](configuration.md)或[预处理](preprocessing.md)。
