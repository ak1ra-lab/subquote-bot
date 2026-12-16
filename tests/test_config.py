import json
import sys
from pathlib import Path

import pytest

from subquote_bot.cli import main
from subquote_bot.config import Quote, load_config


def test_plain_text(tmp_path: Path):
    path = tmp_path / "quotes.txt"
    path.write_bytes("\ufeff 你好 \r\n\r\n你好\r\n#台词\n".encode())
    config = load_config(quotes_file=path, token="secret")
    assert config.quotes == (Quote("你好"), Quote("#台词"))
    assert config.token == "secret"
    assert "secret" not in repr(config)


@pytest.mark.parametrize(
    ("extension", "content"),
    [
        (
            "toml",
            'token = "secret"\nquotes_file = "q.txt"\nquotes = ["乙", {text="丙"}]',
        ),
        ("yaml", 'token: secret\nquotes_file: q.txt\nquotes: ["乙", {text: "丙"}]'),
        (
            "json",
            '{"token":"secret","quotes_file":"q.txt","quotes":["乙",{"text":"丙"}]}',
        ),
    ],
)
def test_config_formats(tmp_path: Path, extension: str, content: str):
    config_path = tmp_path / f"config.{extension}"
    config_path.write_text(content, encoding="utf-8")
    (tmp_path / "q.txt").write_text("甲\n乙", encoding="utf-8")
    config = load_config(config_path=config_path)
    assert config.quotes == (Quote("甲"), Quote("乙"), Quote("丙"))
    assert config.token == "secret"
    assert load_config(config_path=config_path, token="override").token == "override"


def test_explicit_sources_override_config(tmp_path: Path):
    (tmp_path / "from_config.txt").write_text("configured", encoding="utf-8")
    explicit = tmp_path / "explicit.txt"
    explicit.write_text("explicit", encoding="utf-8")
    subtitle = tmp_path / "from_config.srt"
    subtitle.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nConfigured subtitle\n",
        encoding="utf-8",
    )
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        'quotes_file = "from_config.txt"\n'
        'subtitles = ["from_config.srt"]\n'
        'quotes = ["tail"]\n',
        encoding="utf-8",
    )
    config = load_config(config_path=config_path, quotes_file=explicit, subtitles=[])
    assert config.quotes == (Quote("explicit"), Quote("tail"))


def test_relative_local_audio(tmp_path: Path):
    clips = tmp_path / "clips"
    clips.mkdir()
    clip = clips / "night.ogg"
    clip.write_bytes(b"ogg")
    path = tmp_path / "config.toml"
    path.write_text('quotes = [{text = "晚安", audio = "clips/night.ogg"}]')
    config = load_config(config_path=path)
    assert config.quotes == (Quote("晚安", clip.resolve(), "voice"),)


def test_audio_mode_inference_and_validation(tmp_path: Path):
    ogg = tmp_path / "clip.ogg"
    mp3 = tmp_path / "clip.mp3"
    ogg.write_bytes(b"ogg")
    mp3.write_bytes(b"mp3")

    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "url_prefix": "https://example.org/clips",
                "quotes": [
                    {"text": "Voice local", "audio": str(ogg)},
                    {"text": "Audio local", "audio": str(mp3)},
                    {"text": "Voice remote", "audio": "a.ogg"},
                    {"text": "Audio remote", "audio": "b.mp3"},
                ],
            }
        )
    )
    config = load_config(config_path=path)
    assert config.quotes == (
        Quote("Voice local", ogg, "voice"),
        Quote("Audio local", mp3, "audio"),
        Quote("Voice remote", "https://example.org/clips/a.ogg", "voice"),
        Quote("Audio remote", "https://example.org/clips/b.mp3", "audio"),
    )

    with pytest.raises(ValueError, match=r"\.ogg"):
        load_config(config_path=path, audio_mode="voice")
    with pytest.raises(ValueError, match=r"\.mp3"):
        load_config(config_path=path, audio_mode="audio")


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
        ({"quotes": ["x"], "page_size": 51}, "page_size"),
        ({"quotes": ["x"], "unknown": 42}, "unknown"),
    ],
)
def test_invalid_config(tmp_path: Path, data: dict, message: str):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"token": "secret", **data}))
    with pytest.raises(ValueError, match=message) as error:
        load_config(config_path=path)
    assert "secret" not in str(error.value)


def test_offline_check(tmp_path, monkeypatch, capsys):
    path = tmp_path / "config.yml"
    path.write_text(
        "url_prefix: https://example.org/media\nquotes: [hello, {audio: test.ogg}]"
    )
    monkeypatch.delenv("BOT_TOKEN", raising=False)
    monkeypatch.setattr(sys, "argv", ["subquote-bot", "--config", str(path), "--check"])
    main()
    assert "Quotes: 2, audio: 1" in capsys.readouterr().out
