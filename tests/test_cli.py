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


def test_catalog_export_and_sources_cli(tmp_path, capsys):
    from contextlib import closing

    from subquote_bot.config import format_quote_text, search_key
    from subquote_bot.store import (
        CATALOG_DB_FILENAME,
        CATALOG_SCHEMA_VERSION,
        QuoteInput,
        init_catalog_db,
        replace_source_quotes,
    )

    catalog_dir = tmp_path / "catalog"
    catalog_dir.mkdir()
    db_path = catalog_dir / CATALOG_DB_FILENAME
    with closing(init_catalog_db(db_path)) as conn:
        replace_source_quotes(
            conn,
            subtitle_name="alpha_01.ass",
            subtitle_sha256="sub-alpha",
            media_name="01.mkv",
            media_fingerprint="media-alpha",
            audio_track=0,
            audio_mode="voice",
            params_hash="params-alpha",
            work="Alpha",
            episode="E01",
            quotes=[
                QuoteInput(
                    cue_index=1,
                    text="Alpha line one",
                    work="Alpha",
                    episode="E01",
                    timestamp="00:01:00",
                    start_ms=60000,
                    end_ms=62000,
                    audio_path="clips/aa/alpha.ogg",
                    audio_digest="alpha-digest",
                    audio_mode="voice",
                    search_text=search_key(
                        format_quote_text(
                            "Alpha line one",
                            work="Alpha",
                            episode="E01",
                            timestamp="00:01:00",
                        )
                    ),
                ),
                QuoteInput(
                    cue_index=2,
                    text="Alpha line two",
                    work="Alpha",
                    episode="E01",
                    timestamp="00:02:00",
                    start_ms=120000,
                    end_ms=122000,
                    audio_path=None,
                    audio_digest=None,
                    audio_mode=None,
                    search_text=search_key(
                        format_quote_text(
                            "Alpha line two",
                            work="Alpha",
                            episode="E01",
                            timestamp="00:02:00",
                        )
                    ),
                ),
            ],
        )
        replace_source_quotes(
            conn,
            subtitle_name="beta_01.ass",
            subtitle_sha256="sub-beta",
            media_name=None,
            media_fingerprint=None,
            audio_track=None,
            audio_mode=None,
            params_hash="params-beta",
            work="Beta",
            episode="E01",
            quotes=[
                QuoteInput(
                    cue_index=1,
                    text="中文台词",
                    work="Beta",
                    episode="E01",
                    timestamp="00:03:00",
                    start_ms=180000,
                    end_ms=182000,
                    audio_path=None,
                    audio_digest=None,
                    audio_mode=None,
                    search_text=search_key(
                        format_quote_text(
                            "中文台词",
                            work="Beta",
                            episode="E01",
                            timestamp="00:03:00",
                        )
                    ),
                )
            ],
        )

    main(["catalog", "sources", "--catalog", str(catalog_dir)])
    sources_out = capsys.readouterr().out
    assert "Total: 2 sources, 3 quotes, 1 audio" in sources_out
    assert "[Alpha] alpha_01.ass: 2 quotes, 1 audio" in sources_out
    assert "episode E01" in sources_out
    assert "media 01.mkv" in sources_out
    assert "voice" in sources_out
    assert "updated " in sources_out
    assert "[Beta] beta_01.ass: 1 quotes, 0 audio" in sources_out

    main(["catalog", "sources", "--catalog", str(catalog_dir), "--work", "Alpha"])
    filtered_sources = capsys.readouterr().out
    assert "Total: 1 sources, 2 quotes, 1 audio" in filtered_sources
    assert "alpha_01.ass" in filtered_sources
    assert "beta_01.ass" not in filtered_sources

    main(["catalog", "sources", "--catalog", str(catalog_dir), "--work", "Missing"])
    assert "No matching sources found" in capsys.readouterr().out

    main(["catalog", "export", "--catalog", str(catalog_dir), "--format", "json"])
    raw_json = capsys.readouterr().out
    payload = json.loads(raw_json)
    assert payload["schema_version"] == CATALOG_SCHEMA_VERSION
    assert payload["totals"] == {"sources": 2, "quotes": 3, "audio": 1}
    assert [source["work"] for source in payload["sources"]] == ["Alpha", "Beta"]
    alpha = payload["sources"][0]
    assert alpha["subtitle_name"] == "alpha_01.ass"
    assert alpha["subtitle_sha256"] == "sub-alpha"
    assert alpha["media_name"] == "01.mkv"
    assert alpha["audio_track"] == 0
    assert alpha["audio_mode"] == "voice"
    assert alpha["params_hash"] == "params-alpha"
    assert alpha["quote_count"] == 2
    assert [quote["text"] for quote in alpha["quotes"]] == [
        "Alpha line one",
        "Alpha line two",
    ]
    assert alpha["quotes"][0]["audio_path"] == "clips/aa/alpha.ogg"
    assert alpha["quotes"][0]["audio_digest"] == "alpha-digest"
    assert alpha["quotes"][0]["start_ms"] == 60000
    assert alpha["quotes"][0]["end_ms"] == 62000
    assert alpha["quotes"][1]["audio_path"] is None
    assert "中文台词" in raw_json

    main(["catalog", "export", "--catalog", str(catalog_dir), "--format", "jsonl"])
    jsonl_out = capsys.readouterr().out
    jsonl_lines = [json.loads(line) for line in jsonl_out.splitlines()]
    assert len(jsonl_lines) == 3
    assert jsonl_lines[0]["source"]["subtitle_name"] == "alpha_01.ass"
    assert jsonl_lines[0]["source"]["work"] == "Alpha"
    assert jsonl_lines[0]["source"]["quote_count"] == 2
    assert "quotes" not in jsonl_lines[0]["source"]
    assert jsonl_lines[0]["quote"]["text"] == "Alpha line one"
    assert jsonl_lines[0]["quote"]["audio_path"] == "clips/aa/alpha.ogg"
    assert jsonl_lines[0]["quote"]["start_ms"] == 60000
    assert jsonl_lines[2]["source"]["work"] == "Beta"
    assert jsonl_lines[2]["quote"]["text"] == "中文台词"

    jsonl_file = tmp_path / "beta.jsonl"
    main(
        [
            "catalog",
            "export",
            "--catalog",
            str(catalog_dir),
            "--work",
            "Beta",
            "--output",
            str(jsonl_file),
        ]
    )
    export_out = capsys.readouterr().out
    assert f"Exported 1 sources, 1 quotes (0 audio) to {jsonl_file}" in export_out
    beta_lines = [
        json.loads(line) for line in jsonl_file.read_text(encoding="utf-8").splitlines()
    ]
    assert len(beta_lines) == 1
    assert beta_lines[0]["source"]["subtitle_name"] == "beta_01.ass"
    assert beta_lines[0]["quote"]["text"] == "中文台词"

    json_file = tmp_path / "alpha.json"
    main(
        [
            "catalog",
            "export",
            "--catalog",
            str(catalog_dir),
            "--work",
            "Alpha",
            "--output",
            str(json_file),
        ]
    )
    export_out = capsys.readouterr().out
    assert f"Exported 1 sources, 2 quotes (1 audio) to {json_file}" in export_out
    filtered_json = json.loads(json_file.read_text(encoding="utf-8"))
    assert [source["subtitle_name"] for source in filtered_json["sources"]] == [
        "alpha_01.ass"
    ]
    assert filtered_json["totals"] == {"sources": 1, "quotes": 2, "audio": 1}

    txt_file = tmp_path / "alpha.txt"
    main(
        [
            "catalog",
            "export",
            "--catalog",
            str(catalog_dir),
            "--work",
            "Alpha",
            "--output",
            str(txt_file),
        ]
    )
    export_out = capsys.readouterr().out
    assert f"Exported 1 sources, 2 quotes (1 audio) to {txt_file}" in export_out
    txt = txt_file.read_text(encoding="utf-8")
    assert txt.startswith("Total: 1 sources, 2 quotes, 1 audio\n")
    assert "=== Work: Alpha ===" in txt
    assert "Source: alpha_01.ass" in txt
    assert "episode: E01 | media: 01.mkv | track: 0 | mode: voice | updated: " in txt
    assert "quotes: 2 (audio: 1)" in txt
    assert "1. [E01 00:01:00] Alpha line one" in txt
    assert "audio: clips/aa/alpha.ogg [voice]" in txt
    assert "2. [E01 00:02:00] Alpha line two" in txt
    assert "Beta" not in txt

    main(
        [
            "catalog",
            "export",
            "--catalog",
            str(catalog_dir),
            "--format",
            "txt",
            "--source",
            "beta_01.ass",
        ]
    )
    txt_out = capsys.readouterr().out
    assert txt_out.startswith("Total: 1 sources, 1 quotes, 0 audio\n")
    assert "=== Work: Beta ===" in txt_out
    assert "1. [E01 00:03:00] 中文台词" in txt_out
    assert "Alpha" not in txt_out

    missing_output = tmp_path / "missing.json"
    with pytest.raises(SystemExit) as exit_info:
        main(
            [
                "catalog",
                "export",
                "--catalog",
                str(catalog_dir),
                "--work",
                "Missing",
                "--output",
                str(missing_output),
            ]
        )
    assert exit_info.value.code == 2
    assert "No matching sources found" in capsys.readouterr().err
    assert not missing_output.exists()

    from subquote_bot.cli import create_parser

    with pytest.raises(SystemExit):
        create_parser().parse_args(
            [
                "catalog",
                "export",
                "--catalog",
                str(catalog_dir),
                "--work",
                "Alpha",
                "--source",
                "beta_01.ass",
            ]
        )


def test_catalog_verify_cli(tmp_path, capsys):
    import hashlib
    from contextlib import closing

    from subquote_bot.config import format_quote_text, search_key
    from subquote_bot.store import (
        CATALOG_DB_FILENAME,
        QuoteInput,
        init_catalog_db,
        replace_source_quotes,
    )

    catalog_dir = tmp_path / "catalog"
    clip = catalog_dir / "clips" / "aa" / "clip.ogg"
    clip.parent.mkdir(parents=True)
    clip.write_bytes(b"clip-bytes")
    digest = hashlib.sha256(b"clip-bytes").hexdigest()
    db_path = catalog_dir / CATALOG_DB_FILENAME
    with closing(init_catalog_db(db_path)) as conn:
        replace_source_quotes(
            conn,
            subtitle_name="alpha.ass",
            subtitle_sha256="sub",
            media_name="episode.mkv",
            media_fingerprint="fp",
            audio_track=0,
            audio_mode="voice",
            params_hash="params",
            work="Alpha",
            episode="E01",
            quotes=[
                QuoteInput(
                    cue_index=1,
                    text="Local clip",
                    work="Alpha",
                    episode="E01",
                    timestamp=None,
                    start_ms=0,
                    end_ms=1000,
                    audio_path="clips/aa/clip.ogg",
                    audio_digest=digest,
                    audio_mode="voice",
                    search_text=search_key(
                        format_quote_text("Local clip", work="Alpha", episode="E01")
                    ),
                )
            ],
        )

    main(["catalog", "verify", "--catalog", str(catalog_dir)])
    verify_out = capsys.readouterr().out
    assert "Checked 1 sources, 1 quotes, 1 audio, 1 local clips" in verify_out
    assert "OK: no issues found" in verify_out

    clip.unlink()
    with pytest.raises(SystemExit) as exit_info:
        main(["catalog", "verify", "--catalog", str(catalog_dir)])
    assert exit_info.value.code == 1
    failed_out = capsys.readouterr().out
    assert "missing clip clips/aa/clip.ogg" in failed_out
    assert "Verification failed: 1 issue(s) found" in failed_out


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


def test_preprocess_cli_language_options(tmp_path, capsys):
    from contextlib import closing

    from subquote_bot.store import (
        CATALOG_DB_FILENAME,
        connect_catalog_db,
    )

    subs = tmp_path / "subs"
    subs.mkdir()
    (subs / "Show.E01.chs.srt").write_text(
        "1\n00:00:00,200 --> 00:00:00,700\n简体台词\n", encoding="utf-8"
    )
    (subs / "Show.E02.cht.srt").write_text(
        "1\n00:00:00,200 --> 00:00:00,700\n繁體台詞\n", encoding="utf-8"
    )

    out = tmp_path / "out"
    main(
        [
            "preprocess",
            "--subtitles",
            str(subs),
            "--include-language",
            "chs",
            "--output",
            str(out),
        ]
    )
    assert "Wrote " in capsys.readouterr().out
    with closing(connect_catalog_db(out / CATALOG_DB_FILENAME, read_only=True)) as conn:
        texts = [row[0] for row in conn.execute("SELECT text FROM quotes").fetchall()]
    assert texts == ["简体台词"]

    unlabeled = tmp_path / "unlabeled"
    unlabeled.mkdir()
    (unlabeled / "chosen.srt").write_text(
        "1\n00:00:00,200 --> 00:00:00,700\n"
        "等雨停了我们就出发，窗外又下雨了，风把夏天吹回来了。\n",
        encoding="utf-8",
    )
    (unlabeled / "skipped.srt").write_text(
        "1\n00:00:00,200 --> 00:00:00,700\n"
        "The quick brown fox jumps over the lazy dog.\n",
        encoding="utf-8",
    )
    content_out = tmp_path / "content-out"
    main(
        [
            "preprocess",
            "--subtitles",
            str(unlabeled),
            "--include-language",
            "zh-Hans",
            "--language-detection",
            "content",
            "--output",
            str(content_out),
        ]
    )
    assert "Wrote " in capsys.readouterr().out
    with closing(
        connect_catalog_db(content_out / CATALOG_DB_FILENAME, read_only=True)
    ) as conn:
        content_texts = [
            row[0] for row in conn.execute("SELECT text FROM quotes").fetchall()
        ]
    assert content_texts == ["等雨停了我们就出发，窗外又下雨了，风把夏天吹回来了。"]

    with pytest.raises(SystemExit) as exit_info:
        main(
            [
                "preprocess",
                "--manifest",
                str(tmp_path / "manifest.toml"),
                "--include-language",
                "chs",
            ]
        )
    assert exit_info.value.code == 2
    assert "cannot be combined with --manifest" in capsys.readouterr().err


def test_preprocess_cli_path_options(tmp_path, capsys):
    from contextlib import closing

    from subquote_bot.store import CATALOG_DB_FILENAME, connect_catalog_db

    subs = tmp_path / "subs"
    (subs / "Preview").mkdir(parents=True)
    (subs / "Bonus").mkdir()
    (subs / "ep01.chs.srt").write_text(
        "1\n00:00:00,200 --> 00:00:00,700\n正片台词\n", encoding="utf-8"
    )
    (subs / "Preview" / "ep02.chs.srt").write_text(
        "1\n00:00:00,200 --> 00:00:00,700\n预告台词\n", encoding="utf-8"
    )
    (subs / "Bonus" / "pv.chs.srt").write_text(
        "1\n00:00:00,200 --> 00:00:00,700\n特典台词\n", encoding="utf-8"
    )
    out = tmp_path / "out"
    main(
        [
            "preprocess",
            "--subtitles",
            str(subs),
            "--include-path",
            "*.srt",
            "ep*.srt",
            "--exclude-path",
            "Preview/*",
            "--exclude-path",
            "Bonus/*",
            "--output",
            str(out),
        ]
    )
    assert "Wrote " in capsys.readouterr().out
    with closing(connect_catalog_db(out / CATALOG_DB_FILENAME, read_only=True)) as conn:
        texts = [row[0] for row in conn.execute("SELECT text FROM quotes").fetchall()]
    assert texts == ["正片台词"]

    for option in (
        ("--include-path", "Preview/*"),
        ("--exclude-path", "Bonus/*"),
    ):
        with pytest.raises(SystemExit) as exit_info:
            main(
                [
                    "preprocess",
                    "--manifest",
                    str(tmp_path / "manifest.toml"),
                    *option,
                ]
            )
        assert exit_info.value.code == 2
        assert "cannot be combined with --manifest" in capsys.readouterr().err
