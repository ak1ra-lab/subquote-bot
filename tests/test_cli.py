import json
import logging
import sys
from unittest.mock import AsyncMock

import pytest
from telegram.request import HTTPXRequest

from subquote_bot import __version__
from subquote_bot.cli import main


def test_version_flag(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])
    assert exit_info.value.code == 0
    assert __version__ in capsys.readouterr().out


@pytest.mark.parametrize(
    ("code", "payload", "expected"),
    [
        (
            401,
            {"ok": False, "error_code": 401, "description": "Unauthorized"},
            "Invalid bot token",
        ),
        (
            200,
            {
                "ok": True,
                "result": {
                    "id": 42,
                    "first_name": "Bot",
                    "is_bot": True,
                    "supports_inline_queries": False,
                },
            },
            "/setinline",
        ),
    ],
)
def test_startup_error_hides_token(
    code, payload, expected, tmp_path, monkeypatch, capsys
):
    path = tmp_path / "config.toml"
    path.write_text('quotes = ["hello"]', encoding="utf-8")
    token = "123456:test-secret"
    monkeypatch.setenv("BOT_TOKEN", token)
    monkeypatch.setattr(sys, "argv", ["subquote-bot", "--config", str(path)])
    monkeypatch.setattr(logging.root, "handlers", [])
    response = AsyncMock(return_value=(code, json.dumps(payload).encode()))
    monkeypatch.setattr(HTTPXRequest, "do_request", response)

    with pytest.raises(SystemExit) as exit_info:
        main()
    assert exit_info.value.code == 2
    stderr = capsys.readouterr().err
    assert expected in stderr
    assert token not in stderr
    response.assert_awaited_once()


@pytest.mark.parametrize(
    "options",
    [
        ["--quotes", "quotes.txt"],
        ["--subtitles", "episode.srt"],
        ["--subtitle-encoding", "utf-8"],
        ["--include-style", "Default"],
        ["--exclude-style", "OP*"],
        ["--audio-mode", "voice"],
    ],
)
def test_run_rejects_removed_options(tmp_path, options):
    from subquote_bot.cli import create_parser

    parser = create_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["run", "--config", str(tmp_path / "config.toml"), *options])


@pytest.mark.parametrize(
    "options",
    [
        ["--upload-chat-id", "-100123"],
        ["--url-prefix", "https://example.org/clips/"],
    ],
)
def test_preprocess_rejects_removed_options(tmp_path, options):
    from subquote_bot.cli import create_parser

    parser = create_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(
            [
                "preprocess",
                "--subtitles",
                str(tmp_path / "episode.srt"),
                "--output",
                str(tmp_path / "out"),
                *options,
            ]
        )


def test_run_requires_config(capsys):
    from subquote_bot.cli import create_parser

    parser = create_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["run"])
    assert "--config" in capsys.readouterr().err


def test_upload_chat_id_env_precedence(tmp_path, monkeypatch):
    from subquote_bot.cli import create_parser
    from subquote_bot.config import load_bot_configs

    config_file = tmp_path / "config.json"
    config_file.write_text(
        json.dumps({"upload_chat_id": "@from_config", "quotes": ["hi"]}),
        encoding="utf-8",
    )

    monkeypatch.setenv("UPLOAD_CHAT_ID", " -100999 ")
    args = create_parser().parse_args(["run", "--config", str(config_file)])
    assert args.upload_chat_id is None
    (bot,) = load_bot_configs(
        config_path=args.config,
        upload_chat_id=args.upload_chat_id,
        require_tokens=False,
    )
    assert bot.catalog.upload_chat_id == "-100999"

    args_cli = create_parser().parse_args(
        ["run", "--config", str(config_file), "--upload-chat-id", "@from_cli"]
    )
    (bot,) = load_bot_configs(
        config_path=args_cli.config,
        upload_chat_id=args_cli.upload_chat_id,
        require_tokens=False,
    )
    assert bot.catalog.upload_chat_id == "@from_cli"

    monkeypatch.setenv("UPLOAD_CHAT_ID", "   ")
    args_blank = create_parser().parse_args(["run", "--config", str(config_file)])
    (bot,) = load_bot_configs(
        config_path=args_blank.config,
        upload_chat_id=args_blank.upload_chat_id,
        require_tokens=False,
    )
    assert bot.catalog.upload_chat_id == "@from_config"


def test_catalog_stats_remove_and_gc_cli(tmp_path, capsys):
    from contextlib import closing

    from subquote_bot.config import format_quote_text, search_key
    from subquote_bot.store import (
        CATALOG_DB_FILENAME,
        QuoteInput,
        init_catalog_db,
        replace_source_quotes,
    )

    catalog_dir = tmp_path / "anime"
    catalog_dir.mkdir()
    clip_keep = catalog_dir / "clips" / "aa" / "keep.ogg"
    clip_drop = catalog_dir / "clips" / "bb" / "drop.ogg"
    clip_orphan = catalog_dir / "clips" / "cc" / "orphan.ogg"
    for clip, data in (
        (clip_keep, b"keep-bytes"),
        (clip_drop, b"drop-bytes"),
        (clip_orphan, b"orphan-bytes"),
    ):
        clip.parent.mkdir(parents=True, exist_ok=True)
        clip.write_bytes(data)

    db_path = catalog_dir / CATALOG_DB_FILENAME
    with closing(init_catalog_db(db_path)) as conn:
        replace_source_quotes(
            conn,
            subtitle_name="alpha_01.ass",
            subtitle_sha256="s1",
            media_name="01.mkv",
            media_fingerprint="m1",
            audio_track=0,
            audio_mode="voice",
            params_hash="p1",
            work="Alpha",
            episode="E01",
            quotes=[
                QuoteInput(
                    cue_index=1,
                    text="Keep line",
                    work="Alpha",
                    episode="E01",
                    timestamp="00:00:01",
                    start_ms=1000,
                    end_ms=2000,
                    audio_path="clips/aa/keep.ogg",
                    audio_digest="keep",
                    audio_mode="voice",
                    search_text=search_key(
                        format_quote_text(
                            "Keep line",
                            work="Alpha",
                            episode="E01",
                            timestamp="00:00:01",
                        )
                    ),
                )
            ],
        )
        replace_source_quotes(
            conn,
            subtitle_name="beta_01.ass",
            subtitle_sha256="s2",
            media_name="01.mkv",
            media_fingerprint="m2",
            audio_track=0,
            audio_mode="voice",
            params_hash="p2",
            work="Beta",
            episode="E01",
            quotes=[
                QuoteInput(
                    cue_index=1,
                    text="Drop line",
                    work="Beta",
                    episode="E01",
                    timestamp="00:00:01",
                    start_ms=1000,
                    end_ms=2000,
                    audio_path="clips/bb/drop.ogg",
                    audio_digest="drop",
                    audio_mode="voice",
                    search_text=search_key(
                        format_quote_text(
                            "Drop line",
                            work="Beta",
                            episode="E01",
                            timestamp="00:00:01",
                        )
                    ),
                )
            ],
        )

    config_file = catalog_dir / "config.json"
    config_file.write_text(
        json.dumps({"quotes_db": CATALOG_DB_FILENAME}), encoding="utf-8"
    )

    # stats accepts catalog directory, config file, or sqlite DB path
    main(["catalog", "stats", "--catalog", str(catalog_dir)])
    out = capsys.readouterr().out
    assert "Total: 2 sources, 2 quotes, 2 audio" in out
    assert "Alpha: 1 sources, 1 quotes, 1 audio" in out
    assert "Beta: 1 sources, 1 quotes, 1 audio" in out

    # remove via config.json path
    main(["catalog", "remove", "--catalog", str(config_file), "--work", "Beta"])
    out = capsys.readouterr().out
    assert "Removed 1 sources and 1 quotes" in out
    assert "catalog gc" in out

    # gc --dry-run reports both pre-existing orphan and newly unreferenced clip
    main(["catalog", "gc", "--catalog", str(db_path), "--dry-run"])
    out = capsys.readouterr().out
    assert "Would remove 2 orphan clip(s)" in out
    assert clip_drop.is_file()
    assert clip_orphan.is_file()

    # real gc + --vacuum deletes orphans and empty buckets while keeping referenced clip
    main(["catalog", "gc", "--catalog", str(catalog_dir), "--vacuum"])
    out = capsys.readouterr().out
    assert "Removed 2 orphan clip(s)" in out
    assert "Optimized and vacuumed" in out
    assert clip_keep.is_file()
    assert not clip_drop.exists()
    assert not clip_orphan.exists()
    assert not (catalog_dir / "clips" / "bb").exists()
    assert not (catalog_dir / "clips" / "cc").exists()

    # remove missing work prints cleanly
    main(["catalog", "remove", "--catalog", str(catalog_dir), "--work", "Missing"])
    assert "No matching sources found" in capsys.readouterr().out


def test_preprocess_manifest_and_styles_cli(tmp_path, capsys):
    series_dir = tmp_path / "subs" / "gbc"
    series_dir.mkdir(parents=True)
    (series_dir / "Show.E01.ass").write_text(
        "[Script Info]\nScriptType: v4.00+\n[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:00.10,0:00:01.00,OPCN,,0,0,0,,OP line\n"
        "Dialogue: 0,0:00:01.10,0:00:02.00,Text - CN,,0,0,0,,Main line\n",
        encoding="utf-8",
    )

    main(["styles", str(tmp_path / "subs")])
    styles_out = capsys.readouterr().out
    assert "gbc (1 .ass file):" in styles_out
    assert "'OPCN'" in styles_out
    assert "'Text - CN'" in styles_out

    manifest = tmp_path / "manifest.toml"
    manifest.write_text(
        'output = "out"\n\n'
        "[[sources]]\n"
        'subtitles = "subs/gbc"\n'
        'include_styles = ["Text - CN"]\n',
        encoding="utf-8",
    )

    # Rejects per-source flags alongside --manifest
    with pytest.raises(SystemExit) as exit_info:
        main(["preprocess", "--manifest", str(manifest), "--include-style", "Default"])
    assert exit_info.value.code == 2
    assert "cannot be combined with --manifest" in capsys.readouterr().err

    # Requires --output when using --subtitles
    with pytest.raises(SystemExit) as exit_info:
        main(["preprocess", "--subtitles", str(series_dir)])
    assert exit_info.value.code == 2
    assert "--output is required" in capsys.readouterr().err

    # Runs cleanly via --manifest
    main(["preprocess", "--manifest", str(manifest), "--prune"])
    assert "Wrote " in capsys.readouterr().out
    assert (tmp_path / "out" / "catalog.sqlite3").is_file()
