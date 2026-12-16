import asyncio
import json
import logging
import os
import signal
from pathlib import Path
from types import SimpleNamespace

import pytest
from telegram import Update
from telegram.error import BadRequest, NetworkError
from telegram.request import HTTPXRequest

from subquote_bot.bot import Catalog, build_application, handle_error, run_bots
from subquote_bot.config import BotConfig, load_catalog


@pytest.fixture
def catalog(tmp_path: Path) -> Catalog:
    path = tmp_path / "config.toml"
    path.write_text(
        'page_size = 2\nquotes = ["月亮 A", "A", "月 B a", "月 a", "月"]',
        encoding="utf-8",
    )
    return Catalog(load_catalog(config_path=path), {})


def test_random_page(catalog: Catalog):
    results, offset = catalog.search("  \t")
    assert len({item.id for item in results}) == 2
    assert offset == ""


def test_search_pagination(catalog: Catalog):
    results, offset = catalog.search("a   月")
    assert [item.id for item in results] == ["0", "2"]
    assert offset == "2"
    last, offset = catalog.search("A 月", offset)
    assert [item.id for item in last] == ["3"]
    assert offset == ""
    assert catalog.search("太阳") == ([], "")
    assert catalog.search("月", "2")[1] == ""


def test_quote_metadata_formatting_and_search(tmp_path: Path):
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
                    },
                    {
                        "text": "晚安",
                        "audio": "https://example.org/a.ogg",
                        "work": "Show",
                        "episode": "E03",
                        "timestamp": "00:00:05",
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    catalog = Catalog(load_catalog(config_path=path), {})

    results, _ = catalog.search("S01E02")
    assert len(results) == 1
    article = results[0].to_dict()
    message_content = article["input_message_content"]
    assert message_content["message_text"] == "你好"
    assert message_content["parse_mode"] == "HTML"
    assert article["description"] == "Show · S01E02 · 00:01:02"

    results, _ = catalog.search("show e03")
    assert len(results) == 1
    assert results[0].to_dict()["title"] == "晚安 · Show · E03 · 00:00:05"
    assert results[0].to_dict()["caption"] == "晚安"
    assert results[0].to_dict()["parse_mode"] == "HTML"


def test_source_display_configuration(tmp_path: Path):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "show_source_in_message": True,
                "show_source_in_inline": False,
                "quotes": [
                    {
                        "text": "你好",
                        "work": "Show",
                        "episode": "S01E02",
                        "timestamp": "00:01:02",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    catalog = Catalog(load_catalog(config_path=path), {})
    results, _ = catalog.search("S01E02")
    assert len(results) == 1
    result = results[0].to_dict()
    message_content = result["input_message_content"]
    assert message_content["message_text"] == "你好\n\n<i>Show · S01E02 · 00:01:02</i>"
    assert message_content["parse_mode"] == "HTML"
    assert result.get("description") is None


def test_telegram_round_trip(tmp_path: Path, monkeypatch):
    """Exercise real SDK dispatch and serialization with an offline Bot API."""
    path = tmp_path / "config.toml"
    clip = tmp_path / "rain.mp3"
    clip.write_bytes(b"first")
    path.write_text(
        f"""
        upload_chat_id = 42
        url_prefix = "https://example.org/clips"
        quotes = [
            "雨 <text> & *",
            {{text = "雨声", audio = "a b.mp3"}},
            {{audio = "https://cdn.example.org/雨天.mp3"}},
            {{text = "下雨", audio = "{clip}", work = "Weather", timestamp = "00:00:05"}},
        ]
    """,
        encoding="utf-8",
    )
    config = BotConfig("test", "123:test", load_catalog(config_path=path))
    uploads = []
    performers = []
    answers = []

    async def request(self, url, request_data, **kwargs):
        match url.split("/")[-1]:
            case "getMe":
                result = {
                    "id": 123,
                    "first_name": "Bot",
                    "username": "test_bot",
                    "is_bot": True,
                    "supports_inline_queries": True,
                }
            case "sendAudio":
                assert request_data.parameters["chat_id"] == 42
                uploads.append(request_data.multipart_data["audio"][1])
                performers.append(request_data.parameters.get("performer"))
                result = {
                    "message_id": 1,
                    "date": 1,
                    "chat": {"id": 42, "type": "private"},
                    "audio": {
                        "file_id": "cached",
                        "file_unique_id": "id",
                        "duration": 1,
                    },
                }
            case "answerInlineQuery":
                answers.append(request_data.parameters)
                result = True
            case _:
                raise AssertionError(url)
        return 200, json.dumps({"ok": True, "result": result}).encode()

    monkeypatch.setattr(HTTPXRequest, "do_request", request)

    async def dispatch():
        async with build_application(config) as app:
            assert app.post_init
            await app.post_init(app)
            update = Update.de_json(
                {
                    "update_id": 1,
                    "inline_query": {
                        "id": "query",
                        "from": {"id": 12, "first_name": "User", "is_bot": False},
                        "query": "雨",
                        "offset": "",
                    },
                },
                app.bot,
            )
            await app.process_update(update)

    asyncio.run(dispatch())
    assert uploads == [b"first"]
    assert performers == ["Weather · 00:00:05"]
    answer = answers[0]
    assert answer["inline_query_id"] == "query"
    assert answer["cache_time"] == 0
    assert answer["next_offset"] == ""
    text, relative, absolute, local = answer["results"]
    assert text["input_message_content"]["message_text"] == "雨 &lt;text&gt; &amp; *"
    assert text["input_message_content"]["parse_mode"] == "HTML"
    assert relative["audio_url"] == "https://example.org/clips/a%20b.mp3"
    assert absolute["audio_url"] == "https://cdn.example.org/%E9%9B%A8%E5%A4%A9.mp3"
    assert absolute["caption"] == "雨天"
    assert local["audio_file_id"] == "cached"
    assert local["caption"] == "下雨"
    assert "audio_url" not in local

    asyncio.run(dispatch())
    assert uploads == [b"first"]
    clip.write_bytes(b"replacement")
    asyncio.run(dispatch())
    assert uploads == [b"first", b"replacement"]
    assert performers == ["Weather · 00:00:05", "Weather · 00:00:05"]


def test_telegram_voice_round_trip(tmp_path: Path, monkeypatch):
    """Exercise voice upload (sendVoice) and inline voice results."""
    path = tmp_path / "config.toml"
    clip = tmp_path / "rain.ogg"
    clip.write_bytes(b"voice-first")
    path.write_text(
        f"""
        upload_chat_id = 42
        url_prefix = "https://example.org/clips"
        audio_mode = "voice"
        quotes = [
            {{text = "雨声", audio = "a b.ogg"}},
            {{text = "下雨", audio = "{clip}"}},
        ]
    """,
        encoding="utf-8",
    )
    config = BotConfig("test", "123:test", load_catalog(config_path=path))
    uploads = []
    answers = []

    async def request(self, url, request_data, **kwargs):
        match url.split("/")[-1]:
            case "getMe":
                result = {
                    "id": 123,
                    "first_name": "Bot",
                    "username": "test_bot",
                    "is_bot": True,
                    "supports_inline_queries": True,
                }
            case "sendVoice":
                assert request_data.parameters["chat_id"] == 42
                uploads.append(request_data.multipart_data["voice"][1])
                result = {
                    "message_id": 1,
                    "date": 1,
                    "chat": {"id": 42, "type": "private"},
                    "voice": {
                        "file_id": "voice-cached",
                        "file_unique_id": "vid",
                        "duration": 1,
                    },
                }
            case "answerInlineQuery":
                answers.append(request_data.parameters)
                result = True
            case _:
                raise AssertionError(url)
        return 200, json.dumps({"ok": True, "result": result}).encode()

    monkeypatch.setattr(HTTPXRequest, "do_request", request)

    async def dispatch():
        async with build_application(config) as app:
            assert app.post_init
            await app.post_init(app)
            update = Update.de_json(
                {
                    "update_id": 1,
                    "inline_query": {
                        "id": "query",
                        "from": {"id": 12, "first_name": "User", "is_bot": False},
                        "query": "雨",
                        "offset": "",
                    },
                },
                app.bot,
            )
            await app.process_update(update)

    asyncio.run(dispatch())
    assert uploads == [b"voice-first"]
    relative, local = answers[0]["results"]
    assert relative["type"] == "voice"
    assert relative["voice_url"] == "https://example.org/clips/a%20b.ogg"
    assert relative["title"] == "雨声"
    assert relative["caption"] == "雨声"
    assert local["type"] == "voice"
    assert local["voice_file_id"] == "voice-cached"
    assert local["title"] == "下雨"
    assert local["caption"] == "下雨"
    assert "voice_url" not in local

    asyncio.run(dispatch())
    assert uploads == [b"voice-first"]
    clip.write_bytes(b"voice-replacement")
    asyncio.run(dispatch())
    assert uploads == [b"voice-first", b"voice-replacement"]


def test_expired_inline_query_and_network_error_handling(
    catalog: Catalog, caplog: pytest.LogCaptureFixture
):
    async def expired_answer(*args, **kwargs):
        raise BadRequest(
            "Query is too old and response timeout expired or query id is invalid"
        )

    async def other_bad_request(*args, **kwargs):
        raise BadRequest("VOICE_FILE_ID_INVALID")

    expired_update = SimpleNamespace(
        inline_query=SimpleNamespace(query="月", offset="", answer=expired_answer)
    )
    asyncio.run(catalog.answer(expired_update, SimpleNamespace()))  # type: ignore[arg-type]

    bad_update = SimpleNamespace(
        inline_query=SimpleNamespace(query="月", offset="", answer=other_bad_request)
    )
    with pytest.raises(BadRequest, match="VOICE_FILE_ID_INVALID"):
        asyncio.run(catalog.answer(bad_update, SimpleNamespace()))  # type: ignore[arg-type]

    with caplog.at_level(logging.WARNING, logger="subquote_bot.bot"):
        asyncio.run(
            handle_error(
                None,
                SimpleNamespace(error=NetworkError("Server disconnected")),  # type: ignore[arg-type]
            )
        )
    assert any(
        record.levelno == logging.WARNING and "Server disconnected" in record.message
        for record in caplog.records
    )


def test_run_bots_starts_and_stops_all_applications(monkeypatch):
    events = []

    class FakeUpdater:
        def __init__(self, name: str):
            self.name = name
            self.running = False

        async def start_polling(self, **kwargs):
            assert kwargs["allowed_updates"] == [Update.INLINE_QUERY]
            assert kwargs["drop_pending_updates"] is True
            events.append(f"{self.name}:poll")
            self.running = True

        async def stop(self):
            events.append(f"{self.name}:updater-stop")
            self.running = False

    class FakeApp:
        def __init__(self, name: str):
            self.name = name
            self.updater = FakeUpdater(name)
            self.running = False

        async def initialize(self):
            events.append(f"{self.name}:initialize")

        async def post_init(self, app):
            events.append(f"{app.name}:post-init")

        async def start(self):
            events.append(f"{self.name}:start")
            self.running = True
            if self.name == "b":
                asyncio.get_running_loop().call_soon(
                    os.kill, os.getpid(), signal.SIGINT
                )

        async def stop(self):
            events.append(f"{self.name}:stop")
            self.running = False

        async def post_stop(self, app):
            events.append(f"{app.name}:post-stop")

        async def shutdown(self):
            events.append(f"{self.name}:shutdown")

        async def post_shutdown(self, app):
            events.append(f"{app.name}:post-shutdown")

    monkeypatch.setattr(
        "subquote_bot.bot.build_application",
        lambda config: FakeApp(config.name),
    )
    asyncio.run(
        run_bots(
            [
                SimpleNamespace(name="a"),  # type: ignore[list-item]
                SimpleNamespace(name="b"),  # type: ignore[list-item]
            ]
        )
    )
    assert events == [
        "a:initialize",
        "a:post-init",
        "b:initialize",
        "b:post-init",
        "a:poll",
        "a:start",
        "b:poll",
        "b:start",
        "b:updater-stop",
        "b:stop",
        "b:post-stop",
        "b:shutdown",
        "b:post-shutdown",
        "a:updater-stop",
        "a:stop",
        "a:post-stop",
        "a:shutdown",
        "a:post-shutdown",
    ]
