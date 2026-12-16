# Development

## Setup and checks

The project uses an Astral-centered toolchain: `uv` for environments and
dependencies, `ruff` for linting and formatting, `ty` for type checking,
`pytest` for tests, and `mkdocs-material` for documentation.

```bash
uv sync --locked
uv run pytest
uv run ruff check
uv run ruff format --check
uv run ty check
uv run pre-commit run --all-files
```

The `justfile` provides shortcuts wrapping the same commands:

```bash
just sync
just lint
just typecheck
just test
just coverage
just docs-serve
just docs-build
just deploy         # full Ansible deployment (requires ansible/inventory.yml)
just sync-catalog   # sync only bot catalogs/clips via Ansible --tags catalog
```

Run `just --list` to see all recipes.

## Tests

Tests live under `tests/`. SDK tests simulate the Telegram HTTP layer so no real
token or network access is used. Media integration tests generate local tone
tracks and videos with FFmpeg and decode the results to verify timing, track
selection, and format; they are skipped when FFmpeg is not installed.

## Documentation

Documentation lives under `docs/` and is built with MkDocs. Pages are bilingual:
every English `*.md` file has a Simplified-Chinese `*.zh.md` sibling. Update both
language files when changing user-facing behavior. Preview or validate the docs
with:

```bash
just docs-serve
just docs-build
just deploy         # full Ansible deployment (requires ansible/inventory.yml)
just sync-catalog   # sync only bot catalogs/clips via Ansible --tags catalog
```
