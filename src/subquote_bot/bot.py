"""Telegram inline query handling."""

from __future__ import annotations

import asyncio
import logging
import signal
from collections.abc import Mapping, Sequence
from contextlib import closing
from pathlib import Path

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

from subquote_bot.audio import AudioUploader
from subquote_bot.config import BotConfig, CatalogConfig, Quote, search_key
from subquote_bot.store import IndexedQuote, QuoteStore, open_quote_store

logger = logging.getLogger(__name__)

__all__ = [
    "Catalog",
    "build_application",
    "handle_error",
    "make_result",
    "run_bots",
    "search_key",
]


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
    file_ids: Mapping[Quote, str],
    *,
    show_source_in_message: bool = False,
    show_source_in_inline: bool = True,
    force_text: bool = False,
) -> InlineQueryResult:
    text = quote.html_text(include_source=show_source_in_message)
    source = quote.source_text if show_source_in_inline and quote.source_text else None
    if not force_text and isinstance(quote.audio, Path):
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
    if not force_text and isinstance(quote.audio, str) and quote.audio:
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


class Catalog:
    def __init__(
        self,
        config: CatalogConfig,
        file_ids: Mapping[Quote, str] | None = None,
        *,
        store: QuoteStore | None = None,
        uploader: AudioUploader | None = None,
    ) -> None:
        self.page_size = config.page_size
        self._show_source_in_message = config.show_source_in_message
        self._show_source_in_inline = config.show_source_in_inline
        self._static_file_ids = dict(file_ids or {})
        self._owns_store = store is None
        self.store = store if store is not None else open_quote_store(config)
        self._uploader = uploader

    def close(self) -> None:
        if self._owns_store:
            self.store.close()

    def _build_page_results(
        self, items: Sequence[IndexedQuote], file_ids: Mapping[Quote, str]
    ) -> list[InlineQueryResult]:
        results: list[InlineQueryResult] = []
        for item in items:
            if isinstance(item.quote.audio, Path) and item.quote not in file_ids:
                continue
            results.append(
                make_result(
                    item.quote,
                    item.id,
                    file_ids,
                    show_source_in_message=self._show_source_in_message,
                    show_source_in_inline=self._show_source_in_inline,
                )
            )
        # Policy A fallback: if every item on this page was an uncached local clip
        # that could not be uploaded in time, fall back to text articles instead of
        # returning an empty inline result set.
        if not results and items:
            results = [
                make_result(
                    item.quote,
                    item.id,
                    file_ids,
                    show_source_in_message=self._show_source_in_message,
                    show_source_in_inline=self._show_source_in_inline,
                    force_text=True,
                )
                for item in items
            ]
        return results

    def search(
        self, query: str, offset: str = ""
    ) -> tuple[list[InlineQueryResult], str]:
        """Random results fit on one page. Search results keep their original order."""
        items, next_offset = self.store.search(query, offset, self.page_size)
        return self._build_page_results(items, self._static_file_ids), next_offset

    async def answer(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.inline_query
        if query is None:
            return
        items, next_offset = await asyncio.to_thread(
            self.store.search, query.query, query.offset, self.page_size
        )
        file_ids: Mapping[Quote, str] = self._static_file_ids
        if self._uploader is not None and any(
            isinstance(item.quote.audio, Path)
            and item.quote not in self._static_file_ids
            for item in items
        ):
            uploaded = await self._uploader.resolve_many([item.quote for item in items])
            if self._static_file_ids:
                file_ids = {**self._static_file_ids, **uploaded}
            else:
                file_ids = uploaded
        results = self._build_page_results(items, file_ids)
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
    with closing(open_quote_store(catalog_config)) as store:
        has_local_audio = store.has_local_audio()
    if not catalog_config.upload_chat_id and has_local_audio:
        raise ValueError(
            "Local audio requires --upload-chat-id, UPLOAD_CHAT_ID or the upload_chat_id setting"
        )

    active_store: QuoteStore | None = None
    active_uploader: AudioUploader | None = None

    async def initialize(app: Application) -> None:
        nonlocal active_store, active_uploader
        if not app.bot.supports_inline_queries:
            raise ValueError("Enable inline mode with /setinline in @BotFather first")
        active_store = open_quote_store(catalog_config)
        active_uploader = AudioUploader(app.bot, catalog_config)
        catalog = Catalog(
            catalog_config,
            store=active_store,
            uploader=active_uploader,
        )
        app.add_handler(InlineQueryHandler(catalog.answer))
        print(
            f"@{app.bot.username} ready with {active_store.count()} quotes",
            flush=True,
        )

    async def shutdown(app: Application) -> None:
        nonlocal active_store, active_uploader
        if active_uploader is not None:
            active_uploader.close()
            active_uploader = None
        if active_store is not None:
            active_store.close()
            active_store = None

    app = (
        Application.builder()
        .token(config.token)
        .post_init(initialize)
        .post_shutdown(shutdown)
        .build()
    )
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
