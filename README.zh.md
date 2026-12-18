# subquote-bot

[English](README.md) | 简体中文

[![GitHub Actions Workflow Status](https://img.shields.io/github/actions/workflow/status/ak1ra-lab/subquote-bot/.github%2Fworkflows%2Fpublish-to-pypi.yaml)](https://github.com/ak1ra-lab/subquote-bot/actions/workflows/publish-to-pypi.yaml)
[![PyPI - Version](https://img.shields.io/pypi/v/subquote-bot)](https://pypi.org/project/subquote-bot/)
[![Docs](https://img.shields.io/badge/docs-online-0a7ea4)](https://ak1ra-lab.github.io/subquote-bot/)

在 Telegram 任意聊天的输入框里输入 `@你的机器人用户名` 再打一个空格，就能随机抽取一组语录。继续输入关键词可以筛选，点选一条即可发送文字、语音条或音频。

- 支持 UTF-8 文本、SRT / ASS / LRC 字幕与歌词（默认自动检测编码并支持 ASS 样式过滤），以及 TOML / YAML / JSON 配置。
- 搜索支持 Unicode 大小写折叠和 NFC 规范化，多关键词须全部匹配并分页显示。
- 可按字幕时间轴用 FFmpeg 从本地媒体切出 Opus 语音条（`.ogg`，默认）或 MP3 音频（`.mp3`），以内容寻址分片与增量 SQLite FTS5 `catalog.sqlite3` 存储，支持声明式 `--manifest` 构建、`styles` 样式预览与按需懒上传。
- 使用 `catalog stats`、`sources`、`verify`、`export`（JSON / JSONL / 纯文本）、`remove` 与 `gc` 检查、校验、导出并清理语录库。
- 支持多语言斜杠命令（`/start`、`/help`、`/stats`、`/works`、`/random`、`/id`、`/version`），用法和版本回复中附带仓库地址，并支持通过 `admin_ids` 限制 `/stats` 访问。
- 支持单进程同时运行多个机器人并共享运行时与上传缓存，语录目录与凭据分离。

## 快速开始

需要 Python 3.11 或更高版本和 [uv](https://docs.astral.sh/uv/)。在 [@BotFather](https://t.me/BotFather) 通过 `/newbot` 创建机器人并发送 [`/setinline`](https://core.telegram.org/bots/inline) 开启 inline 模式，然后设置 `BOT_TOKEN` 并运行：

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

离线检查服务配置与语录目录（无需凭据）：

```bash
uv run subquote-bot --config bots.toml --check
```

## 文档

完整说明见 [docs/](docs/)，提供中英文版本：

- [入门指南](docs/getting-started.zh.md) / [English](docs/getting-started.md)：安装、运行与 Docker Compose
- [配置](docs/configuration.zh.md) / [English](docs/configuration.md)：语录目录、字幕歌词、搜索、语音与音频
- [预处理](docs/preprocessing.zh.md) / [English](docs/preprocessing.md)：使用 FFmpeg 切片并匹配媒体
- [开发](docs/development.zh.md) / [English](docs/development.md)：测试、检查与构建
