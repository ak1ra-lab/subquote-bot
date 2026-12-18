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

from subquote_bot import __version__
from subquote_bot.bot import Catalog, build_application, handle_error, run_bots
from subquote_bot.config import (
    BotConfig,
    CatalogConfig,
    RuntimeSettings,
    load_bot_configs,
    load_catalog,
)


def _load_catalog(path: Path, **runtime: object) -> CatalogConfig:
    return load_catalog(
        config_path=path,
        runtime=RuntimeSettings(**runtime),  # type: ignore[arg-type]
    )


@pytest.fixture
def catalog(tmp_path: Path) -> Catalog:
    path = tmp_path / "config.toml"
    path.write_text(
        'quotes = ["月亮 A", "A", "月 B a", "月 a", "月"]',
        encoding="utf-8",
    )
    return Catalog(_load_catalog(path, page_size=2), {})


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
    catalog = Catalog(
        _load_catalog(
            path,
            show_source_in_message=True,
            show_source_in_inline=False,
        ),
        {},
    )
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
        quotes = [
            "雨 <text> & *",
            {{text = "雨声", audio = "a b.mp3"}},
            {{audio = "https://cdn.example.org/雨天.mp3"}},
            {{text = "下雨", audio = "{clip}", work = "Weather", timestamp = "00:00:05"}},
        ]
    """,
        encoding="utf-8",
    )
    config = BotConfig(
        "test",
        "123:test",
        _load_catalog(
            path,
            upload_chat_id=42,
            url_prefix="https://example.org/clips",
        ),
    )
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
            case "setMyCommands":
                result = True
            case _:
                raise AssertionError(url)
        return 200, json.dumps({"ok": True, "result": result}).encode()

    monkeypatch.setattr(HTTPXRequest, "do_request", request)

    async def dispatch():
        async with build_application(config) as app:
            assert app.post_init and app.post_shutdown
            await app.post_init(app)
            try:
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
            finally:
                await app.post_shutdown(app)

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


def test_slash_commands_dispatch(tmp_path: Path, monkeypatch):
    path = tmp_path / "config.toml"
    path.write_text(
        """
        quotes = [
            { text = "月亮 A", work = "Alpha", episode = "E01", timestamp = "00:00:01" },
            { text = "太阳 B", work = "Beta" },
        ]
        """,
        encoding="utf-8",
    )
    config = BotConfig("test", "123:test", _load_catalog(path, page_size=2))
    messages: list[dict] = []
    edited_messages: list[dict] = []
    registered_commands: list[dict] = []

    async def request(self, url, request_data, **kwargs):
        method = url.split("/")[-1]
        match method:
            case "getMe":
                result = {
                    "id": 123,
                    "first_name": "Bot",
                    "username": "test_bot",
                    "is_bot": True,
                    "supports_inline_queries": True,
                }
            case "setMyCommands":
                registered_commands.append(request_data.parameters)
                result = True
            case "sendMessage":
                messages.append(request_data.parameters)
                result = {
                    "message_id": 1,
                    "date": 1,
                    "chat": {"id": 42, "type": "private"},
                    "text": request_data.parameters.get("text", ""),
                }
            case "answerCallbackQuery":
                assert request_data.parameters["callback_query_id"] == "cb1"
                result = True
            case "editMessageText":
                edited_messages.append(request_data.parameters)
                result = {
                    "message_id": 5,
                    "date": 1,
                    "chat": {"id": 42, "type": "private"},
                    "text": request_data.parameters.get("text", ""),
                }
            case _:
                raise AssertionError(url)
        return 200, json.dumps({"ok": True, "result": result}).encode()

    monkeypatch.setattr(HTTPXRequest, "do_request", request)

    def command_update(app, uid: int, text: str, command: str):
        return Update.de_json(
            {
                "update_id": uid,
                "message": {
                    "message_id": uid,
                    "date": 1,
                    "chat": {"id": 42, "type": "private"},
                    "from": {
                        "id": 7,
                        "is_bot": False,
                        "first_name": "User",
                    },
                    "text": text,
                    "entities": [
                        {
                            "type": "bot_command",
                            "offset": 0,
                            "length": len(command),
                        }
                    ],
                },
            },
            app.bot,
        )

    async def scenario():
        async with build_application(config) as app:
            assert app.post_init and app.post_shutdown
            await app.post_init(app)
            commands = [
                (1, "/start", "/start"),
                (2, "/help", "/help"),
                (3, "/stats", "/stats"),
                (4, "/id", "/id"),
                (5, "/works", "/works"),
                (6, "/random 月亮", "/random"),
                (7, "/random 不存在", "/random"),
                (8, "/random", "/random"),
                (9, "/version", "/version"),
            ]
            for uid, text, command in commands:
                await app.process_update(command_update(app, uid, text, command))
            await app.process_update(
                Update.de_json(
                    {
                        "update_id": 10,
                        "callback_query": {
                            "id": "cb1",
                            "from": {
                                "id": 7,
                                "is_bot": False,
                                "first_name": "User",
                            },
                            "message": {
                                "message_id": 5,
                                "date": 1,
                                "chat": {"id": 42, "type": "private"},
                                "text": "Works (page 1/1, 2 groups)",
                            },
                            "chat_instance": "test",
                            "data": "works:1",
                        },
                    },
                    app.bot,
                )
            )
            await app.post_shutdown(app)

    asyncio.run(scenario())
    assert len(registered_commands) == 2
    assert all("works" in str(commands) for commands in registered_commands)
    assert sum("works" in str(commands) for commands in registered_commands) == 2
    assert all("version" in str(commands) for commands in registered_commands)
    assert any(
        commands.get("language_code") == "zh" for commands in registered_commands
    )
    assert len(messages) == 9
    assert "quote bot" in messages[0]["text"]
    assert "@test_bot" in messages[0]["text"]
    assert "https://github.com/ak1ra-lab/subquote-bot" in messages[0]["text"]
    assert messages[0]["parse_mode"] == "HTML"
    assert "/stats" in messages[1]["text"]
    assert "/works [page]" in messages[1]["text"]
    assert "/random" in messages[1]["text"]
    assert "/version" in messages[1]["text"]
    assert "https://github.com/ak1ra-lab/subquote-bot" in messages[1]["text"]
    assert "https://github.com/ak1ra-lab/subquote-bot" in messages[8]["text"]
    stats_text = messages[2]["text"]
    assert "Total: 2 quotes · 0 audio" in stats_text
    assert "2 works" in stats_text
    assert "<b>Alpha</b>" in stats_text
    assert "<b>Beta</b>" in stats_text
    assert "Chat ID: <code>42</code>" in messages[3]["text"]
    assert "User ID: <code>7</code>" in messages[3]["text"]
    assert "Works (page 1/1, 2 groups)" in messages[4]["text"]
    assert "<b>Alpha</b>" in messages[4]["text"]
    assert messages[5]["text"] == "月亮 A"
    assert messages[5]["parse_mode"] == "HTML"
    assert 'No quotes matched "不存在"' in messages[6]["text"]
    assert messages[7]["text"] in {"月亮 A", "太阳 B"}
    assert "Version:" in messages[8]["text"]
    assert __version__ in messages[8]["text"]
    assert messages[8]["parse_mode"] == "HTML"
    assert len(edited_messages) == 1
    assert "Works (page 1/1, 2 groups)" in edited_messages[0]["text"]


def test_command_localization_admin_and_works_pagination(tmp_path: Path):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "quotes": [
                    {"text": f"Quote {index}", "work": f"Work {index:02d}"}
                    for index in range(30)
                ],
            }
        ),
        encoding="utf-8",
    )
    catalog = Catalog(_load_catalog(path, admin_ids=(7,)), {})

    async def invoke(
        method,
        *,
        args: tuple[str, ...] = (),
        user_id: int = 7,
        language_code: str | None = "zh-CN",
    ):
        replies: list[tuple[str, dict]] = []

        async def reply_text(text: str, **kwargs):
            replies.append((text, kwargs))

        update = SimpleNamespace(
            effective_message=SimpleNamespace(reply_text=reply_text),
            effective_chat=SimpleNamespace(id=42),
            effective_user=SimpleNamespace(id=user_id, language_code=language_code),
        )
        context = SimpleNamespace(
            args=list(args),
            bot=SimpleNamespace(username="test_bot"),
        )
        await method(update, context)
        return replies

    async def scenario():
        denied = await invoke(catalog.stats, user_id=8)
        assert len(denied) == 1
        assert "仅管理员" in denied[0][0]
        assert "语录库统计" not in denied[0][0]

        allowed = await invoke(catalog.stats, user_id=7)
        assert "语录库统计" in allowed[0][0]
        assert "<b>Work 00</b>" in allowed[0][0]

        english_start = await invoke(catalog.start, user_id=7, language_code="en-US")
        assert "quote bot" in english_start[0][0]
        assert "https://github.com/ak1ra-lab/subquote-bot" in english_start[0][0]
        english_help = await invoke(catalog.help, user_id=7, language_code="en")
        assert "<b>Help</b>" in english_help[0][0]
        assert "/works [page]" in english_help[0][0]
        assert "https://github.com/ak1ra-lab/subquote-bot" in english_help[0][0]
        english_stats = await invoke(catalog.stats, user_id=7, language_code="en-GB")
        assert "Catalog statistics" in english_stats[0][0]
        assert "<b>Work 00</b>" in english_stats[0][0]
        english_id = await invoke(catalog.chat_id, user_id=7, language_code="fr")
        assert "ID information" in english_id[0][0]
        default_id = await invoke(catalog.chat_id, user_id=7, language_code=None)
        assert "ID information" in default_id[0][0]
        chinese_id = await invoke(catalog.chat_id, user_id=7, language_code="zh-CN")
        assert "ID 信息" in chinese_id[0][0]

        english_version = await invoke(
            catalog.version, user_id=7, language_code="en-US"
        )
        assert "Version:" in english_version[0][0]
        assert __version__ in english_version[0][0]
        assert "https://github.com/ak1ra-lab/subquote-bot" in english_version[0][0]
        chinese_version = await invoke(
            catalog.version, user_id=7, language_code="zh-CN"
        )
        assert "版本" in chinese_version[0][0]
        assert __version__ in chinese_version[0][0]
        assert "https://github.com/ak1ra-lab/subquote-bot" in chinese_version[0][0]

        page1 = await invoke(catalog.works, args=("1",), language_code="zh-CN")
        page1_text = page1[0][0]
        assert "作品列表（第 1/2 页，共 30 组）" in page1_text
        assert page1_text.count("• <b>") == 25
        assert "<b>Work 00</b>" in page1_text
        assert "<b>Work 24</b>" in page1_text
        assert "<b>Work 25</b>" not in page1_text
        assert "/works 2" not in page1_text
        assert page1[0][1]["reply_markup"].to_dict() == {
            "inline_keyboard": [[{"text": "下一页 »", "callback_data": "works:2"}]]
        }

        page2 = await invoke(catalog.works, args=("2",), language_code="en-US")
        page2_text = page2[0][0]
        assert "Works (page 2/2, 30 groups)" in page2_text
        assert page2_text.count("• <b>") == 5
        assert "<b>Work 25</b>" in page2_text
        assert "<b>Work 29</b>" in page2_text
        assert "Next:" not in page2_text
        assert page2[0][1]["reply_markup"].to_dict() == {
            "inline_keyboard": [[{"text": "« Previous", "callback_data": "works:1"}]]
        }

        callback_answers: list[tuple[str | None, dict]] = []
        edited_messages: list[tuple[str, dict]] = []

        async def answer_callback(text: str | None = None, **kwargs):
            callback_answers.append((text, kwargs))

        async def edit_message_text(text: str, **kwargs):
            edited_messages.append((text, kwargs))

        callback_update = SimpleNamespace(
            callback_query=SimpleNamespace(
                data="works:2",
                answer=answer_callback,
                edit_message_text=edit_message_text,
            ),
            effective_user=SimpleNamespace(id=7, language_code="zh-CN"),
        )
        await catalog.works_callback(callback_update, SimpleNamespace())
        assert callback_answers == [(None, {})]
        assert len(edited_messages) == 1
        assert "作品列表（第 2/2 页，共 30 组）" in edited_messages[0][0]
        assert edited_messages[0][1]["reply_markup"].to_dict() == {
            "inline_keyboard": [[{"text": "« 上一页", "callback_data": "works:1"}]]
        }

        invalid_callback_answers: list[tuple[str | None, dict]] = []

        async def answer_invalid_callback(text: str | None = None, **kwargs):
            invalid_callback_answers.append((text, kwargs))

        async def unexpected_edit(*args, **kwargs):
            raise AssertionError("invalid page should not edit the message")

        invalid_callback_update = SimpleNamespace(
            callback_query=SimpleNamespace(
                data="works:3",
                answer=answer_invalid_callback,
                edit_message_text=unexpected_edit,
            ),
            effective_user=SimpleNamespace(id=7, language_code="en-US"),
        )
        await catalog.works_callback(invalid_callback_update, SimpleNamespace())
        assert invalid_callback_answers == [
            ("Page 3 does not exist (total 2 pages).", {"show_alert": True})
        ]

        invalid = await invoke(catalog.works, args=("abc",))
        assert "用法：/works" in invalid[0][0]
        out_of_range = await invoke(catalog.works, args=("3",))
        assert "第 3 页不存在（共 2 页）" in out_of_range[0][0]

    asyncio.run(scenario())


def test_random_command_audio_and_source_metadata(tmp_path: Path, monkeypatch):
    clip = tmp_path / "voice.ogg"
    clip.write_bytes(b"voice-data")
    path = tmp_path / "config.toml"
    path.write_text(
        f"""
        quotes = [
            {{text = "本地语音", audio = "{clip}", work = "Weather", timestamp = "00:00:05"}},
            {{text = "远程音乐", audio = "https://cdn.example.org/song.mp3", work = "Weather"}},
        ]
        """,
        encoding="utf-8",
    )
    config = BotConfig(
        "test",
        "123:test",
        _load_catalog(path, upload_chat_id=42, show_source_in_message=True),
    )
    uploads: list[bytes] = []
    sent_voices: list[dict] = []
    sent_audios: list[dict] = []

    async def request(self, url, request_data, **kwargs):
        method = url.split("/")[-1]
        match method:
            case "getMe":
                result = {
                    "id": 123,
                    "first_name": "Bot",
                    "username": "audio_bot",
                    "is_bot": True,
                    "supports_inline_queries": True,
                }
            case "setMyCommands":
                result = True
            case "sendVoice":
                if request_data.multipart_data:
                    uploads.append(request_data.multipart_data["voice"][1])
                    assert request_data.parameters["chat_id"] == 42
                else:
                    sent_voices.append(request_data.parameters)
                    assert request_data.parameters["chat_id"] == 12
                result = {
                    "message_id": 1,
                    "date": 1,
                    "chat": {"id": 12, "type": "private"},
                    "voice": {
                        "file_id": "voice-file-id",
                        "file_unique_id": "vid",
                        "duration": 1,
                    },
                }
            case "sendAudio":
                sent_audios.append(request_data.parameters)
                assert request_data.parameters["chat_id"] == 12
                result = {
                    "message_id": 2,
                    "date": 1,
                    "chat": {"id": 12, "type": "private"},
                    "audio": {
                        "file_id": "audio-file-id",
                        "file_unique_id": "aid",
                        "duration": 1,
                    },
                }
            case "sendMessage":
                raise AssertionError("unexpected text fallback")
            case _:
                raise AssertionError(url)
        return 200, json.dumps({"ok": True, "result": result}).encode()

    monkeypatch.setattr(HTTPXRequest, "do_request", request)

    def command_update(app, uid: int, text: str):
        return Update.de_json(
            {
                "update_id": uid,
                "message": {
                    "message_id": uid,
                    "date": 1,
                    "chat": {"id": 12, "type": "private"},
                    "from": {
                        "id": 12,
                        "is_bot": False,
                        "first_name": "User",
                    },
                    "text": text,
                    "entities": [
                        {
                            "type": "bot_command",
                            "offset": 0,
                            "length": len("/random"),
                        }
                    ],
                },
            },
            app.bot,
        )

    async def scenario():
        async with build_application(config) as app:
            assert app.post_init and app.post_shutdown
            await app.post_init(app)
            await app.process_update(command_update(app, 1, "/random 本地语音"))
            await app.process_update(command_update(app, 2, "/random 远程音乐"))
            await app.post_shutdown(app)

    asyncio.run(scenario())
    assert uploads == [b"voice-data"]
    assert len(sent_voices) == 1
    assert sent_voices[0]["voice"] == "voice-file-id"
    assert sent_voices[0]["caption"] == "本地语音\n\n<i>Weather · 00:00:05</i>"
    assert sent_voices[0]["parse_mode"] == "HTML"
    assert len(sent_audios) == 1
    assert sent_audios[0]["audio"] == "https://cdn.example.org/song.mp3"
    assert sent_audios[0]["caption"] == "远程音乐\n\n<i>Weather</i>"
    assert sent_audios[0]["parse_mode"] == "HTML"
    assert sent_audios[0]["title"] == "远程音乐"
    assert sent_audios[0]["performer"] == "Weather"


def test_telegram_voice_round_trip(tmp_path: Path, monkeypatch):
    """Exercise voice upload (sendVoice) and inline voice results."""
    path = tmp_path / "config.toml"
    clip = tmp_path / "rain.ogg"
    clip.write_bytes(b"voice-first")
    path.write_text(
        f"""
        audio_mode = "voice"
        quotes = [
            {{text = "雨声", audio = "a b.ogg"}},
            {{text = "下雨", audio = "{clip}"}},
        ]
    """,
        encoding="utf-8",
    )
    config = BotConfig(
        "test",
        "123:test",
        _load_catalog(
            path,
            upload_chat_id=42,
            url_prefix="https://example.org/clips",
        ),
    )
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
            case "setMyCommands":
                result = True
            case _:
                raise AssertionError(url)
        return 200, json.dumps({"ok": True, "result": result}).encode()

    monkeypatch.setattr(HTTPXRequest, "do_request", request)

    async def dispatch():
        async with build_application(config) as app:
            assert app.post_init and app.post_shutdown
            await app.post_init(app)
            try:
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
            finally:
                await app.post_shutdown(app)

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
            assert kwargs["allowed_updates"] == [
                Update.INLINE_QUERY,
                Update.MESSAGE,
                Update.CALLBACK_QUERY,
            ]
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


def test_lazy_upload_skips_startup_and_deduplicates_concurrent_queries(
    tmp_path: Path, monkeypatch
):
    clip_a = tmp_path / "a.ogg"
    clip_b = tmp_path / "b.ogg"
    clip_a.write_bytes(b"voice-a")
    clip_b.write_bytes(b"voice-b")
    path = tmp_path / "config.toml"
    path.write_text(
        f"""
        quotes = [
            {{text = "魔法 A", audio = "{clip_a}"}},
            {{text = "其他 B", audio = "{clip_b}"}},
        ]
        """,
        encoding="utf-8",
    )
    config = BotConfig("test", "123:test", _load_catalog(path, upload_chat_id=42))
    uploads: list[bytes] = []
    answers: list[dict] = []
    upload_started = asyncio.Event()
    release_upload = asyncio.Event()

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
                uploads.append(request_data.multipart_data["voice"][1])
                upload_started.set()
                await release_upload.wait()
                result = {
                    "message_id": 1,
                    "date": 1,
                    "chat": {"id": 42, "type": "private"},
                    "voice": {
                        "file_id": "voice-a-id",
                        "file_unique_id": "vid-a",
                        "duration": 1,
                    },
                }
            case "answerInlineQuery":
                answers.append(request_data.parameters)
                result = True
            case "setMyCommands":
                result = True
            case _:
                raise AssertionError(url)
        return 200, json.dumps({"ok": True, "result": result}).encode()

    monkeypatch.setattr(HTTPXRequest, "do_request", request)

    async def scenario():
        async with build_application(config) as app:
            assert app.post_init and app.post_shutdown
            await app.post_init(app)
            # Zero uploads happen on startup.
            assert uploads == []

            def make_update(query_id: str) -> Update:
                return Update.de_json(
                    {
                        "update_id": 1,
                        "inline_query": {
                            "id": query_id,
                            "from": {"id": 12, "first_name": "User", "is_bot": False},
                            "query": "魔法",
                            "offset": "",
                        },
                    },
                    app.bot,
                )

            task1 = asyncio.create_task(app.process_update(make_update("q1")))
            await upload_started.wait()
            task2 = asyncio.create_task(app.process_update(make_update("q2")))
            await asyncio.sleep(0.02)
            release_upload.set()
            await asyncio.gather(task1, task2)
            await app.post_shutdown(app)

    asyncio.run(scenario())
    # Single-flight uploaded clip A only once; unmatched clip B was never uploaded.
    assert uploads == [b"voice-a"]
    assert len(answers) == 2
    for answer in answers:
        assert [item["voice_file_id"] for item in answer["results"]] == ["voice-a-id"]


def test_lazy_upload_flood_wait_degradation_policy_a(tmp_path: Path, monkeypatch):
    clip_ok = tmp_path / "ok.ogg"
    clip_rl = tmp_path / "rl.ogg"
    clip_ok.write_bytes(b"ok-voice")
    clip_rl.write_bytes(b"rl-voice")
    path = tmp_path / "config.toml"
    path.write_text(
        f"""
        quotes = [
            {{text = "共同 1", audio = "{clip_ok}"}},
            {{text = "共同 2", audio = "{clip_rl}"}},
        ]
        """,
        encoding="utf-8",
    )
    config = BotConfig("test", "123:test", _load_catalog(path, upload_chat_id=42))
    answers: list[dict] = []
    short_retry_done = False
    slept: list[float] = []
    clock = [100.0]

    def fake_monotonic() -> float:
        return clock[0]

    async def fast_sleep(seconds: float) -> None:
        slept.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr("subquote_bot.audio.time.monotonic", fake_monotonic)
    monkeypatch.setattr("subquote_bot.audio.asyncio.sleep", fast_sleep)

    async def request(self, url, request_data, **kwargs):
        nonlocal short_retry_done
        match url.split("/")[-1]:
            case "getMe":
                return 200, json.dumps(
                    {
                        "ok": True,
                        "result": {
                            "id": 123,
                            "first_name": "Bot",
                            "username": "test_bot",
                            "is_bot": True,
                            "supports_inline_queries": True,
                        },
                    }
                ).encode()
            case "sendVoice":
                payload = request_data.multipart_data["voice"][1]
                if payload == b"ok-voice":
                    if not short_retry_done:
                        short_retry_done = True
                        return 429, json.dumps(
                            {
                                "ok": False,
                                "error_code": 429,
                                "description": "Too Many Requests: retry after 1",
                                "parameters": {"retry_after": 1},
                            }
                        ).encode()
                    return 200, json.dumps(
                        {
                            "ok": True,
                            "result": {
                                "message_id": 1,
                                "date": 1,
                                "chat": {"id": 42, "type": "private"},
                                "voice": {
                                    "file_id": "ok-file-id",
                                    "file_unique_id": "u1",
                                    "duration": 1,
                                },
                            },
                        }
                    ).encode()
                return 429, json.dumps(
                    {
                        "ok": False,
                        "error_code": 429,
                        "description": "Too Many Requests: retry after 30",
                        "parameters": {"retry_after": 30},
                    }
                ).encode()
            case "answerInlineQuery":
                answers.append(request_data.parameters)
                return 200, json.dumps({"ok": True, "result": True}).encode()
            case "setMyCommands":
                return 200, json.dumps({"ok": True, "result": True}).encode()
            case _:
                raise AssertionError(url)

    monkeypatch.setattr(HTTPXRequest, "do_request", request)

    async def scenario():
        async with build_application(config) as app:
            assert app.post_init and app.post_shutdown
            await app.post_init(app)

            def make_update(uid: int, qid: str, text: str) -> Update:
                return Update.de_json(
                    {
                        "update_id": uid,
                        "inline_query": {
                            "id": qid,
                            "from": {"id": 12, "first_name": "User", "is_bot": False},
                            "query": text,
                            "offset": "",
                        },
                    },
                    app.bot,
                )

            # Query 1: short RetryAfter(1) retries within budget and succeeds.
            await app.process_update(make_update(1, "q1", "共同 1"))

            # Query 2: matches both clips -> clip_ok is cached, clip_rl hits 30s
            # RetryAfter -> Policy A returns only the ready audio result.
            await app.process_update(make_update(2, "q2", "共同"))

            # Query 3: matches only clip_rl while flood wait is active -> 0 audio ready
            # -> Policy A falls back to text-only InlineQueryResultArticle.
            await app.process_update(make_update(3, "q3", "共同 2"))
            await app.post_shutdown(app)

    asyncio.run(scenario())
    assert slept == [1.0]
    assert len(answers) == 3

    assert [r["voice_file_id"] for r in answers[0]["results"]] == ["ok-file-id"]

    assert len(answers[1]["results"]) == 1
    assert answers[1]["results"][0]["type"] == "voice"
    assert answers[1]["results"][0]["voice_file_id"] == "ok-file-id"

    assert len(answers[2]["results"]) == 1
    assert answers[2]["results"][0]["type"] == "article"
    assert answers[2]["results"][0]["input_message_content"]["message_text"] == "共同 2"


def test_sqlite_catalog_lazy_upload_round_trip(tmp_path: Path, monkeypatch):
    from contextlib import closing

    from subquote_bot.config import format_quote_text, search_key
    from subquote_bot.store import (
        CATALOG_DB_FILENAME,
        QuoteInput,
        init_catalog_db,
        replace_source_quotes,
    )

    clip_rel = "clips/aa/aabbcc.ogg"
    clip_file = tmp_path / clip_rel
    clip_file.parent.mkdir(parents=True)
    clip_file.write_bytes(b"db-voice-bytes")

    db_path = tmp_path / CATALOG_DB_FILENAME
    with closing(init_catalog_db(db_path)) as conn:
        replace_source_quotes(
            conn,
            subtitle_name="frieren_ep01.ass",
            subtitle_sha256="sub",
            media_name="ep01.mkv",
            media_fingerprint="fp",
            audio_track=0,
            audio_mode="voice",
            params_hash="p",
            work="芙莉莲",
            episode="E01",
            quotes=[
                QuoteInput(
                    cue_index=1,
                    text="收集魔法很有趣",
                    work="芙莉莲",
                    episode="E01",
                    timestamp="00:01:00",
                    start_ms=60000,
                    end_ms=62000,
                    audio_path=clip_rel,
                    audio_digest="aabbcc",
                    audio_mode="voice",
                    search_text=search_key(
                        format_quote_text(
                            "收集魔法很有趣",
                            work="芙莉莲",
                            episode="E01",
                            timestamp="00:01:00",
                        )
                    ),
                )
            ],
        )

    service_path = tmp_path / "bots.toml"
    service_path.write_text(
        '[bots.anime]\ncatalog = "catalog.sqlite3"\n'
        'token = "123:test"\nupload_chat_id = 99\n',
        encoding="utf-8",
    )
    (config,) = load_bot_configs(config_path=service_path)
    uploads: list[bytes] = []
    answers: list[dict] = []

    async def request(self, url, request_data, **kwargs):
        match url.split("/")[-1]:
            case "getMe":
                result = {
                    "id": 123,
                    "first_name": "Bot",
                    "username": "anime_bot",
                    "is_bot": True,
                    "supports_inline_queries": True,
                }
            case "sendVoice":
                uploads.append(request_data.multipart_data["voice"][1])
                result = {
                    "message_id": 1,
                    "date": 1,
                    "chat": {"id": 99, "type": "private"},
                    "voice": {
                        "file_id": "db-voice-file-id",
                        "file_unique_id": "u-db",
                        "duration": 2,
                    },
                }
            case "answerInlineQuery":
                answers.append(request_data.parameters)
                result = True
            case "setMyCommands":
                result = True
            case _:
                raise AssertionError(url)
        return 200, json.dumps({"ok": True, "result": result}).encode()

    monkeypatch.setattr(HTTPXRequest, "do_request", request)

    async def scenario():
        async with build_application(config) as app:
            assert app.post_init and app.post_shutdown
            await app.post_init(app)
            assert uploads == []

            update = Update.de_json(
                {
                    "update_id": 1,
                    "inline_query": {
                        "id": "q-db-1",
                        "from": {"id": 12, "first_name": "User", "is_bot": False},
                        "query": "芙莉莲 魔法",
                        "offset": "",
                    },
                },
                app.bot,
            )
            await app.process_update(update)
            # Even if clip is removed later, cache hit by audio_digest succeeds without disk I/O!
            clip_file.unlink()
            await app.process_update(update)
            await app.post_shutdown(app)

    asyncio.run(scenario())
    assert uploads == [b"db-voice-bytes"]
    assert len(answers) == 2
    assert answers[0]["results"][0]["voice_file_id"] == "db-voice-file-id"
    assert answers[1]["results"][0]["voice_file_id"] == "db-voice-file-id"
