"""Upload local voice/audio clips once, before accepting inline queries."""

import asyncio
import hashlib
import sqlite3
from contextlib import closing
from datetime import timedelta
from pathlib import Path

from telegram import Bot, InputFile
from telegram.error import RetryAfter, TelegramError

from subquote_bot.config import AudioMode, CatalogConfig, Quote


def _truncate(text: str, limit: int = 64) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


async def upload(
    bot: Bot,
    chat_id: int | str,
    path: Path,
    data: bytes,
    title: str,
    mode: AudioMode,
    *,
    performer: str | None = None,
) -> str:
    while True:
        try:
            if mode == "voice":
                message = await bot.send_voice(
                    chat_id=chat_id,
                    voice=InputFile(data, filename=path.name),
                    disable_notification=True,
                    write_timeout=120,
                )
            else:
                message = await bot.send_audio(
                    chat_id=chat_id,
                    audio=InputFile(data, filename=path.name),
                    title=title,
                    performer=performer,
                    disable_notification=True,
                    write_timeout=120,
                )
        except RetryAfter as exc:
            delay = exc.retry_after
            await asyncio.sleep(
                delay.total_seconds() if isinstance(delay, timedelta) else delay
            )
        else:
            if mode == "voice":
                if message.voice is None:
                    raise TelegramError(f"Telegram did not recognize {path} as voice")
                return message.voice.file_id
            if message.audio is None:
                raise TelegramError(f"Telegram did not recognize {path} as audio")
            return message.audio.file_id


async def prepare_audio(bot: Bot, config: CatalogConfig) -> dict[Quote, str]:
    """Cache by bot and file content (plus title/source for audio), committing each upload."""
    local: list[tuple[Quote, Path]] = []
    for quote in config.quotes:
        path = quote.audio
        if isinstance(path, Path):
            local.append((quote, path))
    if not local:
        return {}
    chat_id = config.upload_chat_id
    if chat_id is None:
        raise ValueError("Local audio requires an upload chat ID")
    file_ids = {}
    with closing(sqlite3.connect(config.cache_path, isolation_level=None)) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS audio (bot INTEGER, digest TEXT, title TEXT, "
            "file_id TEXT, PRIMARY KEY (bot, digest, title))"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS voice (bot INTEGER, digest TEXT, "
            "file_id TEXT, PRIMARY KEY (bot, digest))"
        )
        for quote, path in local:
            mode: AudioMode = quote.audio_mode or "voice"
            data = path.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            title = quote.text[:64]
            if mode == "voice":
                voice_key = (bot.id, digest)
                row = db.execute(
                    "SELECT file_id FROM voice WHERE bot=? AND digest=?", voice_key
                ).fetchone()
                if row:
                    file_ids[quote] = row[0]
                    continue
                file_id = await upload(bot, chat_id, path, data, title, mode)
                db.execute("INSERT INTO voice VALUES (?, ?, ?)", (*voice_key, file_id))
            else:
                source = quote.source_text if config.show_source_in_inline else ""
                performer = _truncate(source) if source else None
                cache_key = title if performer is None else f"{title}\x1f{performer}"
                audio_key = (bot.id, digest, cache_key)
                row = db.execute(
                    "SELECT file_id FROM audio WHERE bot=? AND digest=? AND title=?",
                    audio_key,
                ).fetchone()
                if row:
                    file_ids[quote] = row[0]
                    continue
                file_id = await upload(
                    bot, chat_id, path, data, title, mode, performer=performer
                )
                db.execute(
                    "INSERT INTO audio VALUES (?, ?, ?, ?)", (*audio_key, file_id)
                )
            file_ids[quote] = file_id
    return file_ids
