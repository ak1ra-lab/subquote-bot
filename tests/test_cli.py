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
