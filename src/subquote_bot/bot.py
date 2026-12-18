"""Telegram inline query handling."""

from __future__ import annotations

import asyncio
import logging
import signal
from collections.abc import Mapping, Sequence
from contextlib import closing
from html import escape
from pathlib import Path

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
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
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    InlineQueryHandler,
)

from subquote_bot import __version__
from subquote_bot.audio import AudioUploader
from subquote_bot.config import BotConfig, CatalogConfig, Quote
from subquote_bot.store import (
    IndexedQuote,
    QuoteStore,
    WorkStats,
    open_quote_store,
)

logger = logging.getLogger(__name__)

_WORKS_PAGE_SIZE = 25
PROJECT_URL = "https://github.com/ak1ra-lab/subquote-bot"

_BOT_COMMANDS_ZH: tuple[tuple[str, str], ...] = (
    ("start", "开始使用与帮助"),
    ("help", "查看命令说明"),
    ("stats", "查看语录库统计"),
    ("works", "分页浏览作品列表"),
    ("random", "随机发送一条语录（可加关键词）"),
    ("id", "查看当前 chat ID 与用户 ID"),
    ("version", "查看机器人版本"),
)

_BOT_COMMANDS_EN: tuple[tuple[str, str], ...] = (
    ("start", "Get started and see usage"),
    ("help", "Show command reference"),
    ("stats", "Show catalog statistics"),
    ("works", "Browse works by page"),
    ("random", "Send a random quote (optional keywords)"),
    ("id", "Show current chat ID and your user ID"),
    ("version", "Show bot version"),
)

__all__ = [
    "Catalog",
    "build_application",
    "handle_error",
    "make_result",
    "run_bots",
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


def _repo_link(lang: str) -> str:
    label = "源码：" if lang == "zh" else "Source: "
    return f'{label}<a href="{PROJECT_URL}">{PROJECT_URL}</a>'


def _bot_mention(context: ContextTypes.DEFAULT_TYPE, lang: str = "en") -> str:
    username = context.bot.username
    if username:
        return f"@{escape(username)}"
    return "机器人" if lang == "zh" else "the bot"


def _reply_language(update: Update) -> str:
    user = update.effective_user
    code = (user.language_code if user is not None else None) or ""
    if code.lower().startswith("zh"):
        return "zh"
    return "en"


async def _reply_html(
    update: Update,
    text: str,
    *,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    message = update.effective_message
    if message is None:
        return
    await message.reply_text(
        text,
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
        reply_markup=reply_markup,
    )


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
        self._admin_ids = frozenset(config.admin_ids)

    def close(self) -> None:
        if self._owns_store:
            self.store.close()

    def _make_result(
        self,
        item: IndexedQuote,
        file_ids: Mapping[Quote, str],
        *,
        force_text: bool = False,
    ) -> InlineQueryResult:
        return make_result(
            item.quote,
            item.id,
            file_ids,
            show_source_in_message=self._show_source_in_message,
            show_source_in_inline=self._show_source_in_inline,
            force_text=force_text,
        )

    def _build_page_results(
        self, items: Sequence[IndexedQuote], file_ids: Mapping[Quote, str]
    ) -> list[InlineQueryResult]:
        results = [
            self._make_result(item, file_ids)
            for item in items
            if not (isinstance(item.quote.audio, Path) and item.quote not in file_ids)
        ]
        # Policy A fallback: if every item on this page was an uncached local clip
        # that could not be uploaded in time, fall back to text articles instead of
        # returning an empty inline result set.
        if not results and items:
            results = [
                self._make_result(item, file_ids, force_text=True) for item in items
            ]
        return results

    def search(
        self, query: str, offset: str = ""
    ) -> tuple[list[InlineQueryResult], str]:
        """Random results fit on one page. Search results keep their original order."""
        items, next_offset = self.store.search(query, offset, self.page_size)
        return self._build_page_results(items, self._static_file_ids), next_offset

    def _is_admin(self, update: Update) -> bool:
        if not self._admin_ids:
            return True
        user = update.effective_user
        return user is not None and user.id in self._admin_ids

    async def start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        lang = _reply_language(update)
        mention = _bot_mention(context, lang)
        if lang == "zh":
            text = (
                "👋 <b>你好！我是语录机器人。</b>\n\n"
                f"在任意聊天中输入 <code>{mention}</code> 后加一个空格：\n"
                "• 直接发送：随机抽取一组语录\n"
                "• 继续输入关键词：搜索并筛选语录\n\n"
                f"例如：<code>{mention} 雨 出发</code>\n\n"
                "发送 /help 查看全部命令。\n\n"
                f"{_repo_link('zh')}"
            )
        else:
            text = (
                "👋 <b>Hi! I'm a quote bot.</b>\n\n"
                f"Type <code>{mention}</code> followed by a space in any chat:\n"
                "• Send it directly to draw a random set of quotes\n"
                "• Add keywords to search and filter quotes\n\n"
                f"Example: <code>{mention} rain sea</code>\n\n"
                "Send /help to see all commands.\n\n"
                f"{_repo_link('en')}"
            )
        await _reply_html(update, text)

    async def help(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        lang = _reply_language(update)
        mention = _bot_mention(context, lang)
        if lang == "zh":
            text = (
                "<b>使用帮助</b>\n\n"
                "<b>内联模式</b>\n"
                f"在任意聊天中输入 <code>{mention}</code> 后加空格，"
                "可直接随机抽取或输入关键词筛选；"
                "多个关键词用空格分隔且须全部匹配。\n\n"
                "<b>命令</b>\n"
                "/start — 开始使用\n"
                "/help — 显示此帮助\n"
                "/stats — 查看语录库统计\n"
                "/works [页码] — 分页浏览作品列表\n"
                "/random [关键词] — 随机发送一条语录（可筛选）\n"
                "/id — 查看当前 chat ID 与你的 user ID\n"
                "/version — 查看机器人版本\n\n"
                f"{_repo_link('zh')}"
            )
        else:
            text = (
                "<b>Help</b>\n\n"
                "<b>Inline mode</b>\n"
                f"Type <code>{mention}</code> followed by a space in any chat to "
                "draw random quotes or filter by keywords; separate multiple "
                "keywords with spaces and all of them must match.\n\n"
                "<b>Commands</b>\n"
                "/start — Get started\n"
                "/help — Show this help\n"
                "/stats — Show catalog statistics\n"
                "/works [page] — Browse works by page\n"
                "/random [keywords] — Send a random quote (optional filters)\n"
                "/id — Show the current chat ID and your user ID\n"
                "/version — Show the bot version\n\n"
                f"{_repo_link('en')}"
            )
        await _reply_html(update, text)

    async def stats(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        lang = _reply_language(update)
        if not self._is_admin(update):
            await _reply_html(
                update,
                "⛔ 此命令仅管理员可用。"
                if lang == "zh"
                else "⛔ This command is restricted to administrators.",
            )
            return
        stats = await asyncio.to_thread(self.store.work_stats)
        total_sources = sum(item.source_count for item in stats)
        total_quotes = sum(item.quote_count for item in stats)
        total_audio = sum(item.audio_count for item in stats)
        named_works = sum(1 for item in stats if item.work is not None)
        has_untitled = any(item.work is None for item in stats)
        shown = stats[:20]
        if lang == "zh":
            lines = ["📊 <b>语录库统计</b>", ""]
            if not stats:
                lines.append("当前没有语录。")
            else:
                summary = f"总计：{total_quotes} 条语录 · {total_audio} 条音频"
                if total_sources:
                    summary += f" · {total_sources} 个来源"
                lines.append(summary)
                group_parts: list[str] = []
                if named_works:
                    group_parts.append(f"{named_works} 部作品")
                if has_untitled:
                    group_parts.append("1 组未署名")
                if group_parts:
                    lines.append("分组：" + " · ".join(group_parts))
                lines.append("")
                for item in shown:
                    raw_label = item.work if item.work is not None else "（未署名）"
                    label = escape(_truncate(raw_label, 48))
                    parts = [
                        f"{item.quote_count} 条语录",
                        f"{item.audio_count} 条音频",
                    ]
                    if item.source_count:
                        parts.append(f"{item.source_count} 个来源")
                    lines.append(f"• <b>{label}</b>：{'，'.join(parts)}")
                if len(stats) > 20:
                    lines.extend(["", f"…另有 {len(stats) - 20} 个分组未显示。"])
        else:
            lines = ["📊 <b>Catalog statistics</b>", ""]
            if not stats:
                lines.append("No quotes in the catalog yet.")
            else:
                summary = f"Total: {total_quotes} quotes · {total_audio} audio"
                if total_sources:
                    summary += f" · {total_sources} sources"
                lines.append(summary)
                group_parts = []
                if named_works:
                    group_parts.append(f"{named_works} works")
                if has_untitled:
                    group_parts.append("1 untitled group")
                if group_parts:
                    lines.append("Groups: " + " · ".join(group_parts))
                lines.append("")
                for item in shown:
                    raw_label = item.work if item.work is not None else "(untitled)"
                    label = escape(_truncate(raw_label, 48))
                    parts = [
                        f"{item.quote_count} quotes",
                        f"{item.audio_count} audio",
                    ]
                    if item.source_count:
                        parts.append(f"{item.source_count} sources")
                    lines.append(f"• <b>{label}</b>: {', '.join(parts)}")
                if len(stats) > 20:
                    lines.extend(["", f"…and {len(stats) - 20} more groups not shown."])
        await _reply_html(update, "\n".join(lines))

    @staticmethod
    def _works_text(
        stats: Sequence[WorkStats], page: int, total_pages: int, lang: str
    ) -> str:
        start = (page - 1) * _WORKS_PAGE_SIZE
        page_items = stats[start : start + _WORKS_PAGE_SIZE]
        if lang == "zh":
            lines = [
                f"📚 <b>作品列表（第 {page}/{total_pages} 页，共 {len(stats)} 组）</b>",
                "",
            ]
            for item in page_items:
                raw_label = item.work if item.work is not None else "（未署名）"
                label = escape(_truncate(raw_label, 48))
                lines.append(
                    f"• <b>{label}</b>：{item.quote_count} 条语录，"
                    f"{item.audio_count} 条音频"
                )
        else:
            lines = [
                f"📚 <b>Works (page {page}/{total_pages}, {len(stats)} groups)</b>",
                "",
            ]
            for item in page_items:
                raw_label = item.work if item.work is not None else "(untitled)"
                label = escape(_truncate(raw_label, 48))
                lines.append(
                    f"• <b>{label}</b>: {item.quote_count} quotes, "
                    f"{item.audio_count} audio"
                )
        return "\n".join(lines)

    @staticmethod
    def _works_keyboard(
        page: int, total_pages: int, lang: str
    ) -> InlineKeyboardMarkup | None:
        if lang == "zh":
            prev_label, next_label = "« 上一页", "下一页 »"
        else:
            prev_label, next_label = "« Previous", "Next »"
        buttons: list[InlineKeyboardButton] = []
        if page > 1:
            buttons.append(
                InlineKeyboardButton(prev_label, callback_data=f"works:{page - 1}")
            )
        if page < total_pages:
            buttons.append(
                InlineKeyboardButton(next_label, callback_data=f"works:{page + 1}")
            )
        if not buttons:
            return None
        return InlineKeyboardMarkup([buttons])

    async def works(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        lang = _reply_language(update)
        args = list(context.args or [])
        if args and (len(args) > 1 or not args[0].isdigit()):
            await _reply_html(
                update,
                "用法：/works [页码]，例如 /works 2。"
                if lang == "zh"
                else "Usage: /works [page], e.g. /works 2.",
            )
            return
        page = int(args[0]) if args else 1
        if page < 1:
            await _reply_html(
                update,
                "页码必须大于 0。"
                if lang == "zh"
                else "Page number must be greater than 0.",
            )
            return
        stats = await asyncio.to_thread(self.store.work_stats)
        if not stats:
            await _reply_html(
                update,
                "语录库中还没有作品。"
                if lang == "zh"
                else "No works in the catalog yet.",
            )
            return
        total_pages = max(1, (len(stats) + _WORKS_PAGE_SIZE - 1) // _WORKS_PAGE_SIZE)
        if page > total_pages:
            await _reply_html(
                update,
                f"第 {page} 页不存在（共 {total_pages} 页）。"
                if lang == "zh"
                else f"Page {page} does not exist (total {total_pages} pages).",
            )
            return
        text = self._works_text(stats, page, total_pages, lang)
        keyboard = self._works_keyboard(page, total_pages, lang)
        await _reply_html(update, text, reply_markup=keyboard)

    async def works_callback(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        query = update.callback_query
        if query is None:
            return
        lang = _reply_language(update)
        _, separator, raw_page = (query.data or "").partition(":")
        if not separator or not raw_page.isdigit():
            await query.answer()
            return
        page = int(raw_page)
        if page < 1:
            await query.answer(
                "页码必须大于 0。"
                if lang == "zh"
                else "Page number must be greater than 0.",
                show_alert=True,
            )
            return
        stats = await asyncio.to_thread(self.store.work_stats)
        if not stats:
            await query.answer(
                "语录库中还没有作品。"
                if lang == "zh"
                else "No works in the catalog yet.",
                show_alert=True,
            )
            return
        total_pages = max(1, (len(stats) + _WORKS_PAGE_SIZE - 1) // _WORKS_PAGE_SIZE)
        if page > total_pages:
            await query.answer(
                f"第 {page} 页不存在（共 {total_pages} 页）。"
                if lang == "zh"
                else f"Page {page} does not exist (total {total_pages} pages).",
                show_alert=True,
            )
            return
        text = self._works_text(stats, page, total_pages, lang)
        keyboard = self._works_keyboard(page, total_pages, lang)
        await query.answer()
        try:
            await query.edit_message_text(
                text,
                parse_mode=ParseMode.HTML,
                disable_web_page_preview=True,
                reply_markup=keyboard
                if keyboard is not None
                else InlineKeyboardMarkup([]),
            )
        except BadRequest as exc:
            if "message is not modified" in exc.message.lower():
                return
            raise

    async def chat_id(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        chat = update.effective_chat
        if chat is None:
            return
        user = update.effective_user
        if _reply_language(update) == "zh":
            lines = ["<b>ID 信息</b>", f"Chat ID: <code>{chat.id}</code>"]
            if user is not None:
                lines.append(f"User ID: <code>{user.id}</code>")
            lines.extend(
                ["", "本地切片上传可在配置中使用该 Chat ID 作为 upload_chat_id。"]
            )
        else:
            lines = ["<b>ID information</b>", f"Chat ID: <code>{chat.id}</code>"]
            if user is not None:
                lines.append(f"User ID: <code>{user.id}</code>")
            lines.extend(
                [
                    "",
                    "Use this Chat ID as upload_chat_id for local clip uploads.",
                ]
            )
        await _reply_html(update, "\n".join(lines))

    async def version(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        version = escape(__version__)
        if _reply_language(update) == "zh":
            text = (
                f"🤖 <b>subquote-bot</b>\n版本：<code>{version}</code>\n"
                f"{_repo_link('zh')}"
            )
        else:
            text = (
                f"🤖 <b>subquote-bot</b>\nVersion: <code>{version}</code>\n"
                f"{_repo_link('en')}"
            )
        await _reply_html(update, text)

    @staticmethod
    async def _send_quote_audio(
        context: ContextTypes.DEFAULT_TYPE,
        chat_id: int,
        quote: Quote,
        audio: str,
        caption: str,
    ) -> bool:
        try:
            if quote.audio_mode == "audio":
                await context.bot.send_audio(
                    chat_id=chat_id,
                    audio=audio,
                    caption=caption,
                    parse_mode=ParseMode.HTML,
                    title=_truncate(quote.text),
                    performer=(
                        _truncate(quote.source_text) if quote.source_text else None
                    ),
                )
            else:
                await context.bot.send_voice(
                    chat_id=chat_id,
                    voice=audio,
                    caption=caption,
                    parse_mode=ParseMode.HTML,
                )
        except TelegramError as exc:
            logger.warning("Failed to send quote audio: %s", exc)
            return False
        return True

    async def random_quote(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        chat = update.effective_chat
        if chat is None:
            return
        query = " ".join(context.args or []).strip()
        item = await asyncio.to_thread(self.store.random_match, query)
        if item is None:
            lang = _reply_language(update)
            if query:
                notice = (
                    f"没有找到匹配“{escape(query)}”的语录。"
                    if lang == "zh"
                    else f'No quotes matched "{escape(query)}".'
                )
            else:
                notice = (
                    "没有找到可发送的语录。"
                    if lang == "zh"
                    else "No quotes available to send."
                )
            await _reply_html(update, notice)
            return
        quote = item.quote
        text = quote.html_text(include_source=self._show_source_in_message)
        chat_id = chat.id
        if isinstance(quote.audio, Path):
            file_ids: Mapping[Quote, str] = {}
            if self._uploader is not None:
                file_ids = await self._uploader.resolve_many(
                    [quote], budget_seconds=30.0
                )
            file_id = file_ids.get(quote)
            if file_id is not None and await self._send_quote_audio(
                context, chat_id, quote, file_id, text
            ):
                return
            await context.bot.send_message(
                chat_id=chat_id, text=text, parse_mode=ParseMode.HTML
            )
            return
        if isinstance(quote.audio, str) and quote.audio:
            if await self._send_quote_audio(context, chat_id, quote, quote.audio, text):
                return
        await context.bot.send_message(
            chat_id=chat_id, text=text, parse_mode=ParseMode.HTML
        )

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
        app.add_handler(CommandHandler(("start",), catalog.start))
        app.add_handler(CommandHandler(("help",), catalog.help))
        app.add_handler(CommandHandler(("stats",), catalog.stats))
        app.add_handler(CommandHandler(("works",), catalog.works))
        app.add_handler(
            CallbackQueryHandler(catalog.works_callback, pattern=r"^works:\d+$")
        )
        app.add_handler(CommandHandler(("random",), catalog.random_quote))
        app.add_handler(CommandHandler(("id",), catalog.chat_id))
        app.add_handler(CommandHandler(("version",), catalog.version))
        for language_code, commands in (
            (None, _BOT_COMMANDS_EN),
            ("zh", _BOT_COMMANDS_ZH),
        ):
            try:
                await app.bot.set_my_commands(commands, language_code=language_code)
            except TelegramError as exc:
                logger.warning(
                    "Failed to register bot commands for %s: %s",
                    language_code or "default",
                    exc,
                )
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
                allowed_updates=[
                    Update.INLINE_QUERY,
                    Update.MESSAGE,
                    Update.CALLBACK_QUERY,
                ],
                drop_pending_updates=True,
                error_callback=error_callback,
            )
            await app.start()
        await stop.wait()
    finally:
        for sig in signals:
            loop.remove_signal_handler(sig)
        await _shutdown_applications(apps)
