import json
import sys
from contextlib import closing
from pathlib import Path

import pytest

from subquote_bot.cli import create_parser, main
from subquote_bot.config import (
    Quote,
    RuntimeSettings,
    format_quote_text,
    load_bot_configs,
    load_catalog,
    search_key,
)


def test_plain_text(tmp_path: Path):
    (tmp_path / "quotes.txt").write_bytes(
        "\ufeff 你好 \r\n\r\n你好\r\n#台词\n".encode()
    )
    path = tmp_path / "config.toml"
    path.write_text('quote_files = "quotes.txt"\n', encoding="utf-8")
    catalog = load_catalog(config_path=path)
    assert catalog.quotes == (Quote("你好"), Quote("#台词"))


def test_quote_files_list_directory_recursive_and_deduplicated(tmp_path: Path):
    quotes_dir = tmp_path / "quotes"
    (quotes_dir / "nested").mkdir(parents=True)
    (quotes_dir / "a.txt").write_text("甲\n\n乙\n", encoding="utf-8")
    (quotes_dir / "nested" / "b.txt").write_text("\ufeff丙\n乙\n", encoding="utf-8")
    path = tmp_path / "config.toml"
    path.write_text(
        f'quote_files = ["{(quotes_dir / "a.txt").as_posix()}", "{quotes_dir.as_posix()}"]\n',
        encoding="utf-8",
    )
    assert load_catalog(config_path=path).quotes == (
        Quote("甲"),
        Quote("乙"),
        Quote("丙"),
    )


@pytest.mark.parametrize(
    ("extension", "content"),
    [
        (
            "toml",
            'quote_files = "q.txt"\nquotes = ["乙", {text="丙"}]',
        ),
        ("yaml", 'quote_files: q.txt\nquotes: ["乙", {text: "丙"}]'),
        (
            "json",
            '{"quote_files":"q.txt","quotes":["乙",{"text":"丙"}]}',
        ),
    ],
)
def test_config_formats(tmp_path: Path, extension: str, content: str):
    config_path = tmp_path / f"config.{extension}"
    config_path.write_text(content, encoding="utf-8")
    (tmp_path / "q.txt").write_text("甲\n乙", encoding="utf-8")
    catalog = load_catalog(config_path=config_path)
    assert catalog.quotes == (Quote("甲"), Quote("乙"), Quote("丙"))


def test_relative_local_audio(tmp_path: Path):
    clips = tmp_path / "clips"
    clips.mkdir()
    clip = clips / "night.ogg"
    clip.write_bytes(b"ogg")
    path = tmp_path / "config.toml"
    path.write_text('quotes = [{text = "晚安", audio = "clips/night.ogg"}]')
    catalog = load_catalog(config_path=path)
    assert catalog.quotes == (Quote("晚安", clip.resolve(), "voice"),)
    assert catalog.cache_path == tmp_path / "subquote-bot.sqlite3"


def test_quote_metadata_and_display_limit(tmp_path: Path):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "quotes": [
                    {
                        "text": "你好",
                        "work": "Show",
                        "episode": "S01E02",
                        "timestamp": "00:01:02",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    catalog = load_catalog(config_path=path)
    (quote,) = catalog.quotes
    assert quote.display_text == "你好\n\nShow · S01E02 · 00:01:02"
    assert quote.display_html == "你好\n\n<i>Show · S01E02 · 00:01:02</i>"
    assert quote.source_text == "Show · S01E02 · 00:01:02"
    assert catalog.show_source_in_message is False
    assert catalog.show_source_in_inline is True

    path.write_text(
        json.dumps(
            {
                "quotes": [
                    {
                        "text": "x" * 1020,
                        "audio": "https://example.org/a.ogg",
                        "timestamp": "00:00:00",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="1024"):
        load_catalog(config_path=path)


def test_audio_mode_runtime_url_prefix_and_validation(tmp_path: Path):
    ogg = tmp_path / "clip.ogg"
    mp3 = tmp_path / "clip.mp3"
    ogg.write_bytes(b"ogg")
    mp3.write_bytes(b"mp3")

    data = {
        "quotes": [
            {"text": "Voice local", "audio": str(ogg)},
            {"text": "Audio local", "audio": str(mp3)},
            {"text": "Voice remote", "audio": "a.ogg"},
            {"text": "Audio remote", "audio": "b.mp3"},
        ],
    }
    path = tmp_path / "config.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    runtime = RuntimeSettings(url_prefix="https://example.org/clips")
    catalog = load_catalog(config_path=path, runtime=runtime)
    assert catalog.quotes == (
        Quote("Voice local", ogg, "voice"),
        Quote("Audio local", mp3, "audio"),
        Quote("Voice remote", "https://example.org/clips/a.ogg", "voice"),
        Quote("Audio remote", "https://example.org/clips/b.mp3", "audio"),
    )

    path.write_text(json.dumps({**data, "audio_mode": "voice"}), encoding="utf-8")
    with pytest.raises(ValueError, match=r"\.ogg"):
        load_catalog(config_path=path, runtime=runtime)
    path.write_text(json.dumps({**data, "audio_mode": "audio"}), encoding="utf-8")
    with pytest.raises(ValueError, match=r"\.mp3"):
        load_catalog(config_path=path, runtime=runtime)


@pytest.mark.parametrize(
    ("data", "runtime", "message"),
    [
        ({"quotes": []}, None, "No quotes found"),
        ({"quotes": [{}]}, None, "text or audio"),
        ({"quotes": [" "]}, None, "quotes"),
        ({"quotes": ["x" * 4097]}, None, "4096"),
        ({"quotes": [{"audio": "relative.mp3"}]}, None, "url_prefix"),
        ({"quotes": [{"audio": "ftp://example.org/x.mp3"}]}, None, "http"),
        ({"quotes": [{"audio": "/missing.mp3"}]}, None, r"\.ogg or \.mp3"),
        (
            {"quotes": [{"audio": "/missing.ogg"}], "audio_mode": "voice"},
            None,
            r"\.ogg",
        ),
        ({"quotes": ["x"], "audio_mode": "flac"}, None, "audio_mode"),
        (
            {"quotes": [{"audio": "../x.mp3"}]},
            RuntimeSettings(url_prefix="https://a.com"),
            "url_prefix",
        ),
        (
            {"quotes": ["x"]},
            RuntimeSettings(url_prefix="https://a.com/clips?token=1"),
            "url_prefix",
        ),
        (
            {"quotes": ["x"]},
            RuntimeSettings(url_prefix="https://a.com/clips#frag"),
            "url_prefix",
        ),
        ({"quotes": ["x"], "page_size": 51}, None, "page_size"),
        ({"quotes": ["x"], "upload_chat_id": 42}, None, "upload_chat_id"),
        (
            {"quotes": ["x"], "show_source_in_message": True},
            None,
            "show_source_in_message",
        ),
        ({"quotes": ["x"], "quotes_file": "q.txt"}, None, "quotes_file"),
        ({"quotes": ["x"], "unknown": 42}, None, "unknown"),
        ({"quotes": ["x"], "token": "secret"}, None, "token"),
    ],
)
def test_invalid_config(
    tmp_path: Path,
    data: dict,
    runtime: RuntimeSettings | None,
    message: str,
):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match=message) as error:
        load_catalog(
            config_path=path,
            runtime=runtime if runtime is not None else RuntimeSettings(),
        )
    assert "secret" not in str(error.value)


def _write_catalog(tmp_path: Path, name: str = "catalog.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps({"quotes": ["hi"]}), encoding="utf-8")
    return path


def test_service_config_top_level_defaults_and_bot_overrides(tmp_path: Path):
    _write_catalog(tmp_path)
    service = tmp_path / "bots.toml"
    service.write_text(
        "upload_chat_id = -1001\n"
        "admin_ids = [100, 200, 100]\n"
        'url_prefix = "https://example.org/default/"\n'
        "page_size = 15\n"
        "show_source_in_message = true\n"
        "show_source_in_inline = false\n\n"
        "[bots.alpha]\n"
        'catalog = "catalog.json"\n'
        'token = "alpha-token"\n\n'
        "[bots.beta]\n"
        'catalog = "catalog.json"\n'
        'token = "beta-token"\n'
        "upload_chat_id = -2002\n"
        "admin_ids = [300]\n"
        'url_prefix = "https://example.org/beta/"\n'
        "page_size = 20\n"
        "show_source_in_message = false\n"
        "show_source_in_inline = true\n",
        encoding="utf-8",
    )
    configs = load_bot_configs(config_path=service)
    assert [config.name for config in configs] == ["alpha", "beta"]
    assert [config.token for config in configs] == ["alpha-token", "beta-token"]
    assert "alpha-token" not in repr(configs[0])
    shared_cache = tmp_path / "subquote-bot.sqlite3"
    assert configs[0].catalog.cache_path == shared_cache
    assert configs[1].catalog.cache_path == shared_cache

    alpha = configs[0].catalog
    assert alpha.quotes == (Quote("hi"),)
    assert alpha.upload_chat_id == -1001
    assert alpha.admin_ids == (100, 200)
    assert alpha.url_prefix == "https://example.org/default/"
    assert alpha.page_size == 15
    assert alpha.show_source_in_message is True
    assert alpha.show_source_in_inline is False

    beta = configs[1].catalog
    assert beta.upload_chat_id == -2002
    assert beta.admin_ids == (300,)
    assert beta.url_prefix == "https://example.org/beta/"
    assert beta.page_size == 20
    assert beta.show_source_in_message is False
    assert beta.show_source_in_inline is True


def test_service_config_defaults(tmp_path: Path):
    _write_catalog(tmp_path)
    service = tmp_path / "bots.toml"
    service.write_text(
        '[bots.alpha]\ncatalog = "catalog.json"\ntoken = "x"\n', encoding="utf-8"
    )
    (bot,) = load_bot_configs(config_path=service)
    assert bot.catalog.page_size == 10
    assert bot.catalog.upload_chat_id is None
    assert bot.catalog.admin_ids == ()
    assert bot.catalog.url_prefix is None
    assert bot.catalog.show_source_in_message is False
    assert bot.catalog.show_source_in_inline is True


def test_service_config_token_sources(tmp_path: Path, monkeypatch):
    _write_catalog(tmp_path)
    service = tmp_path / "bots.toml"
    service.write_text(
        '[bots.alpha]\ncatalog = "catalog.json"\ntoken_env = "ALPHA_TOKEN"\n'
        "\n"
        '[bots.beta]\ncatalog = "catalog.json"\ntoken = "literal-token"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("ALPHA_TOKEN", " alpha-secret ")
    configs = load_bot_configs(config_path=service)
    assert [config.token for config in configs] == ["alpha-secret", "literal-token"]
    assert "alpha-secret" not in repr(configs[0])

    monkeypatch.delenv("ALPHA_TOKEN")
    with pytest.raises(ValueError, match="ALPHA_TOKEN"):
        load_bot_configs(config_path=service)
    checked = load_bot_configs(config_path=service, require_tokens=False)
    assert [config.token for config in checked] == [None, "literal-token"]

    monkeypatch.setenv("ALPHA_TOKEN", "   ")
    with pytest.raises(ValueError, match="ALPHA_TOKEN"):
        load_bot_configs(config_path=service)


def test_implicit_bot_token_env_is_not_used(tmp_path: Path, monkeypatch):
    _write_catalog(tmp_path)
    service = tmp_path / "bots.toml"
    service.write_text(
        '[bots.alpha]\ncatalog = "catalog.json"\ntoken_env = "MISSING_TOKEN"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("BOT_TOKEN", "implicit-token")
    monkeypatch.setenv("UPLOAD_CHAT_ID", "-100999")
    with pytest.raises(ValueError, match="MISSING_TOKEN"):
        load_bot_configs(config_path=service)
    checked = load_bot_configs(config_path=service, require_tokens=False)
    assert checked[0].token is None
    assert checked[0].catalog.upload_chat_id is None


def test_service_config_rejects_reserved_names_and_duplicate_tokens(tmp_path: Path):
    _write_catalog(tmp_path)
    service = tmp_path / "bots.toml"
    service.write_text(
        '[bots.".."]\ncatalog = "catalog.json"\ntoken = "top-secret"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match=r"\.") as error:
        load_bot_configs(config_path=service)
    assert "top-secret" not in str(error.value)

    service.write_text(
        '[bots.alpha]\ncatalog = "catalog.json"\ntoken = "duplicate-secret"\n'
        "\n"
        '[bots.beta]\ncatalog = "catalog.json"\ntoken = "duplicate-secret"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="same token") as error:
        load_bot_configs(config_path=service)
    assert "duplicate-secret" not in str(error.value)


def test_service_config_cannot_have_whitespace_only_name_variants(tmp_path: Path):
    _write_catalog(tmp_path)
    service = tmp_path / "bots.toml"
    service.write_text(
        '[bots." alpha "]\ncatalog = "catalog.json"\ntoken = "x"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        load_bot_configs(config_path=service)


def test_service_config_rejects_legacy_list(tmp_path: Path):
    service = tmp_path / "bots.toml"
    service.write_text(
        '[[bots]]\nname = "a"\ncatalog = "catalog.json"\ntoken = "x"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match=r"\[bots\.name\]"):
        load_bot_configs(config_path=service)


def test_service_config_requires_bots_table(tmp_path: Path):
    path = _write_catalog(tmp_path)
    with pytest.raises(ValueError, match=r"\[bots\.<name>\]"):
        load_bot_configs(config_path=path)


def test_service_config_validates_names_and_hides_token(tmp_path: Path):
    _write_catalog(tmp_path)
    service = tmp_path / "bots.toml"
    service.write_text(
        '[bots.a]\ncatalog = "catalog.json"\ntoken = "top-secret"\nunknown = 1\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError) as error:
        load_bot_configs(config_path=service)
    assert "top-secret" not in str(error.value)

    service.write_text(
        '[bots."bad name"]\ncatalog = "catalog.json"\ntoken = "top-secret"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError) as error:
        load_bot_configs(config_path=service)
    assert "top-secret" not in str(error.value)

    service.write_text(
        '[bots.a]\ncatalog = "catalog.json"\ntoken = "top-secret"\ntoken_env = "X"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="exactly one") as error:
        load_bot_configs(config_path=service)
    assert "top-secret" not in str(error.value)


def test_service_config_rejects_invalid_runtime_settings(tmp_path: Path):
    _write_catalog(tmp_path)
    service = tmp_path / "bots.toml"
    service.write_text(
        '[bots.a]\ncatalog = "catalog.json"\ntoken = "x"\n'
        'url_prefix = "https://a.com/clips?token=1"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="url_prefix") as error:
        load_bot_configs(config_path=service)
    assert "token=1" not in str(error.value)

    service.write_text(
        '[bots.a]\ncatalog = "catalog.json"\ntoken = "x"\npage_size = 51\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="page_size"):
        load_bot_configs(config_path=service)

    service.write_text(
        'page_size = 0\n[bots.a]\ncatalog = "catalog.json"\ntoken = "x"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="page_size"):
        load_bot_configs(config_path=service)


def test_service_offline_check(tmp_path: Path, monkeypatch, capsys):
    (tmp_path / "a.json").write_text('{"quotes": ["a", "b"]}', encoding="utf-8")
    (tmp_path / "b.json").write_text('{"quotes": ["c"]}', encoding="utf-8")
    service = tmp_path / "bots.toml"
    service.write_text(
        '[bots.alpha]\ncatalog = "a.json"\ntoken_env = "MISSING_TOKEN"\n\n'
        '[bots.beta]\ncatalog = "b.json"\ntoken_env = "OTHER_MISSING"\n',
        encoding="utf-8",
    )
    monkeypatch.delenv("MISSING_TOKEN", raising=False)
    monkeypatch.delenv("OTHER_MISSING", raising=False)
    main(["--config", str(service), "--check"])
    output = capsys.readouterr().out
    assert "alpha: Quotes: 2, audio: 0" in output
    assert "beta: Quotes: 1, audio: 0" in output


def test_offline_check_with_implicit_run(tmp_path: Path, monkeypatch, capsys):
    _write_catalog(tmp_path)
    service = tmp_path / "bots.toml"
    service.write_text(
        '[bots.alpha]\ncatalog = "catalog.json"\ntoken_env = "MISSING_TOKEN"\n',
        encoding="utf-8",
    )
    monkeypatch.delenv("MISSING_TOKEN", raising=False)
    monkeypatch.setattr(
        sys, "argv", ["subquote-bot", "--config", str(service), "--check"]
    )
    main()
    assert "alpha: Quotes: 1, audio: 0" in capsys.readouterr().out


def test_direct_catalog_sqlite_and_overrides(tmp_path: Path, capsys):
    from subquote_bot.store import (
        CATALOG_DB_FILENAME,
        QuoteInput,
        init_catalog_db,
        open_quote_store,
        replace_source_quotes,
    )

    anime_dir = tmp_path / "anime"
    anime_dir.mkdir()
    db_path = anime_dir / CATALOG_DB_FILENAME
    with closing(init_catalog_db(db_path)) as conn:
        replace_source_quotes(
            conn,
            subtitle_name="show_01.ass",
            subtitle_sha256="s1",
            media_name="01.mkv",
            media_fingerprint="m1",
            audio_track=0,
            audio_mode="voice",
            params_hash="p1",
            work="Show",
            episode="E01",
            quotes=[
                QuoteInput(
                    cue_index=1,
                    text="你好世界",
                    work="Show",
                    episode="E01",
                    timestamp="00:00:01",
                    start_ms=1000,
                    end_ms=2000,
                    audio_path="clips/aa/aaa.ogg",
                    audio_digest="aaa",
                    audio_mode="voice",
                    search_text=search_key(
                        format_quote_text(
                            "你好世界", work="Show", episode="E01", timestamp="00:00:01"
                        )
                    ),
                )
            ],
        )

    service = tmp_path / "bots.toml"
    service.write_text(
        "[bots.anime]\n"
        'catalog = "anime/catalog.sqlite3"\n'
        'token = "anime-token"\n'
        "page_size = 20\n"
        "show_source_in_message = true\n"
        "show_source_in_inline = false\n"
        'url_prefix = "https://cdn.example.org/anime/"\n',
        encoding="utf-8",
    )
    (bot,) = load_bot_configs(config_path=service)
    assert bot.name == "anime"
    assert bot.catalog.catalog_db == db_path.resolve()
    assert bot.catalog.base_dir == anime_dir.resolve()
    assert bot.catalog.page_size == 20
    assert bot.catalog.show_source_in_message is True
    assert bot.catalog.show_source_in_inline is False
    assert bot.catalog.url_prefix == "https://cdn.example.org/anime/"
    with closing(open_quote_store(bot.catalog)) as store:
        assert store.has_local_audio() is False
        items, _ = store.search("你好", "", 5)
        assert items[0].quote.audio == "https://cdn.example.org/anime/clips/aa/aaa.ogg"

    main(["--config", str(service), "--check"])
    assert "anime: Quotes: 1, audio: 1" in capsys.readouterr().out


def test_direct_catalog_sqlite_empty_missing_and_invalid(tmp_path: Path):
    service = tmp_path / "bots.toml"
    service.write_text(
        '[bots.a]\ncatalog = "missing.sqlite3"\ntoken = "x"\n', encoding="utf-8"
    )
    with pytest.raises(ValueError, match="missing.sqlite3"):
        load_bot_configs(config_path=service)

    empty_db = tmp_path / "empty.sqlite3"
    from subquote_bot.store import init_catalog_db

    with closing(init_catalog_db(empty_db)):
        pass
    service.write_text(
        '[bots.a]\ncatalog = "empty.sqlite3"\ntoken = "x"\n', encoding="utf-8"
    )
    with pytest.raises(ValueError, match="No quotes found"):
        load_bot_configs(config_path=service)


def test_run_cli_rejects_removed_single_bot_options(tmp_path: Path):
    service = tmp_path / "bots.toml"
    service.write_text(
        '[bots.a]\ncatalog = "catalog.json"\ntoken = "x"\n', encoding="utf-8"
    )
    parser = create_parser()
    for options in (["--token", "other"], ["--upload-chat-id", "-1001"]):
        with pytest.raises(SystemExit):
            parser.parse_args(["run", "--config", str(service), *options])

    with pytest.raises(SystemExit) as exit_info:
        main(["--config", str(_write_catalog(tmp_path)), "--check"])
    assert exit_info.value.code == 2
