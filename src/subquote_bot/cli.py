# PYTHON_ARGCOMPLETE_OK
"""Command line interface for subquote-bot."""

import argparse
import logging
import os
import sqlite3
import sys
from collections.abc import Sequence
from pathlib import Path

from subquote_bot import __version__


class BotLogFormatter(logging.Formatter):
    """Redact credentials even when the SDK includes them in a traceback."""

    def __init__(self, tokens: Sequence[str]) -> None:
        super().__init__("%(levelname)s %(name)s %(message)s")
        self.tokens = tuple(tokens)

    def format(self, record: logging.LogRecord) -> str:
        if record.exc_info:
            from telegram.error import InvalidToken

            if isinstance(record.exc_info[1], InvalidToken):
                return "Telegram rejected the bot token"
        message = super().format(record)
        for token in self.tokens:
            message = message.replace(token, "***")
        return message


def _add_style_filter_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--include-style",
        action="extend",
        nargs="+",
        metavar="PATTERN",
        help="Only keep ASS cues matching style PATTERN (case-insensitive glob)",
    )
    parser.add_argument(
        "--exclude-style",
        action="extend",
        nargs="+",
        metavar="PATTERN",
        help="Skip ASS cues matching style PATTERN (case-insensitive glob)",
    )


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Telegram inline quote bot",
        epilog=(
            "The run command is optional. Example: subquote-bot --config config.toml"
        ),
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="Start the bot or check its configuration")
    run.add_argument(
        "--config",
        type=Path,
        required=True,
        help="TOML, YAML or JSON catalog or multi-bot configuration file",
    )
    run.add_argument(
        "--upload-chat-id",
        help=(
            "Override upload_chat_id and UPLOAD_CHAT_ID for a single bot "
            "(not allowed with a multi-bot configuration)"
        ),
    )
    run.add_argument(
        "--token",
        help="Override BOT_TOKEN for a single bot",
    )
    run.add_argument(
        "--check", action="store_true", help="Validate inputs offline without a token"
    )

    prepare = commands.add_parser(
        "preprocess",
        help="Extract voice/audio clips and populate catalog.sqlite3",
    )
    prepare.add_argument(
        "--subtitles",
        nargs="+",
        type=Path,
        required=True,
        help="One or more SRT, ASS or LRC files",
    )
    prepare.add_argument(
        "--subtitle-encoding",
        help="Override subtitle encoding (default: auto-detect)",
    )
    _add_style_filter_options(prepare)
    prepare.add_argument(
        "--media",
        nargs="+",
        type=Path,
        help="Local media files or directory (default: auto-match beside subtitles)",
    )
    prepare.add_argument(
        "--audio-track", type=int, default=0, help="Audio track index, starting at 0"
    )
    prepare.add_argument(
        "--audio-mode",
        choices=("voice", "audio"),
        default="voice",
        help="Output format: voice (.ogg Opus) or audio (.mp3) (default: voice)",
    )
    prepare.add_argument(
        "--work",
        help="Override detected work title for source metadata",
    )
    prepare.add_argument(
        "--force",
        action="store_true",
        help="Re-process subtitles even if inputs and options have not changed",
    )
    prepare.add_argument(
        "--workers",
        type=int,
        default=1,
        help="Parallel FFmpeg workers for clip extraction (default: 1)",
    )
    prepare.add_argument(
        "--output",
        type=Path,
        required=True,
        help="Output catalog directory (created or updated incrementally)",
    )
    return parser


def run(args: argparse.Namespace) -> None:
    from subquote_bot.config import load_bot_configs

    configs = load_bot_configs(
        config_path=args.config,
        upload_chat_id=args.upload_chat_id,
        token=args.token,
        require_tokens=not args.check,
    )
    if args.check:
        from contextlib import closing

        from subquote_bot.store import open_quote_store

        for config in configs:
            with closing(open_quote_store(config.catalog)) as store:
                print(
                    f"{config.name}: Quotes: {store.count()}, audio: {store.audio_count()}"
                )
        return

    tokens = [config.token for config in configs if config.token]
    if tokens:
        handler = logging.StreamHandler()
        handler.setFormatter(BotLogFormatter(tokens))
        logging.basicConfig(handlers=[handler])
    import asyncio

    from telegram.error import InvalidToken, TelegramError

    from subquote_bot.bot import run_bots

    try:
        asyncio.run(run_bots(configs))
    except InvalidToken as exc:
        raise ValueError("Invalid bot token") from exc
    except TelegramError as exc:
        message = str(exc)
        for token in tokens:
            message = message.replace(token, "***")
        raise ValueError(f"Telegram request failed: {message}") from exc


def run_preprocess(args: argparse.Namespace) -> None:
    from subquote_bot.preprocess import preprocess

    logging.basicConfig(format="%(levelname)s %(message)s")
    path = preprocess(
        subtitles=args.subtitles,
        media=args.media,
        output=args.output,
        audio_track=args.audio_track,
        subtitle_encoding=args.subtitle_encoding,
        include_styles=args.include_style,
        exclude_styles=args.exclude_style,
        audio_mode=args.audio_mode,
        work=args.work,
        force=args.force,
        workers=args.workers,
    )
    print(f"Wrote {path}")
    if (path.parent / "clips").is_dir():
        print(
            "Local clips require upload_chat_id: set it in the catalog or bots file, "
            "or pass --upload-chat-id or UPLOAD_CHAT_ID when running the bot."
        )


def main(argv: Sequence[str] | None = None) -> None:
    parser = create_parser()
    if "_ARGCOMPLETE" in os.environ:
        import argcomplete

        argcomplete.autocomplete(parser)
    arguments = list(argv) if argv is not None else sys.argv[1:]
    if (
        arguments
        and arguments[0].startswith("-")
        and arguments[0] not in {"-h", "--help", "--version"}
    ):
        arguments.insert(0, "run")
    args = parser.parse_args(arguments)
    try:
        if args.command == "preprocess":
            run_preprocess(args)
        else:
            run(args)
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.error(str(exc))
