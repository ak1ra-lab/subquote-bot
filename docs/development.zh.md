# 开发

## 环境与检查

项目使用以 Astral 工具链为主的开发环境：`uv` 管理环境和依赖，`ruff` 负责代码检查和格式化，`ty` 做类型检查，`pytest` 运行测试，`mkdocs-material` 构建文档。

```bash
uv sync --locked
uv run pytest
uv run ruff check
uv run ruff format --check
uv run ty check
uv run pre-commit run --all-files
```

`justfile` 提供同一批命令的快捷方式：

```bash
just sync
just lint
just typecheck
just test
just coverage
just docs-serve
just docs-build
just deploy         # 通过 Ansible 完整部署（需要 ansible/inventory.yml）
just sync-catalog   # 仅通过 Ansible --tags catalog 同步语录库与切片
```

运行 `just --list` 可以查看全部配方。

## 测试

测试位于 `tests/`。SDK 测试通过模拟 Telegram HTTP 层运行，不使用真实 token 或网络。媒体集成测试会用 FFmpeg 在本地生成测试音轨和视频，并解码验证时长、音轨选择和格式；未安装 FFmpeg 时会跳过这些测试。

## 文档

文档位于 `docs/`，使用 MkDocs 构建。文档为中英双语：每个英文 `*.md` 都有对应的简体中文 `*.zh.md` 文件。修改面向用户的行为时请同步更新两种语言。可以用以下命令预览或验证文档：

```bash
just docs-serve
just docs-build
just deploy         # 通过 Ansible 完整部署（需要 ansible/inventory.yml）
just sync-catalog   # 仅通过 Ansible --tags catalog 同步语录库与切片
```
