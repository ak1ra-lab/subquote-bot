# subquote-bot

English | [简体中文](README.zh.md)

[![GitHub Actions Workflow Status](https://img.shields.io/github/actions/workflow/status/ak1ra-lab/subquote-bot/.github%2Fworkflows%2Fpublish-to-pypi.yaml)](https://github.com/ak1ra-lab/subquote-bot/actions/workflows/publish-to-pypi.yaml)
[![PyPI - Version](https://img.shields.io/pypi/v/subquote-bot)](https://pypi.org/project/subquote-bot/)
[![Docs](https://img.shields.io/badge/docs-online-0a7ea4)](https://github.com/ak1ra-lab/subquote-bot/tree/main/docs/)

Telegram inline bot for subtitle, text, and audio quotes

## Installation

```bash
uv sync --group dev
```

## Usage

```bash
uv run subquote-bot --version
```

## Development

```bash
just lint
just typecheck
just test
just docs-build
```

## Documentation

The published documentation site lives at <https://github.com/ak1ra-lab/subquote-bot/tree/main/docs/>, and local docs configuration is stored in `mkdocs.yaml`.
