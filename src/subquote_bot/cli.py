# PYTHON_ARGCOMPLETE_OK
"""Command line interface for subquote-bot."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sqlite3
import sys
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING
from unicodedata import normalize

from subquote_bot import __version__

if TYPE_CHECKING:
    from subquote_bot.store import ExportQuote, ExportSource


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


def _user_path(value: str) -> Path:
    try:
        return Path(value).expanduser()
    except RuntimeError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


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


def _add_language_filter_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--include-language",
        action="extend",
        nargs="+",
        metavar="LANGUAGE",
        help="Only keep subtitle files matching language alias LANGUAGE",
    )
    parser.add_argument(
        "--exclude-language",
        action="extend",
        nargs="+",
        metavar="LANGUAGE",
        help="Skip subtitle files matching language alias LANGUAGE",
    )
    parser.add_argument(
        "--language-detection",
        choices=("auto", "filename", "content"),
        default=None,
        help="Language label strategy: auto, filename, or content (default: auto)",
    )


def _add_path_filter_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--include-path",
        action="extend",
        nargs="+",
        metavar="PATTERN",
        help=(
            "Only keep subtitle files whose relative path or basename "
            "matches glob PATTERN"
        ),
    )
    parser.add_argument(
        "--exclude-path",
        action="extend",
        nargs="+",
        metavar="PATTERN",
        help=(
            "Skip subtitle files whose relative path or basename matches glob PATTERN"
        ),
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
        type=_user_path,
        required=True,
        help="TOML, YAML, JSON configuration file or catalog.sqlite3",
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
        help="Extract voice/audio clips and write catalog.sqlite3",
    )
    prepare_input = prepare.add_mutually_exclusive_group(required=True)
    prepare_input.add_argument(
        "--subtitles",
        nargs="+",
        type=_user_path,
        help="One or more SRT, ASS or LRC files or directories (searched recursively)",
    )
    prepare_input.add_argument(
        "--manifest",
        type=_user_path,
        help="TOML, YAML or JSON manifest defining subtitle sources and options",
    )
    prepare.add_argument(
        "--subtitle-encoding",
        help="Override subtitle encoding (default: auto-detect)",
    )
    _add_style_filter_options(prepare)
    _add_path_filter_options(prepare)
    _add_language_filter_options(prepare)
    prepare.add_argument(
        "--media",
        nargs="+",
        type=_user_path,
        help="Local media files or directories (default: auto-match beside subtitles)",
    )
    prepare.add_argument(
        "--audio-track",
        type=int,
        default=None,
        help="Audio track index, starting at 0 (default: 0)",
    )
    prepare.add_argument(
        "--audio-mode",
        choices=("voice", "audio"),
        default=None,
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
        "--prune",
        action="store_true",
        help="Remove existing catalog sources not present in this run",
    )
    prepare.add_argument(
        "--workers",
        type=int,
        default=1,
        help="Parallel FFmpeg workers for clip extraction (default: 1)",
    )
    prepare.add_argument(
        "--output",
        type=_user_path,
        default=None,
        help="Output catalog directory (required unless set in --manifest)",
    )

    styles = commands.add_parser(
        "styles",
        help="Inspect ASS dialogue styles in subtitle files or directories",
    )
    styles.add_argument(
        "paths",
        nargs="+",
        type=_user_path,
        metavar="PATH",
        help="One or more .ass files or directories (searched recursively)",
    )
    styles.add_argument(
        "--subtitle-encoding",
        help="Override subtitle encoding (default: auto-detect)",
    )

    catalog = commands.add_parser(
        "catalog", help="Inspect or maintain a SQLite quote catalog"
    )
    catalog_commands = catalog.add_subparsers(dest="catalog_command", required=True)

    stats = catalog_commands.add_parser(
        "stats", help="Show source, quote, and audio counts by work"
    )
    stats.add_argument(
        "--catalog",
        type=_user_path,
        required=True,
        help="Catalog directory, config file, or catalog.sqlite3 path",
    )

    sources = catalog_commands.add_parser(
        "sources", help="List imported sources with quote and audio counts"
    )
    sources.add_argument(
        "--catalog",
        type=_user_path,
        required=True,
        help="Catalog directory, config file, or catalog.sqlite3 path",
    )
    sources.add_argument("--work", help="Only list sources for this work title")

    export = catalog_commands.add_parser(
        "export", help="Export catalog sources and quotes as JSON or plain text"
    )
    export.add_argument(
        "--catalog",
        type=_user_path,
        required=True,
        help="Catalog directory, config file, or catalog.sqlite3 path",
    )
    export_target = export.add_mutually_exclusive_group()
    export_target.add_argument("--work", help="Only export sources for this work")
    export_target.add_argument(
        "--source", help="Only export a specific source by its subtitle filename"
    )
    export.add_argument(
        "--format",
        choices=("json", "jsonl", "txt"),
        help="Output format (default: inferred from --output suffix, otherwise txt)",
    )
    export.add_argument(
        "--output",
        type=_user_path,
        help="Write to this file instead of stdout (use - for stdout)",
    )

    verify = catalog_commands.add_parser(
        "verify", help="Verify SQLite integrity, FTS index, and referenced clips"
    )
    verify.add_argument(
        "--catalog",
        type=_user_path,
        required=True,
        help="Catalog directory, config file, or catalog.sqlite3 path",
    )

    remove = catalog_commands.add_parser(
        "remove", help="Remove quotes by work name or subtitle filename"
    )
    remove.add_argument(
        "--catalog",
        type=_user_path,
        required=True,
        help="Catalog directory, config file, or catalog.sqlite3 path",
    )
    remove_target = remove.add_mutually_exclusive_group(required=True)
    remove_target.add_argument("--work", help="Remove all sources with this work title")
    remove_target.add_argument(
        "--source", help="Remove a specific source by its subtitle filename"
    )

    gc = catalog_commands.add_parser(
        "gc", help="Delete unreferenced clip files and optionally compact the database"
    )
    gc.add_argument(
        "--catalog",
        type=_user_path,
        required=True,
        help="Catalog directory, config file, or catalog.sqlite3 path",
    )
    gc.add_argument(
        "--dry-run",
        action="store_true",
        help="Report orphan clip files without deleting them",
    )
    gc.add_argument(
        "--vacuum",
        action="store_true",
        help="Optimize the FTS5 index and VACUUM catalog.sqlite3",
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
    from subquote_bot.preprocess import preprocess, preprocess_manifest

    logging.basicConfig(format="%(levelname)s %(message)s")
    if args.manifest is not None:
        disallowed = [
            flag
            for flag, value in (
                ("--media", args.media),
                ("--subtitle-encoding", args.subtitle_encoding),
                ("--include-style", args.include_style),
                ("--exclude-style", args.exclude_style),
                ("--include-language", args.include_language),
                ("--exclude-language", args.exclude_language),
                ("--language-detection", args.language_detection),
                ("--include-path", args.include_path),
                ("--exclude-path", args.exclude_path),
                ("--audio-track", args.audio_track),
                ("--audio-mode", args.audio_mode),
                ("--work", args.work),
            )
            if value is not None
        ]
        if disallowed:
            flags = ", ".join(disallowed)
            raise ValueError(
                f"{flags} cannot be combined with --manifest; set them in the manifest instead"
            )
        path = preprocess_manifest(
            manifest=args.manifest,
            output=args.output,
            force=args.force,
            workers=args.workers,
            prune=args.prune,
        )
    else:
        if args.output is None:
            raise ValueError("--output is required when using --subtitles")
        path = preprocess(
            subtitles=args.subtitles,
            media=args.media,
            output=args.output,
            audio_track=0 if args.audio_track is None else args.audio_track,
            subtitle_encoding=args.subtitle_encoding,
            include_styles=args.include_style,
            exclude_styles=args.exclude_style,
            include_languages=args.include_language,
            exclude_languages=args.exclude_language,
            language_detection=(
                "auto" if args.language_detection is None else args.language_detection
            ),
            include_paths=args.include_path,
            exclude_paths=args.exclude_path,
            audio_mode="voice" if args.audio_mode is None else args.audio_mode,
            work=args.work,
            force=args.force,
            workers=args.workers,
            prune=args.prune,
        )
    print(f"Wrote {path}")
    if (path.parent / "clips").is_dir():
        print(
            "Local clips require upload_chat_id: set it in the catalog or bots file, "
            "or pass --upload-chat-id or UPLOAD_CHAT_ID when running the bot."
        )


def _format_sample(text: str, max_length: int = 60) -> str:
    if len(text) <= max_length:
        return text
    return f"{text[: max_length - 1]}…"


def run_styles(args: argparse.Namespace) -> None:
    from subquote_bot.preprocess import expand_subtitle_paths
    from subquote_bot.subtitles import inspect_ass_styles

    ass_files = expand_subtitle_paths(args.paths, extensions={".ass"})
    grouped: dict[Path, list[Path]] = {}
    for file_path in ass_files:
        grouped.setdefault(file_path.parent, []).append(file_path)

    for index, (directory, files) in enumerate(grouped.items()):
        if index > 0:
            print()
        summaries = inspect_ass_styles(files, encoding=args.subtitle_encoding)
        label = str(directory)
        file_word = "file" if len(files) == 1 else "files"
        print(f"{label} ({len(files)} .ass {file_word}):")
        if not summaries:
            print("  (no dialogue cues found)")
            continue
        style_width = max(
            len(repr(item.style if item.style else "")) for item in summaries
        )
        for item in summaries:
            style_label = repr(item.style)
            print(
                f"  {item.cue_count:6d} cues ({item.file_count}/{len(files)})  "
                f"{style_label:<{style_width}}  e.g. {_format_sample(item.sample)}"
            )


def _quote_payload(quote: ExportQuote) -> dict[str, object]:
    return {
        "cue_index": quote.cue_index,
        "text": quote.text,
        "work": quote.work,
        "episode": quote.episode,
        "timestamp": quote.timestamp,
        "start_ms": quote.start_ms,
        "end_ms": quote.end_ms,
        "audio_path": quote.audio_path,
        "audio_digest": quote.audio_digest,
        "audio_mode": quote.audio_mode,
        "search_text": quote.search_text,
    }


def _source_payload(
    source: ExportSource, *, include_quotes: bool = True
) -> dict[str, object]:
    payload: dict[str, object] = {
        "subtitle_name": source.subtitle_name,
        "subtitle_sha256": source.subtitle_sha256,
        "media_name": source.media_name,
        "media_fingerprint": source.media_fingerprint,
        "audio_track": source.audio_track,
        "audio_mode": source.audio_mode,
        "params_hash": source.params_hash,
        "work": source.work,
        "episode": source.episode,
        "quote_count": source.quote_count,
        "updated_at": source.updated_at,
    }
    if include_quotes:
        payload["quotes"] = [_quote_payload(quote) for quote in source.quotes]
    return payload


def _export_totals(sources: Sequence[ExportSource]) -> tuple[int, int]:
    total_quotes = sum(len(source.quotes) for source in sources)
    total_audio = sum(
        1
        for source in sources
        for quote in source.quotes
        if quote.audio_path is not None
    )
    return total_quotes, total_audio


def _export_payload(sources: Sequence[ExportSource]) -> dict[str, object]:
    from subquote_bot.store import CATALOG_SCHEMA_VERSION

    total_quotes, total_audio = _export_totals(sources)
    return {
        "schema_version": CATALOG_SCHEMA_VERSION,
        "totals": {
            "sources": len(sources),
            "quotes": total_quotes,
            "audio": total_audio,
        },
        "sources": [_source_payload(source) for source in sources],
    }


def _export_jsonl(sources: Sequence[ExportSource]) -> str:
    lines: list[str] = []
    for source in sources:
        source_payload = _source_payload(source, include_quotes=False)
        for quote in source.quotes:
            record = {
                "source": source_payload,
                "quote": _quote_payload(quote),
            }
            lines.append(json.dumps(record, ensure_ascii=False))
    return "".join(f"{line}\n" for line in lines)


def _format_export_txt(sources: Sequence[ExportSource]) -> str:
    total_quotes, total_audio = _export_totals(sources)
    lines = [
        f"Total: {len(sources)} sources, {total_quotes} quotes, {total_audio} audio"
    ]
    current_work: str | None = None
    have_work = False
    for source in sources:
        if not have_work or source.work != current_work:
            label = source.work if source.work is not None else "(untitled)"
            lines.extend(["", f"=== Work: {label} ==="])
            current_work = source.work
            have_work = True
        lines.append(f"Source: {source.subtitle_name}")
        metadata: list[str] = []
        if source.episode is not None:
            metadata.append(f"episode: {source.episode}")
        if source.media_name is not None:
            metadata.append(f"media: {source.media_name}")
        if source.audio_track is not None:
            metadata.append(f"track: {source.audio_track}")
        if source.audio_mode is not None:
            metadata.append(f"mode: {source.audio_mode}")
        metadata.append(f"updated: {source.updated_at}")
        lines.append("  " + " | ".join(metadata))
        audio_count = sum(1 for quote in source.quotes if quote.audio_path is not None)
        lines.append(f"  quotes: {len(source.quotes)} (audio: {audio_count})")
        if not source.quotes:
            lines.append("  (no quotes)")
            continue
        for quote in source.quotes:
            details = [value for value in (quote.episode, quote.timestamp) if value]
            prefix = f"[{' '.join(details)}] " if details else ""
            text = quote.text.replace("\n", "\n      ")
            lines.append(f"  {quote.cue_index}. {prefix}{text}")
            if quote.audio_path is not None:
                mode = f" [{quote.audio_mode}]" if quote.audio_mode else ""
                lines.append(f"     audio: {quote.audio_path}{mode}")
    return "\n".join(lines) + "\n"


def run_catalog(args: argparse.Namespace) -> None:
    from subquote_bot.store import (
        connect_catalog_db,
        export_catalog_sources,
        gc_catalog_clips,
        init_catalog_db,
        inspect_catalog_db,
        list_source_summaries,
        list_work_stats,
        optimize_catalog_db,
        remove_sources,
        resolve_catalog_db,
        verify_catalog,
    )

    db_path, base_dir = resolve_catalog_db(args.catalog)

    if args.catalog_command == "stats":
        inspect_catalog_db(db_path)
        with closing(connect_catalog_db(db_path, read_only=True)) as conn:
            stats = list_work_stats(conn)
        total_sources = sum(item.source_count for item in stats)
        total_quotes = sum(item.quote_count for item in stats)
        total_audio = sum(item.audio_count for item in stats)
        print(
            f"Total: {total_sources} sources, {total_quotes} quotes, {total_audio} audio"
        )
        for item in stats:
            label = item.work if item.work is not None else "(untitled)"
            print(
                f"  {label}: {item.source_count} sources, "
                f"{item.quote_count} quotes, {item.audio_count} audio"
            )
        return

    if args.catalog_command == "sources":
        inspect_catalog_db(db_path)
        with closing(connect_catalog_db(db_path, read_only=True)) as conn:
            summaries = list_source_summaries(conn, work=args.work)
        if not summaries:
            print("No matching sources found")
            return
        total_sources = len(summaries)
        total_quotes = sum(item.quote_count for item in summaries)
        total_audio = sum(item.audio_count for item in summaries)
        print(
            f"Total: {total_sources} sources, {total_quotes} quotes, "
            f"{total_audio} audio"
        )
        for item in summaries:
            label = item.work if item.work is not None else "(untitled)"
            details: list[str] = []
            if item.episode is not None:
                details.append(f"episode {item.episode}")
            if item.media_name is not None:
                details.append(f"media {item.media_name}")
            if item.audio_mode is not None:
                details.append(item.audio_mode)
            details.append(f"updated {item.updated_at}")
            print(
                f"  [{label}] {item.subtitle_name}: "
                f"{item.quote_count} quotes, {item.audio_count} audio "
                f"({', '.join(details)})"
            )
        return

    if args.catalog_command == "export":
        inspect_catalog_db(db_path)
        with closing(connect_catalog_db(db_path, read_only=True)) as conn:
            sources = export_catalog_sources(
                conn,
                work=args.work,
                subtitle_name=(
                    normalize("NFC", args.source) if args.source is not None else None
                ),
            )
        if not sources:
            raise ValueError("No matching sources found")
        export_format = args.format
        if export_format is None:
            suffix = args.output.suffix.lower() if args.output is not None else ""
            if suffix == ".json":
                export_format = "json"
            elif suffix in {".jsonl", ".ndjson"}:
                export_format = "jsonl"
            else:
                export_format = "txt"
        if export_format == "json":
            payload = _export_payload(sources)
            content = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        elif export_format == "jsonl":
            content = _export_jsonl(sources)
        else:
            content = _format_export_txt(sources)
        if args.output is not None and args.output != Path("-"):
            args.output.write_text(content, encoding="utf-8")
            total_quotes, total_audio = _export_totals(sources)
            print(
                f"Exported {len(sources)} sources, {total_quotes} quotes "
                f"({total_audio} audio) to {args.output}"
            )
        else:
            sys.stdout.write(content)
        return

    if args.catalog_command == "verify":
        inspect_catalog_db(db_path)
        with closing(connect_catalog_db(db_path, read_only=False)) as conn:
            result = verify_catalog(conn, base_dir=base_dir)
        print(
            f"Checked {result.source_count} sources, {result.quote_count} quotes, "
            f"{result.audio_count} audio, {result.checked_clips} local clips"
        )
        if result.issues:
            for issue in result.issues:
                print(f"  - {issue}")
            print(f"Verification failed: {len(result.issues)} issue(s) found")
            raise SystemExit(1)
        print("OK: no issues found")
        return

    if args.catalog_command == "remove":
        with closing(init_catalog_db(db_path)) as conn:
            sources_deleted, quotes_deleted = remove_sources(
                conn,
                work=args.work,
                subtitle_name=(
                    normalize("NFC", args.source) if args.source is not None else None
                ),
            )
        if sources_deleted == 0:
            print("No matching sources found")
            return
        print(f"Removed {sources_deleted} sources and {quotes_deleted} quotes")
        if (base_dir / "clips").is_dir():
            print(
                f"Run 'subquote-bot catalog gc --catalog {args.catalog}' "
                "to delete unreferenced clips."
            )
        return

    if args.catalog_command == "gc":
        with closing(init_catalog_db(db_path)) as conn:
            result = gc_catalog_clips(conn, base_dir=base_dir, dry_run=args.dry_run)
            verb = "Would remove" if args.dry_run else "Removed"
            print(
                f"{verb} {result.orphan_files} orphan clip(s) "
                f"({result.orphan_bytes} bytes)"
            )
            if args.vacuum and not args.dry_run:
                optimize_catalog_db(conn)
                print(f"Optimized and vacuumed {db_path}")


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
        elif args.command == "styles":
            run_styles(args)
        elif args.command == "catalog":
            run_catalog(args)
        else:
            run(args)
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.error(str(exc))
