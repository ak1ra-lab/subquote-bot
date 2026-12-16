"""Upload local MP3s once, before accepting inline queries."""

import asyncio
import hashlib
import sqlite3
from contextlib import closing
from datetime import timedelta
from pathlib import Path

from telegram import Bot, InputFile
from telegram.error import RetryAfter, TelegramError

from subquote_bot.config import Config, Quote


async def upload(
    bot: Bot, chat_id: int | str, path: Path, data: bytes, title: str
) -> str:
    while True:
        try:
            message = await bot.send_audio(
                chat_id=chat_id,
                audio=InputFile(data, filename=path.name),
                title=title,
                disable_notification=True,
                write_timeout=120,
            )
        except RetryAfter as exc:
            delay = exc.retry_after
            await asyncio.sleep(
                delay.total_seconds() if isinstance(delay, timedelta) else delay
            )
        else:
            if message.audio is None:
                raise TelegramError(f"Telegram did not recognize {path} as audio")
            return message.audio.file_id


async def prepare_audio(bot: Bot, config: Config) -> dict[Quote, str]:
    """Cache by bot, file content and title, committing each upload independently."""
    local = [q for q in config.quotes if isinstance(q.audio, Path)]
    if not local:
        return {}
    assert config.upload_chat_id is not None
    file_ids = {}
    with closing(sqlite3.connect(config.cache_path, isolation_level=None)) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS audio (bot INTEGER, digest TEXT, title TEXT, "
            "file_id TEXT, PRIMARY KEY (bot, digest, title))"
        )
        for quote in local:
            path = quote.audio
            assert isinstance(path, Path)
            data = path.read_bytes()
            title = quote.text[:64]
            key = (bot.id, hashlib.sha256(data).hexdigest(), title)
            row = db.execute(
                "SELECT file_id FROM audio WHERE bot=? AND digest=? AND title=?", key
            ).fetchone()
            if row:
                file_ids[quote] = row[0]
                continue
            file_id = await upload(bot, config.upload_chat_id, path, data, title)
            db.execute("INSERT INTO audio VALUES (?, ?, ?, ?)", (*key, file_id))
            file_ids[quote] = file_id
    return file_ids
