# 入门指南

## 从源码启动

需要 Python 3.11 或更高版本和 uv。在 [@BotFather](https://t.me/BotFather) 通过
`/newbot` 创建机器人，用 `/setinline` 开启 inline 模式，并设置环境变量
`BOT_TOKEN`。离线检查无需凭据。

```bash
uv sync --group dev
uv run subquote-bot --quotes quotes.txt --check
uv run subquote-bot --config config.toml
```

机器人使用长轮询，每个 token 只运行一个实例。启动轮询会移除已有的 webhook。
语录更新后需重启。模块入口 `uv run python -m subquote_bot` 接受相同参数。

## 音频

本地音频使用绝对路径。启动时请用 `--upload-chat-id` 指定上传聊天。
首次启动会向该聊天发送音频，并在配置文件旁缓存 Telegram 文件 ID。
建议使用机器人有发帖权限的私密聊天。所有机器人用户都能访问语录。

## Docker Compose

将 `config.toml`（以及引用的文本文件）放入 `config/`。
设置 `BOT_TOKEN` 后运行 `docker compose up --build`。容器中的 `/config`
对应宿主机的 `./config`。本地音频需要使用容器路径。
