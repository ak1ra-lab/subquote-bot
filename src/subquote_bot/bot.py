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
from telegram.constants import ParseMode
from telegram.error import BadRequest, NetworkError, TelegramError
from telegram.ext import Application, ContextTypes, InlineQueryHandler

from subquote_bot.audio import prepare_audio
from subquote_bot.config import BotConfig, CatalogConfig, Quote

logger = logging.getLogger(__name__)


def _truncate(text: str, limit: int = 64) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _inline_title(quote: Quote, source: str | None) -> str:
    if not source:
        return _truncate(quote.text)
    suffix = f" · {_truncate(source)}"
    if len(suffix) >= 64:
        return _truncate(source)
    return f"{_truncate(quote.text, 64 - len(suffix))}{suffix}"


def make_result(
    quote: Quote,
    result_id: str,
    file_ids: dict[Quote, str],
    *,
    show_source_in_message: bool = False,
    show_source_in_inline: bool = True,
) -> InlineQueryResult:
    text = quote.html_text(include_source=show_source_in_message)
    source = quote.source_text if show_source_in_inline and quote.source_text else None
    if isinstance(quote.audio, Path):
        if quote.audio_mode == "audio":
            return InlineQueryResultCachedAudio(
                id=result_id,
                audio_file_id=file_ids[quote],
                caption=text,
                parse_mode=ParseMode.HTML,
            )
        return InlineQueryResultCachedVoice(
            id=result_id,
            voice_file_id=file_ids[quote],
            title=_inline_title(quote, source),
            caption=text,
            parse_mode=ParseMode.HTML,
        )
    if quote.audio:
        if quote.audio_mode == "audio":
            return InlineQueryResultAudio(
                id=result_id,
                audio_url=quote.audio,
                title=_truncate(quote.text),
                performer=_truncate(source) if source else None,
                caption=text,
                parse_mode=ParseMode.HTML,
            )
        return InlineQueryResultVoice(
            id=result_id,
            voice_url=quote.audio,
            title=_inline_title(quote, source),
            caption=text,
            parse_mode=ParseMode.HTML,
        )
    return InlineQueryResultArticle(
        id=result_id,
        title=_truncate(quote.text),
        description=_truncate(source) if source else None,
        input_message_content=InputTextMessageContent(text, parse_mode=ParseMode.HTML),
    )


def search_key(text: str) -> str:
    return normalize("NFC", text.casefold())


class Catalog:
    def __init__(self, config: CatalogConfig, file_ids: dict[Quote, str]) -> None:
        self.page_size = config.page_size
        self.entries = [
            (
                search_key(quote.display_text),
                make_result(
                    quote,
                    str(index),
                    file_ids,
                    show_source_in_message=config.show_source_in_message,
                    show_source_in_inline=config.show_source_in_inline,
                ),
            )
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
    from contextlib import closing

    from subquote_bot.store import open_quote_store

    with closing(open_quote_store(catalog_config)) as store:
        has_local_audio = store.has_local_audio()
    if not catalog_config.upload_chat_id and has_local_audio:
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
