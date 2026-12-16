"""Lazy upload and SQLite caching for local voice/audio clips."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import sqlite3
import threading
import time
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path

from telegram import Bot, InputFile
from telegram.error import RetryAfter, TelegramError

from subquote_bot.config import AudioMode, CatalogConfig, Quote

# Opt into python-telegram-bot's timedelta retry_after API to avoid deprecation
# warnings on 429 RetryAfter responses.
os.environ.setdefault("PTB_TIMEDELTA", "1")

logger = logging.getLogger(__name__)

DEFAULT_UPLOAD_CONCURRENCY = 3
DEFAULT_QUERY_UPLOAD_BUDGET = 7.0
MAX_INLINE_RETRY_AFTER = 2.5

_FlightKey = tuple[AudioMode, str, str]


def _truncate(text: str, limit: int = 64) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _retry_after_seconds(exc: RetryAfter) -> float:
    delay = exc.retry_after
    return delay.total_seconds() if isinstance(delay, timedelta) else float(delay)


def _cache_params(
    quote: Quote, *, show_source_in_inline: bool
) -> tuple[AudioMode, str, str, str | None]:
    mode: AudioMode = quote.audio_mode or "voice"
    title = quote.text[:64]
    if mode == "voice":
        return mode, title, "", None
    source = quote.source_text if show_source_in_inline else ""
    performer = _truncate(source) if source else None
    cache_title = title if performer is None else f"{title}\x1f{performer}"
    return mode, title, cache_title, performer


async def _send_clip(
    bot: Bot,
    chat_id: int | str,
    path: Path,
    data: bytes,
    title: str,
    mode: AudioMode,
    *,
    performer: str | None = None,
) -> str:
    if mode == "voice":
        message = await bot.send_voice(
            chat_id=chat_id,
            voice=InputFile(data, filename=path.name),
            disable_notification=True,
            write_timeout=120,
        )
        if message.voice is None:
            raise TelegramError(f"Telegram did not recognize {path} as voice")
        return message.voice.file_id

    message = await bot.send_audio(
        chat_id=chat_id,
        audio=InputFile(data, filename=path.name),
        title=title,
        performer=performer,
        disable_notification=True,
        write_timeout=120,
    )
    if message.audio is None:
        raise TelegramError(f"Telegram did not recognize {path} as audio")
    return message.audio.file_id


class AudioUploader:
    """Resolve Telegram file_ids for local clips lazily with SQLite caching."""

    def __init__(
        self,
        bot: Bot,
        config: CatalogConfig,
        *,
        max_concurrency: int = DEFAULT_UPLOAD_CONCURRENCY,
        query_budget: float = DEFAULT_QUERY_UPLOAD_BUDGET,
        max_inline_retry_after: float = MAX_INLINE_RETRY_AFTER,
    ) -> None:
        self._bot = bot
        self._chat_id = config.upload_chat_id
        self._show_source_in_inline = config.show_source_in_inline
        self._query_budget = query_budget
        self._max_inline_retry_after = max_inline_retry_after
        self._semaphore = asyncio.Semaphore(max(1, max_concurrency))
        self._in_flight: dict[_FlightKey, asyncio.Future[str | None]] = {}
        self._flood_until = 0.0
        self._db_lock = threading.Lock()
        self._db = self._open_cache_db(config.cache_path)

    @staticmethod
    def _open_cache_db(cache_path: Path) -> sqlite3.Connection:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(
            cache_path, isolation_level=None, check_same_thread=False
        )
        try:
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS audio (bot INTEGER, digest TEXT, "
                "title TEXT, file_id TEXT, PRIMARY KEY (bot, digest, title))"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS voice (bot INTEGER, digest TEXT, "
                "file_id TEXT, PRIMARY KEY (bot, digest))"
            )
        except Exception:
            conn.close()
            raise
        return conn

    def close(self) -> None:
        with self._db_lock:
            self._db.close()

    def _lookup_cached(
        self, mode: AudioMode, digest: str, cache_title: str
    ) -> str | None:
        with self._db_lock:
            if mode == "voice":
                row = self._db.execute(
                    "SELECT file_id FROM voice WHERE bot=? AND digest=?",
                    (self._bot.id, digest),
                ).fetchone()
            else:
                row = self._db.execute(
                    "SELECT file_id FROM audio WHERE bot=? AND digest=? AND title=?",
                    (self._bot.id, digest, cache_title),
                ).fetchone()
        return str(row[0]) if row else None

    def _store_cached(
        self, mode: AudioMode, digest: str, cache_title: str, file_id: str
    ) -> None:
        with self._db_lock:
            if mode == "voice":
                self._db.execute(
                    "INSERT OR REPLACE INTO voice VALUES (?, ?, ?)",
                    (self._bot.id, digest, file_id),
                )
            else:
                self._db.execute(
                    "INSERT OR REPLACE INTO audio VALUES (?, ?, ?, ?)",
                    (self._bot.id, digest, cache_title, file_id),
                )

    async def _upload_with_budget(
        self,
        *,
        path: Path,
        data: bytes | None,
        mode: AudioMode,
        digest: str,
        title: str,
        cache_title: str,
        performer: str | None,
        deadline: float,
    ) -> str | None:
        chat_id = self._chat_id
        if chat_id is None:
            logger.error("Local audio requires upload_chat_id: %s", path)
            return None

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None

        try:
            await asyncio.wait_for(self._semaphore.acquire(), timeout=remaining)
        except TimeoutError:
            return None

        try:
            # Re-check cache in case a sibling upload just persisted it.
            cached = self._lookup_cached(mode, digest, cache_title)
            if cached is not None:
                return cached

            payload = data
            if payload is None:
                try:
                    payload = await asyncio.to_thread(path.read_bytes)
                except OSError as exc:
                    logger.warning("Missing or unreadable audio clip %s: %s", path, exc)
                    return None

            while True:
                now = time.monotonic()
                if now < self._flood_until:
                    wait = self._flood_until - now
                    if wait > self._max_inline_retry_after or now + wait >= deadline:
                        logger.warning(
                            "Deferring upload for %s during Telegram flood wait (%.1fs remaining)",
                            path,
                            wait,
                        )
                        return None
                    await asyncio.sleep(wait)

                if time.monotonic() >= deadline:
                    return None

                try:
                    file_id = await _send_clip(
                        self._bot,
                        chat_id,
                        path,
                        payload,
                        title,
                        mode,
                        performer=performer,
                    )
                except RetryAfter as exc:
                    delay = _retry_after_seconds(exc)
                    self._flood_until = max(self._flood_until, time.monotonic() + delay)
                    if (
                        delay <= self._max_inline_retry_after
                        and time.monotonic() + delay < deadline
                    ):
                        continue
                    logger.warning(
                        "Telegram rate limited upload for %s (retry after %.1fs); deferring",
                        path,
                        delay,
                    )
                    return None
                except TelegramError as exc:
                    logger.warning("Failed to upload %s to Telegram: %s", path, exc)
                    return None

                self._store_cached(mode, digest, cache_title, file_id)
                return file_id
        finally:
            self._semaphore.release()

    async def _resolve_single_flight(
        self,
        *,
        flight_key: _FlightKey,
        path: Path,
        data: bytes | None,
        mode: AudioMode,
        digest: str,
        title: str,
        cache_title: str,
        performer: str | None,
        deadline: float,
    ) -> str | None:
        existing = self._in_flight.get(flight_key)
        if existing is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            try:
                return await asyncio.wait_for(
                    asyncio.shield(existing), timeout=remaining
                )
            except TimeoutError:
                return None

        loop = asyncio.get_running_loop()
        future: asyncio.Future[str | None] = loop.create_future()
        self._in_flight[flight_key] = future
        try:
            result = await self._upload_with_budget(
                path=path,
                data=data,
                mode=mode,
                digest=digest,
                title=title,
                cache_title=cache_title,
                performer=performer,
                deadline=deadline,
            )
            if not future.done():
                future.set_result(result)
            return result
        except Exception as exc:
            if not future.done():
                future.set_result(None)
            logger.warning("Unexpected upload error for %s: %s", path, exc)
            return None
        finally:
            if self._in_flight.get(flight_key) is future:
                del self._in_flight[flight_key]

    async def resolve_many(
        self, quotes: Sequence[Quote], *, budget_seconds: float | None = None
    ) -> dict[Quote, str]:
        """Return cached or freshly uploaded Telegram file_ids for local clips in quotes."""
        resolved: dict[Quote, str] = {}
        pending: list[
            tuple[Quote, Path, bytes | None, AudioMode, str, str, str, str | None]
        ] = []

        for quote in quotes:
            path = quote.audio
            if not isinstance(path, Path):
                continue
            mode, title, cache_title, performer = _cache_params(
                quote, show_source_in_inline=self._show_source_in_inline
            )
            data: bytes | None = None
            digest = quote.audio_digest
            if digest is None:
                try:
                    data = await asyncio.to_thread(path.read_bytes)
                except OSError as exc:
                    logger.warning("Missing or unreadable audio clip %s: %s", path, exc)
                    continue
                digest = hashlib.sha256(data).hexdigest()

            cached = self._lookup_cached(mode, digest, cache_title)
            if cached is not None:
                resolved[quote] = cached
                continue
            pending.append(
                (quote, path, data, mode, digest, title, cache_title, performer)
            )

        if not pending:
            return resolved

        budget = self._query_budget if budget_seconds is None else budget_seconds
        deadline = time.monotonic() + budget

        # Deduplicate uploads by cache key within the same page.
        unique_tasks: dict[
            _FlightKey,
            tuple[Path, bytes | None, AudioMode, str, str, str, str | None],
        ] = {}
        quote_keys: list[tuple[Quote, _FlightKey]] = []
        for quote, path, data, mode, digest, title, cache_title, performer in pending:
            flight_key: _FlightKey = (mode, digest, cache_title)
            quote_keys.append((quote, flight_key))
            unique_tasks.setdefault(
                flight_key, (path, data, mode, digest, title, cache_title, performer)
            )

        keys = list(unique_tasks)
        results = await asyncio.gather(
            *(
                self._resolve_single_flight(
                    flight_key=key,
                    path=unique_tasks[key][0],
                    data=unique_tasks[key][1],
                    mode=unique_tasks[key][2],
                    digest=unique_tasks[key][3],
                    title=unique_tasks[key][4],
                    cache_title=unique_tasks[key][5],
                    performer=unique_tasks[key][6],
                    deadline=deadline,
                )
                for key in keys
            )
        )
        uploaded_by_key = dict(zip(keys, results, strict=True))
        for quote, key in quote_keys:
            file_id = uploaded_by_key.get(key)
            if file_id is not None:
                resolved[quote] = file_id
        return resolved
