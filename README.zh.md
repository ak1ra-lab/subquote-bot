# subquote-bot

[English](README.md) | 简体中文

[![GitHub Actions Workflow Status](https://img.shields.io/github/actions/workflow/status/ak1ra-lab/subquote-bot/.github%2Fworkflows%2Fpublish-to-pypi.yaml)](https://github.com/ak1ra-lab/subquote-bot/actions/workflows/publish-to-pypi.yaml)
[![PyPI - Version](https://img.shields.io/pypi/v/subquote-bot)](https://pypi.org/project/subquote-bot/)
[![Docs](https://img.shields.io/badge/docs-online-0a7ea4)](https://github.com/ak1ra-lab/subquote-bot/tree/main/docs/)

支持字幕、文本与音频切片的 Telegram inline 语录机器人。

## 安装

```bash
uv sync --group dev
```

## 用法

```bash
uv run subquote-bot --version
```

## 开发

```bash
just lint
just typecheck
just test
just docs-build
```

## 文档

在线文档位于 <https://github.com/ak1ra-lab/subquote-bot/tree/main/docs/>，本地文档配置保存在 `mkdocs.yaml`。
