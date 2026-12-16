import asyncio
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
    path = tmp_path / "quotes.txt"
    path.write_text("hello")
    token = "123456:test-secret"
    monkeypatch.setenv("BOT_TOKEN", token)
    monkeypatch.setattr(sys, "argv", ["subquote-bot", "--quotes", str(path)])
    monkeypatch.setattr(logging.root, "handlers", [])
    response = AsyncMock(return_value=(code, json.dumps(payload).encode()))
    monkeypatch.setattr(HTTPXRequest, "do_request", response)

    # run_polling takes ownership of the event loop and closes it on shutdown.
    asyncio.set_event_loop(asyncio.new_event_loop())
    try:
        with pytest.raises(SystemExit) as exit_info:
            main()
    finally:
        asyncio.set_event_loop(None)
    assert exit_info.value.code == 2
    stderr = capsys.readouterr().err
    assert expected in stderr
    assert token not in stderr
    response.assert_awaited_once()


def test_upload_chat_id_env_precedence(tmp_path, monkeypatch):
    from subquote_bot.cli import create_parser
    from subquote_bot.config import load_config

    config_file = tmp_path / "config.json"
    config_file.write_text(
        json.dumps({"upload_chat_id": "@from_config", "quotes": ["hi"]}),
        encoding="utf-8",
    )

    monkeypatch.setenv("UPLOAD_CHAT_ID", " -100999 ")
    args = create_parser().parse_args(["run", "--config", str(config_file)])
    assert (
        load_config(
            config_path=args.config, upload_chat_id=args.upload_chat_id
        ).upload_chat_id
        == "-100999"
    )

    args_cli = create_parser().parse_args(
        ["run", "--config", str(config_file), "--upload-chat-id", "@from_cli"]
    )
    assert (
        load_config(
            config_path=args_cli.config, upload_chat_id=args_cli.upload_chat_id
        ).upload_chat_id
        == "@from_cli"
    )

    monkeypatch.setenv("UPLOAD_CHAT_ID", "   ")
    args_blank = create_parser().parse_args(["run", "--config", str(config_file)])
    assert (
        load_config(
            config_path=args_blank.config, upload_chat_id=args_blank.upload_chat_id
        ).upload_chat_id
        == "@from_config"
    )
