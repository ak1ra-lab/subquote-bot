"""Telegram inline query handling."""

import asyncio
import logging
import random
import signal
from collections.abc import Sequence
from itertools import islice
from pathlib import Path
from unicodedata import normalize

from telegram import (
    InlineQueryResult,
    InlineQueryResultArticle,
    InlineQueryResultAudio,
    InlineQueryResultCachedAudio,
    InlineQueryResultCachedVoice,
    InlineQueryResultVoice,
    InputTextMessageContent,
    Update,
)
from telegram.error import BadRequest, NetworkError, TelegramError
from telegram.ext import Application, ContextTypes, InlineQueryHandler

from subquote_bot.audio import prepare_audio
from subquote_bot.config import BotConfig, CatalogConfig, Quote

logger = logging.getLogger(__name__)


def make_result(
    quote: Quote, result_id: str, file_ids: dict[Quote, str]
) -> InlineQueryResult:
    if isinstance(quote.audio, Path):
        if quote.audio_mode == "audio":
            return InlineQueryResultCachedAudio(
                id=result_id, audio_file_id=file_ids[quote], caption=quote.text
            )
        return InlineQueryResultCachedVoice(
            id=result_id,
            voice_file_id=file_ids[quote],
            title=quote.text[:64],
            caption=quote.text,
        )
    if quote.audio:
        if quote.audio_mode == "audio":
            return InlineQueryResultAudio(
                id=result_id,
                audio_url=quote.audio,
                title=quote.text[:64],
                caption=quote.text,
            )
        return InlineQueryResultVoice(
            id=result_id,
            voice_url=quote.audio,
            title=quote.text[:64],
            caption=quote.text,
        )
    return InlineQueryResultArticle(
        id=result_id,
        title=quote.text if len(quote.text) <= 64 else quote.text[:63] + "…",
        input_message_content=InputTextMessageContent(quote.text),
    )


def search_key(text: str) -> str:
    return normalize("NFC", text.casefold())


class Catalog:
    def __init__(self, config: CatalogConfig, file_ids: dict[Quote, str]) -> None:
        self.page_size = config.page_size
        self.entries = [
            (search_key(quote.text), make_result(quote, str(index), file_ids))
            for index, quote in enumerate(config.quotes)
        ]

    def search(
        self, query: str, offset: str = ""
    ) -> tuple[list[InlineQueryResult], str]:
        """Random results fit on one page. Search results keep their original order."""
        terms = search_key(query).split()
        if not terms:
            sample = random.sample(self.entries, min(self.page_size, len(self.entries)))
            return [result for _, result in sample], ""

        start = int(offset) if offset.isdecimal() and len(offset) <= 16 else 0
        stop = start + self.page_size
        matches = (
            result
            for text, result in self.entries
            if all(term in text for term in terms)
        )
        page = list(islice(matches, start, stop + 1))
        return page[: self.page_size], str(stop) if len(page) > self.page_size else ""

    async def answer(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.inline_query
        if query is None:
            return
        results, next_offset = self.search(query.query, query.offset)
        try:
            await query.answer(
                results, next_offset=next_offset, cache_time=0, is_personal=True
            )
        except BadRequest as exc:
            if "query is too old" in exc.message.lower():
                logger.debug("Ignored expired inline query: %s", exc.message)
                return
            raise


async def handle_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    err = context.error
    if isinstance(err, NetworkError):
        logger.warning("Transient Telegram network error: %s", err)
        return
    logger.error("Unhandled Telegram error: %s", err, exc_info=err)


def build_application(config: BotConfig) -> Application:
    if not config.token:
        raise ValueError(
            "Provide a bot token via --token, BOT_TOKEN or the bot configuration"
        )
    catalog_config = config.catalog
    if not catalog_config.upload_chat_id and any(
        isinstance(q.audio, Path) for q in catalog_config.quotes
    ):
        raise ValueError(
            "Local audio requires --upload-chat-id, UPLOAD_CHAT_ID or the upload_chat_id setting"
        )

    async def initialize(app: Application) -> None:
        if not app.bot.supports_inline_queries:
            raise ValueError("Enable inline mode with /setinline in @BotFather first")
        catalog = Catalog(catalog_config, await prepare_audio(app.bot, catalog_config))
        app.add_handler(InlineQueryHandler(catalog.answer))
        print(
            f"@{app.bot.username} ready with {len(catalog_config.quotes)} quotes",
            flush=True,
        )

    app = Application.builder().token(config.token).post_init(initialize).build()
    app.add_error_handler(handle_error)
    return app


async def _shutdown_applications(apps: Sequence[Application]) -> None:
    for app in reversed(apps):
        try:
            if app.updater is not None and app.updater.running:
                await app.updater.stop()
            if app.running:
                await app.stop()
                if app.post_stop:
                    await app.post_stop(app)
            await app.shutdown()
            if app.post_shutdown:
                await app.post_shutdown(app)
        except Exception:
            logger.exception("Failed to stop bot application")


async def run_bots(configs: Sequence[BotConfig]) -> None:
    apps = [build_application(config) for config in configs]
    loop = asyncio.get_running_loop()
    stop = asyncio.Event()
    signals: list[signal.Signals] = []
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGABRT):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):
            continue
        signals.append(sig)

    try:
        for app in apps:
            await app.initialize()
            if app.post_init:
                await app.post_init(app)
        for app in apps:
            updater = app.updater
            if updater is None:
                raise RuntimeError("Application has no updater")

            def error_callback(exc: TelegramError, app: Application = app) -> None:
                app.create_task(app.process_error(error=exc, update=None))

            await updater.start_polling(
                allowed_updates=[Update.INLINE_QUERY],
                drop_pending_updates=True,
                error_callback=error_callback,
            )
            await app.start()
        await stop.wait()
    finally:
        for sig in signals:
            loop.remove_signal_handler(sig)
        await _shutdown_applications(apps)
