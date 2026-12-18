# subquote-bot

在 Telegram 任意聊天中输入机器人用户名和一个空格，随机抽取一组语录。继续输入关键词即可搜索，点选结果会发送文字、语音条或音频文件。

- 支持 UTF-8 纯文本、SRT、ASS 和 LRC 字幕/歌词（默认自动检测文件编码），以及 TOML、YAML 或 JSON 配置。
- 搜索采用 Unicode 大小写折叠和 NFC 规范化。多个关键词须全部匹配，每页默认 10 条。
- 可以使用 FFmpeg 从本地媒体中截取 Opus 语音条（`.ogg`，默认）或 MP3 音频（`.mp3`），或直接配置公开链接。
- 支持斜杠命令（`/start`、`/help`、`/stats`、`/works`、`/random`、`/id`、`/version`），用法和版本回复中附带仓库地址。
- 支持 `catalog sources` / `catalog export` 导出与检查工具。
- 支持在单进程中同时运行多个机器人，语录目录与凭据分离。

## 文档

- [入门指南](getting-started.md)：安装、创建机器人，本地或 Docker Compose 运行。
- [配置](configuration.md)：语录目录、字幕与歌词、搜索、语音与音频语录。
- [预处理](preprocessing.md)：使用 FFmpeg 按字幕时间轴切片并生成可上传目录。
- [开发](development.md)：测试、代码检查、类型检查与构建。
