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


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"quotes": []}, "No quotes found"),
        ({"quotes": [{}]}, "text or audio"),
        ({"quotes": [" "]}, "quotes"),
        ({"quotes": ["x" * 4097]}, "4096"),
        ({"quotes": [{"audio": "relative.mp3"}]}, "url_prefix"),
        ({"quotes": [{"audio": "ftp://example.org/x.mp3"}]}, "http"),
        ({"quotes": [{"audio": "/missing.mp3"}], "upload_chat_id": 1}, "MP3"),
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
        "url_prefix: https://example.org/media\nquotes: [hello, {audio: test.mp3}]"
    )
    monkeypatch.delenv("BOT_TOKEN", raising=False)
    monkeypatch.setattr(sys, "argv", ["subquote-bot", "--config", str(path), "--check"])
    main()
    assert "Quotes: 2, audio: 1" in capsys.readouterr().out
