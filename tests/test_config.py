import json
import sys
from pathlib import Path

import pytest

from subquote_bot.cli import main
from subquote_bot.config import Quote, load_bot_configs, load_catalog


def test_plain_text(tmp_path: Path):
    (tmp_path / "quotes.txt").write_bytes(
        "\ufeff 你好 \r\n\r\n你好\r\n#台词\n".encode()
    )
    path = tmp_path / "config.toml"
    path.write_text('quotes_file = "quotes.txt"\n', encoding="utf-8")
    catalog = load_catalog(config_path=path)
    assert catalog.quotes == (Quote("你好"), Quote("#台词"))


@pytest.mark.parametrize(
    ("extension", "content"),
    [
        (
            "toml",
            'quotes_file = "q.txt"\nquotes = ["乙", {text="丙"}]',
        ),
        ("yaml", 'quotes_file: q.txt\nquotes: ["乙", {text: "丙"}]'),
        (
            "json",
            '{"quotes_file":"q.txt","quotes":["乙",{"text":"丙"}]}',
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


def test_audio_mode_inference_and_validation(tmp_path: Path):
    ogg = tmp_path / "clip.ogg"
    mp3 = tmp_path / "clip.mp3"
    ogg.write_bytes(b"ogg")
    mp3.write_bytes(b"mp3")

    data = {
        "url_prefix": "https://example.org/clips",
        "quotes": [
            {"text": "Voice local", "audio": str(ogg)},
            {"text": "Audio local", "audio": str(mp3)},
            {"text": "Voice remote", "audio": "a.ogg"},
            {"text": "Audio remote", "audio": "b.mp3"},
        ],
    }
    path = tmp_path / "config.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    catalog = load_catalog(config_path=path)
    assert catalog.quotes == (
        Quote("Voice local", ogg, "voice"),
        Quote("Audio local", mp3, "audio"),
        Quote("Voice remote", "https://example.org/clips/a.ogg", "voice"),
        Quote("Audio remote", "https://example.org/clips/b.mp3", "audio"),
    )

    path.write_text(json.dumps({**data, "audio_mode": "voice"}), encoding="utf-8")
    with pytest.raises(ValueError, match=r"\.ogg"):
        load_catalog(config_path=path)
    path.write_text(json.dumps({**data, "audio_mode": "audio"}), encoding="utf-8")
    with pytest.raises(ValueError, match=r"\.mp3"):
        load_catalog(config_path=path)


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"quotes": []}, "No quotes found"),
        ({"quotes": [{}]}, "text or audio"),
        ({"quotes": [" "]}, "quotes"),
        ({"quotes": ["x" * 4097]}, "4096"),
        ({"quotes": [{"audio": "relative.mp3"}]}, "url_prefix"),
        ({"quotes": [{"audio": "ftp://example.org/x.mp3"}]}, "http"),
        (
            {"quotes": [{"audio": "/missing.mp3"}], "upload_chat_id": 1},
            r"\.ogg or \.mp3",
        ),
        ({"quotes": [{"audio": "/missing.ogg"}], "audio_mode": "voice"}, r"\.ogg"),
        ({"quotes": ["x"], "audio_mode": "flac"}, "audio_mode"),
        (
            {"quotes": [{"audio": "../x.mp3"}], "url_prefix": "https://a.com"},
            "url_prefix",
        ),
        ({"quotes": ["x"], "url_prefix": "https://a.com/clips?token=1"}, "url_prefix"),
        ({"quotes": ["x"], "url_prefix": "https://a.com/clips#frag"}, "url_prefix"),
        ({"quotes": ["x"], "page_size": 51}, "page_size"),
        ({"quotes": ["x"], "unknown": 42}, "unknown"),
        ({"quotes": ["x"], "token": "secret"}, "token"),
    ],
)
def test_invalid_config(tmp_path: Path, data: dict, message: str):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match=message) as error:
        load_catalog(config_path=path)
    assert "secret" not in str(error.value)


def test_admin_ids_config_and_multi_bot_override(tmp_path: Path):
    catalog_path = tmp_path / "catalog.json"
    catalog_path.write_text(
        json.dumps({"quotes": ["hi"], "admin_ids": [100, 200, 100]}),
        encoding="utf-8",
    )
    catalog = load_catalog(config_path=catalog_path)
    assert catalog.admin_ids == (100, 200)

    service = tmp_path / "bots.toml"
    service.write_text(
        '[bots.alpha]\ncatalog = "catalog.json"\ntoken = "secret"\nadmin_ids = [300]\n',
        encoding="utf-8",
    )
    (bot,) = load_bot_configs(config_path=service)
    assert bot.catalog.admin_ids == (300,)

    service.write_text(
        '[bots.alpha]\ncatalog = "catalog.json"\ntoken = "secret"\n',
        encoding="utf-8",
    )
    (bot,) = load_bot_configs(config_path=service)
    assert bot.catalog.admin_ids == (100, 200)


def test_single_bot_token_env(tmp_path: Path, monkeypatch):
    path = tmp_path / "config.toml"
    path.write_text('quotes = ["hello"]', encoding="utf-8")
    monkeypatch.setenv("BOT_TOKEN", " secret-token ")
    (bot,) = load_bot_configs(config_path=path)
    assert bot.name == "config"
    assert bot.token == "secret-token"
    assert "secret-token" not in repr(bot)

    monkeypatch.delenv("BOT_TOKEN")
    with pytest.raises(ValueError, match="bot token"):
        load_bot_configs(config_path=path)
    (checked,) = load_bot_configs(config_path=path, require_tokens=False)
    assert checked.token is None


def test_single_bot_blank_token_is_missing(tmp_path: Path, monkeypatch):
    path = tmp_path / "config.toml"
    path.write_text('quotes = ["hello"]', encoding="utf-8")
    monkeypatch.setenv("BOT_TOKEN", "   ")

    with pytest.raises(ValueError, match="bot token"):
        load_bot_configs(config_path=path)
    (checked,) = load_bot_configs(config_path=path, require_tokens=False)
    assert checked.token is None

    with pytest.raises(ValueError, match="bot token"):
        load_bot_configs(config_path=path, token="   ")
    (checked,) = load_bot_configs(config_path=path, token="   ", require_tokens=False)
    assert checked.token is None


def test_service_config_rejects_reserved_names_and_duplicate_tokens(tmp_path: Path):
    (tmp_path / "catalog.json").write_text('{"quotes": ["hi"]}', encoding="utf-8")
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
    (tmp_path / "catalog.json").write_text('{"quotes": ["hi"]}', encoding="utf-8")
    service = tmp_path / "bots.toml"
    service.write_text(
        '[bots." alpha "]\ncatalog = "catalog.json"\ntoken = "x"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        load_bot_configs(config_path=service)


def test_service_config(tmp_path: Path, monkeypatch):
    for name in ("alpha", "beta"):
        directory = tmp_path / name
        directory.mkdir()
        (directory / "catalog.json").write_text(
            json.dumps({"quotes": [name]}), encoding="utf-8"
        )
    service = tmp_path / "bots.toml"
    service.write_text(
        "[bots.alpha]\n"
        'catalog = "alpha/catalog.json"\n'
        'token_env = "ALPHA_TOKEN"\n'
        "\n"
        "[bots.beta]\n"
        'catalog = "beta/catalog.json"\n'
        'token = "literal-token"\n'
        "upload_chat_id = -1001\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("ALPHA_TOKEN", " alpha-secret ")
    configs = load_bot_configs(config_path=service)
    assert [config.name for config in configs] == ["alpha", "beta"]
    assert [config.token for config in configs] == ["alpha-secret", "literal-token"]
    assert "alpha-secret" not in repr(configs[0])
    assert configs[0].catalog.quotes == (Quote("alpha"),)
    shared_cache = tmp_path / "subquote-bot.sqlite3"
    assert configs[0].catalog.cache_path == shared_cache
    assert configs[1].catalog.cache_path == shared_cache
    assert configs[1].catalog.upload_chat_id == -1001

    monkeypatch.delenv("ALPHA_TOKEN")
    with pytest.raises(ValueError, match="ALPHA_TOKEN"):
        load_bot_configs(config_path=service)
    checked = load_bot_configs(config_path=service, require_tokens=False)
    assert [config.token for config in checked] == [None, "literal-token"]


def test_service_config_cannot_mix_single_bot_options(tmp_path: Path):
    (tmp_path / "catalog.json").write_text('{"quotes": ["hi"]}', encoding="utf-8")
    service = tmp_path / "bots.toml"
    service.write_text(
        '[bots.a]\ncatalog = "catalog.json"\ntoken = "x"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Single-bot options"):
        load_bot_configs(config_path=service, token="other")


def test_service_config_rejects_legacy_list(tmp_path: Path):
    service = tmp_path / "bots.toml"
    service.write_text(
        '[[bots]]\nname = "a"\ncatalog = "catalog.json"\ntoken = "x"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match=r"\[bots\.name\]"):
        load_bot_configs(config_path=service)


def test_service_config_validates_names_and_hides_token(tmp_path: Path):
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


def test_offline_check(tmp_path, monkeypatch, capsys):
    path = tmp_path / "config.yml"
    path.write_text(
        "url_prefix: https://example.org/media\nquotes: [hello, {audio: test.ogg}]"
    )
    monkeypatch.delenv("BOT_TOKEN", raising=False)
    monkeypatch.setattr(sys, "argv", ["subquote-bot", "--config", str(path), "--check"])
    main()
    assert "Quotes: 2, audio: 1" in capsys.readouterr().out


def test_service_offline_check(tmp_path, monkeypatch, capsys):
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


def test_direct_catalog_sqlite_single_and_multi_bot_overrides(
    tmp_path: Path, monkeypatch, capsys
):
    from contextlib import closing

    from subquote_bot.config import format_quote_text, search_key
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

    # Single-bot --config pointing directly at catalog.sqlite3
    monkeypatch.setenv("BOT_TOKEN", "direct-token")
    (single,) = load_bot_configs(config_path=db_path)
    assert single.token == "direct-token"
    assert single.catalog.quotes_db == db_path.resolve()
    assert single.catalog.cache_path == anime_dir / "subquote-bot.sqlite3"

    monkeypatch.delenv("BOT_TOKEN")
    main(["--config", str(db_path), "--check"])
    assert "catalog: Quotes: 1, audio: 1" in capsys.readouterr().out

    # Multi-bot bots.toml pointing directly at catalog.sqlite3 with per-bot overrides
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
    assert bot.catalog.quotes_db == db_path.resolve()
    assert bot.catalog.page_size == 20
    assert bot.catalog.show_source_in_message is True
    assert bot.catalog.show_source_in_inline is False
    assert bot.catalog.url_prefix == "https://cdn.example.org/anime/"
    with closing(open_quote_store(bot.catalog)) as store:
        assert store.has_local_audio() is False
        items, _ = store.search("你好", "", 5)
        assert items[0].quote.audio == "https://cdn.example.org/anime/clips/aa/aaa.ogg"
