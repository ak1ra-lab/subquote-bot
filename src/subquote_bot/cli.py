# PYTHON_ARGCOMPLETE_OK
"""Command line interface for subquote-bot."""

import argparse
import logging
import os
import sqlite3
import sys
from collections.abc import Sequence
from pathlib import Path

import argcomplete
from telegram import Update
from telegram.error import InvalidToken, TelegramError

from subquote_bot import __version__
from subquote_bot.bot import build_application
from subquote_bot.config import load_config
from subquote_bot.preprocess import preprocess


class BotLogFormatter(logging.Formatter):
    """Redact credentials even when the SDK includes them in a traceback."""

    def __init__(self, token: str) -> None:
        super().__init__("%(levelname)s %(name)s %(message)s")
        self.token = token

    def format(self, record: logging.LogRecord) -> str:
        if record.exc_info and isinstance(record.exc_info[1], InvalidToken):
            return "Telegram rejected the bot token"
        return super().format(record).replace(self.token, "***")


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
        epilog="The run command is optional. Example: subquote-bot --quotes quotes.txt",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="Start the bot or check its configuration")
    source = run.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--quotes", type=Path, help="UTF-8 text file with one quote per line"
    )
    source.add_argument(
        "--subtitles",
        nargs="+",
        type=Path,
        help="One or more SRT, ASS or LRC files",
    )
    source.add_argument(
        "--config", type=Path, help="TOML, YAML or JSON configuration file"
    )
    run.add_argument(
        "--subtitle-encoding",
        help="Override subtitle encoding (default: auto-detect)",
    )
    _add_style_filter_options(run)
    run.add_argument(
        "--audio-mode",
        choices=("voice", "audio"),
        help="Override delivery mode: voice (.ogg) or audio (.mp3)",
    )
    run.add_argument(
        "--upload-chat-id",
        default=os.getenv("UPLOAD_CHAT_ID"),
        help="Override UPLOAD_CHAT_ID and the configured upload chat for local clips",
    )
    run.add_argument(
        "--token",
        default=os.getenv("BOT_TOKEN"),
        help="Override BOT_TOKEN and the configured token",
    )
    run.add_argument(
        "--check", action="store_true", help="Validate inputs offline without a token"
    )

    prepare = commands.add_parser(
        "preprocess", help="Extract voice/audio clips and write config.json"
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
        "--output", type=Path, required=True, help="New or empty output directory"
    )
    target = prepare.add_mutually_exclusive_group()
    target.add_argument(
        "--upload-chat-id", help="Save the Telegram upload chat ID in config.json"
    )
    target.add_argument(
        "--url-prefix", help="Public URL of the generated clips directory"
    )
    return parser


def run(args: argparse.Namespace) -> None:
    config = load_config(
        config_path=args.config,
        quotes_file=args.quotes,
        subtitles=args.subtitles,
        subtitle_encoding=args.subtitle_encoding,
        include_styles=args.include_style,
        exclude_styles=args.exclude_style,
        audio_mode=args.audio_mode,
        upload_chat_id=args.upload_chat_id,
        token=args.token,
    )
    if args.check:
        audio_count = sum(q.audio is not None for q in config.quotes)
        print(f"Quotes: {len(config.quotes)}, audio: {audio_count}")
        return
    if config.token:
        handler = logging.StreamHandler()
        handler.setFormatter(BotLogFormatter(config.token))
        logging.basicConfig(handlers=[handler])
    try:
        build_application(config).run_polling(
            allowed_updates=[Update.INLINE_QUERY], drop_pending_updates=True
        )
    except InvalidToken as exc:
        raise ValueError("Invalid bot token") from exc
    except TelegramError as exc:
        message = str(exc)
        if config.token:
            message = message.replace(config.token, "***")
        raise ValueError(f"Telegram request failed: {message}") from exc


def run_preprocess(args: argparse.Namespace) -> None:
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
        upload_chat_id=args.upload_chat_id,
        url_prefix=args.url_prefix,
    )
    print(f"Wrote {path}")
    if (
        (path.parent / "clips").is_dir()
        and not args.upload_chat_id
        and not args.url_prefix
    ):
        print(
            "Provide --upload-chat-id or UPLOAD_CHAT_ID when starting the bot with local clips."
        )


def main(argv: Sequence[str] | None = None) -> None:
    parser = create_parser()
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
