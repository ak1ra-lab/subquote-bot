"""Load quote catalogs and runtime bot settings."""

import json
import os
import tomllib
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from html import escape
from pathlib import Path
from typing import Annotated, Literal
from unicodedata import normalize
from urllib.parse import unquote, urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    SecretStr,
    StringConstraints,
    model_validator,
)

from subquote_bot.subtitles import SUBTITLE_EXTENSIONS, read_cues

NonEmpty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
BotName = Annotated[
    str,
    StringConstraints(min_length=1, pattern=r"^[A-Za-z0-9._-]+$"),
]
AudioMode = Literal["voice", "audio"]

MAX_TEXT_LENGTH = 4096
MAX_AUDIO_TEXT_LENGTH = 1024
MAX_LOCAL_AUDIO_BYTES = 50 * 1024 * 1024
CACHE_FILENAME = "subquote-bot.sqlite3"
CATALOG_DB_EXTENSIONS = frozenset({".sqlite", ".sqlite3", ".db"})
QUOTE_FILE_EXTENSIONS = frozenset({".txt"})
AUDIO_MODE_EXTENSIONS: dict[AudioMode, str] = {"voice": ".ogg", "audio": ".mp3"}
EXTENSION_AUDIO_MODES: dict[str, AudioMode] = {
    extension: mode for mode, extension in AUDIO_MODE_EXTENSIONS.items()
}


class Entry(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    text: NonEmpty | None = None
    audio: NonEmpty | None = None
    work: NonEmpty | None = None
    episode: NonEmpty | None = None
    timestamp: NonEmpty | None = None


class CatalogSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    quote_files: NonEmpty | list[NonEmpty] | None = None
    subtitles: NonEmpty | list[NonEmpty] | None = None
    subtitle_encoding: NonEmpty | None = None
    include_styles: list[NonEmpty] = Field(default_factory=list)
    exclude_styles: list[NonEmpty] = Field(default_factory=list)
    audio_mode: AudioMode | None = None
    quotes: list[NonEmpty | Entry] = Field(default_factory=list)


class BotSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    catalog: NonEmpty
    token: SecretStr | None = None
    token_env: NonEmpty | None = None
    upload_chat_id: int | NonEmpty | None = None
    admin_ids: list[int] | None = None
    url_prefix: HttpUrl | None = None
    page_size: int | None = Field(default=None, ge=1, le=50)
    show_source_in_message: bool | None = None
    show_source_in_inline: bool | None = None

    @model_validator(mode="after")
    def _check_token_source(self) -> "BotSettings":
        if (self.token is None) == (self.token_env is None):
            raise ValueError("Provide exactly one of token or token_env")
        if self.token is not None and not self.token.get_secret_value().strip():
            raise ValueError("token must not be empty")
        return self


class ServiceSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    upload_chat_id: int | NonEmpty | None = None
    admin_ids: list[int] | None = None
    url_prefix: HttpUrl | None = None
    page_size: int | None = Field(default=None, ge=1, le=50)
    show_source_in_message: bool | None = None
    show_source_in_inline: bool | None = None
    bots: dict[BotName, BotSettings] = Field(min_length=1)

    @model_validator(mode="after")
    def _check_bot_names(self) -> "ServiceSettings":
        if any(name in {".", ".."} for name in self.bots):
            raise ValueError("Bot names cannot be '.' or '..'")
        return self


@dataclass(frozen=True)
class RuntimeSettings:
    upload_chat_id: int | str | None = None
    admin_ids: tuple[int, ...] = ()
    url_prefix: str | None = None
    page_size: int = 10
    show_source_in_message: bool = False
    show_source_in_inline: bool = True


DEFAULT_RUNTIME = RuntimeSettings()


@dataclass(frozen=True)
class ExpandedPath:
    path: Path
    root: Path | None


def _quote_attribution(
    work: str | None, episode: str | None, timestamp: str | None
) -> str:
    return " · ".join(value for value in (work, episode, timestamp) if value)


def format_quote_text(
    text: str,
    *,
    work: str | None = None,
    episode: str | None = None,
    timestamp: str | None = None,
) -> str:
    attribution = _quote_attribution(work, episode, timestamp)
    return f"{text}\n\n{attribution}" if attribution else text


def format_quote_html(
    text: str,
    *,
    work: str | None = None,
    episode: str | None = None,
    timestamp: str | None = None,
    include_source: bool = True,
) -> str:
    escaped_text = escape(text)
    if not include_source:
        return escaped_text
    attribution = _quote_attribution(work, episode, timestamp)
    if not attribution:
        return escaped_text
    return f"{escaped_text}\n\n<i>{escape(attribution)}</i>"


def search_key(text: str) -> str:
    return normalize("NFC", text.casefold())


@dataclass(frozen=True)
class Quote:
    text: str
    audio: str | Path | None = None
    audio_mode: AudioMode | None = None
    work: str | None = None
    episode: str | None = None
    timestamp: str | None = None
    audio_digest: str | None = field(default=None, compare=False)

    @property
    def source_text(self) -> str:
        return _quote_attribution(self.work, self.episode, self.timestamp)

    @property
    def display_text(self) -> str:
        return format_quote_text(
            self.text,
            work=self.work,
            episode=self.episode,
            timestamp=self.timestamp,
        )

    @property
    def display_html(self) -> str:
        return format_quote_html(
            self.text,
            work=self.work,
            episode=self.episode,
            timestamp=self.timestamp,
        )

    def html_text(self, *, include_source: bool = True) -> str:
        return format_quote_html(
            self.text,
            work=self.work,
            episode=self.episode,
            timestamp=self.timestamp,
            include_source=include_source,
        )


@dataclass(frozen=True)
class CatalogConfig:
    quotes: tuple[Quote, ...]
    page_size: int
    upload_chat_id: int | str | None
    cache_path: Path
    show_source_in_message: bool = False
    show_source_in_inline: bool = True
    catalog_db: Path | None = None
    base_dir: Path | None = None
    url_prefix: str | None = None
    audio_mode: AudioMode | None = None
    admin_ids: tuple[int, ...] = ()


@dataclass(frozen=True)
class BotConfig:
    name: str
    token: str | None = field(repr=False)
    catalog: CatalogConfig


def read_document(path: Path) -> object:
    source = path.read_text(encoding="utf-8-sig")
    match path.suffix.lower():
        case ".toml":
            return tomllib.loads(source)
        case ".json":
            return json.loads(source)
        case ".yaml" | ".yml":
            import yaml

            try:
                return yaml.safe_load(source)
            except yaml.YAMLError as exc:
                # YAML error messages can include the line containing the bot token.
                mark = getattr(exc, "problem_mark", None)
                location = f"line {mark.line + 1}" if mark else ""
                raise ValueError(f"{path} {location}: invalid YAML") from exc
        case _:
            raise ValueError(
                "Expected a .toml, .yaml, .yml or .json configuration file"
            )


def is_catalog_db_path(path: Path) -> bool:
    return path.suffix.lower() in CATALOG_DB_EXTENSIONS


def load_catalog_settings(path: Path) -> CatalogSettings:
    if is_catalog_db_path(path):
        raise ValueError(
            f"Expected a catalog configuration file, not a SQLite catalog: {path}"
        )
    return CatalogSettings.model_validate(read_document(path))


def expand_path_entries(
    inputs: str | Path | Sequence[str | Path],
    *,
    base: Path | None = None,
    extensions: Collection[str],
    label: str,
) -> list[ExpandedPath]:
    """Expand files and recursively scanned directories, deduplicated in order."""
    raw_items = [inputs] if isinstance(inputs, (str, Path)) else list(inputs)
    if not raw_items:
        raise ValueError(f"Provide at least one {label} file or directory")
    allowed = {
        extension.lower() if extension.startswith(".") else f".{extension.lower()}"
        for extension in extensions
    }
    entries: list[ExpandedPath] = []
    seen: set[Path] = set()
    for raw_item in raw_items:
        item = Path(raw_item).expanduser()
        if base is not None and not item.is_absolute():
            item = base / item
        if not item.exists():
            raise ValueError(f"{label.capitalize()} path not found: {item}")
        if item.is_dir():
            matches = sorted(
                path
                for path in item.rglob("*")
                if path.is_file() and path.suffix.lower() in allowed
            )
            if not matches:
                raise ValueError(f"No {label} files found in directory: {item}")
            for match in matches:
                resolved = match.resolve()
                if resolved in seen:
                    continue
                seen.add(resolved)
                entries.append(ExpandedPath(match, item))
        elif item.is_file():
            resolved = item.resolve()
            if resolved not in seen:
                seen.add(resolved)
                entries.append(ExpandedPath(item, None))
        else:
            raise ValueError(
                f"{label.capitalize()} path is not a file or directory: {item}"
            )
    return entries


def infer_audio_mode(audio: str | Path, configured: AudioMode | None) -> AudioMode:
    if configured is not None:
        return configured
    suffix = (
        audio.suffix.lower()
        if isinstance(audio, Path)
        else Path(unquote(urlsplit(audio).path)).suffix.lower()
    )
    return EXTENSION_AUDIO_MODES.get(suffix, "voice")


def _resolve_local_audio(
    path: Path, configured: AudioMode | None, *, hint_url_prefix: bool = False
) -> tuple[Path, AudioMode]:
    hint = " (or set url_prefix for relative URLs)" if hint_url_prefix else ""
    if configured is not None:
        expected = AUDIO_MODE_EXTENSIONS[configured]
        if path.suffix.lower() != expected or not path.is_file():
            raise ValueError(
                f"Expected an existing local {expected} file{hint}: {path}"
            )
        resolved_mode: AudioMode = configured
    else:
        suffix = path.suffix.lower()
        if suffix not in EXTENSION_AUDIO_MODES or not path.is_file():
            raise ValueError(
                f"Expected an existing local .ogg or .mp3 file{hint}: {path}"
            )
        resolved_mode = EXTENSION_AUDIO_MODES[suffix]
    if not 0 < path.stat().st_size <= MAX_LOCAL_AUDIO_BYTES:
        max_mb = MAX_LOCAL_AUDIO_BYTES // (1024 * 1024)
        raise ValueError(
            f"Local audio files must be nonempty and at most {max_mb} MB: {path}"
        )
    return path.resolve(), resolved_mode


def resolve_audio(
    source: str,
    settings: CatalogSettings,
    *,
    base: Path | None = None,
    url_prefix: str | None = None,
) -> tuple[str | Path, AudioMode]:
    if source.startswith("//"):
        raise ValueError("Use an absolute http:// or https:// URL")
    path = Path(source)
    if path.is_absolute():
        return _resolve_local_audio(path, settings.audio_mode)

    parts = urlsplit(source)
    if parts.scheme:
        if not parts.netloc:
            raise ValueError("Missing host in audio URL")
        url = str(HttpUrl(source))
        return url, infer_audio_mode(url, settings.audio_mode)

    if url_prefix is None:
        return _resolve_local_audio(
            (base or Path.cwd()) / path, settings.audio_mode, hint_url_prefix=True
        )
    if not parts.path or ".." in unquote(parts.path).replace("\\", "/").split("/"):
        raise ValueError("Expected a file path under url_prefix")
    url = str(HttpUrl(f"{url_prefix.rstrip('/')}/{source}"))
    return url, infer_audio_mode(url, settings.audio_mode)


def make_quote(
    entry: str | Entry,
    settings: CatalogSettings,
    *,
    base: Path | None = None,
    url_prefix: str | None = None,
) -> Quote:
    if isinstance(entry, str):
        return Quote(entry)
    if entry.audio is None:
        if not entry.text:
            raise ValueError("Expected text or audio")
        return Quote(
            entry.text,
            work=entry.work,
            episode=entry.episode,
            timestamp=entry.timestamp,
        )
    audio, resolved_mode = resolve_audio(
        entry.audio, settings, base=base, url_prefix=url_prefix
    )
    filename = audio if isinstance(audio, Path) else Path(unquote(urlsplit(audio).path))
    title = entry.text or filename.stem
    if not title.strip():
        raise ValueError("Cannot infer an audio title. Provide text")
    return Quote(
        title,
        audio,
        resolved_mode,
        work=entry.work,
        episode=entry.episode,
        timestamp=entry.timestamp,
    )


def read_quote_file_lines(path: Path) -> list[str]:
    lines: list[str] = []
    with path.open(encoding="utf-8-sig") as handle:
        for number, line in enumerate(handle, 1):
            text = line.strip()
            if not text:
                continue
            if len(text) > MAX_TEXT_LENGTH:
                raise ValueError(
                    f"{path}:{number} quote exceeds {MAX_TEXT_LENGTH} characters"
                )
            lines.append(text)
    return lines


def _read_text_quotes(path: Path) -> list[Quote]:
    return [Quote(text) for text in read_quote_file_lines(path)]


def _read_subtitle_quotes(
    paths: Sequence[Path],
    encoding: str | None,
    *,
    include_styles: Sequence[str] | None,
    exclude_styles: Sequence[str] | None,
) -> list[Quote]:
    quotes: list[Quote] = []
    for path in paths:
        cues = read_cues(
            path,
            encoding,
            include_styles=include_styles,
            exclude_styles=exclude_styles,
        )
        for index, cue in enumerate(cues, 1):
            if len(cue.text) > MAX_TEXT_LENGTH:
                raise ValueError(
                    f"{path}: cue {index} exceeds {MAX_TEXT_LENGTH} characters"
                )
            quotes.append(Quote(cue.text))
    return quotes


def _validate_url_prefix(prefix: HttpUrl | None) -> str | None:
    if prefix is None:
        return None
    if prefix.query or prefix.fragment:
        raise ValueError("url_prefix cannot contain a query or fragment")
    return str(prefix)


def _build_catalog(
    settings: CatalogSettings,
    *,
    base: Path,
    cache_path: Path,
    runtime: RuntimeSettings = DEFAULT_RUNTIME,
) -> CatalogConfig:
    url_prefix = _validate_url_prefix(
        HttpUrl(runtime.url_prefix) if runtime.url_prefix is not None else None
    )
    quotes: list[Quote] = []
    if settings.quote_files is not None:
        quote_entries = (
            expand_path_entries(
                settings.quote_files,
                base=base,
                extensions=QUOTE_FILE_EXTENSIONS,
                label="quote",
            )
            if settings.quote_files != []
            else []
        )
        for entry in quote_entries:
            quotes.extend(_read_text_quotes(entry.path))
    if settings.subtitles is not None:
        subtitle_entries = (
            expand_path_entries(
                settings.subtitles,
                base=base,
                extensions=SUBTITLE_EXTENSIONS,
                label="subtitle",
            )
            if settings.subtitles != []
            else []
        )
        quotes.extend(
            _read_subtitle_quotes(
                [entry.path for entry in subtitle_entries],
                settings.subtitle_encoding,
                include_styles=settings.include_styles,
                exclude_styles=settings.exclude_styles,
            )
        )

    for index, entry in enumerate(settings.quotes):
        try:
            quote = make_quote(entry, settings, base=base, url_prefix=url_prefix)
        except ValueError as exc:
            raise ValueError(f"quotes[{index}]: {exc}") from exc
        limit = MAX_AUDIO_TEXT_LENGTH if quote.audio else MAX_TEXT_LENGTH
        if len(quote.display_text) > limit:
            raise ValueError(f"quotes[{index}] quote exceeds {limit} characters")
        quotes.append(quote)

    if not quotes:
        raise ValueError(
            "No quotes found. Provide quote files, subtitle files or quotes"
        )
    return CatalogConfig(
        quotes=tuple(dict.fromkeys(quotes)),
        page_size=runtime.page_size,
        upload_chat_id=runtime.upload_chat_id,
        cache_path=cache_path,
        show_source_in_message=runtime.show_source_in_message,
        show_source_in_inline=runtime.show_source_in_inline,
        base_dir=base.resolve(),
        url_prefix=url_prefix,
        audio_mode=settings.audio_mode,
        admin_ids=runtime.admin_ids,
    )


def _build_db_catalog(
    db_path: Path,
    *,
    cache_path: Path,
    runtime: RuntimeSettings = DEFAULT_RUNTIME,
) -> CatalogConfig:
    from subquote_bot.store import inspect_catalog_db

    resolved = db_path.resolve()
    quote_count, _ = inspect_catalog_db(resolved)
    if quote_count == 0:
        raise ValueError("No quotes found in catalog database")
    url_prefix = _validate_url_prefix(
        HttpUrl(runtime.url_prefix) if runtime.url_prefix is not None else None
    )
    return CatalogConfig(
        quotes=(),
        page_size=runtime.page_size,
        upload_chat_id=runtime.upload_chat_id,
        cache_path=cache_path,
        show_source_in_message=runtime.show_source_in_message,
        show_source_in_inline=runtime.show_source_in_inline,
        catalog_db=resolved,
        base_dir=resolved.parent,
        url_prefix=url_prefix,
        admin_ids=runtime.admin_ids,
    )


def _cache_path(config_path: Path) -> Path:
    return config_path.parent / CACHE_FILENAME


def load_catalog(
    *,
    config_path: Path,
    runtime: RuntimeSettings = DEFAULT_RUNTIME,
) -> CatalogConfig:
    """Load a small content-only catalog configuration."""
    settings = load_catalog_settings(config_path)
    return _build_catalog(
        settings,
        base=config_path.parent,
        cache_path=_cache_path(config_path),
        runtime=runtime,
    )


def _resolve_token(name: str, bot: BotSettings, *, require: bool) -> str | None:
    if bot.token is not None:
        token = bot.token.get_secret_value().strip()
    else:
        assert bot.token_env is not None
        token = os.environ.get(bot.token_env, "").strip()
    if token:
        return token
    if require:
        if bot.token_env is not None:
            raise ValueError(
                f"Environment variable {bot.token_env} is not set for bot {name}"
            )
        raise ValueError(f"Bot {name} token cannot be empty")
    return None


def _resolve_runtime(service: ServiceSettings, bot: BotSettings) -> RuntimeSettings:
    upload_chat_id = (
        bot.upload_chat_id if bot.upload_chat_id is not None else service.upload_chat_id
    )
    if isinstance(upload_chat_id, str):
        upload_chat_id = upload_chat_id.strip() or None
    admin_ids = bot.admin_ids if bot.admin_ids is not None else service.admin_ids
    url_prefix = bot.url_prefix if bot.url_prefix is not None else service.url_prefix
    page_size = bot.page_size if bot.page_size is not None else service.page_size
    show_in_message = (
        bot.show_source_in_message
        if bot.show_source_in_message is not None
        else service.show_source_in_message
    )
    show_in_inline = (
        bot.show_source_in_inline
        if bot.show_source_in_inline is not None
        else service.show_source_in_inline
    )
    return RuntimeSettings(
        upload_chat_id=upload_chat_id,
        admin_ids=tuple(dict.fromkeys(admin_ids or ())),
        url_prefix=_validate_url_prefix(url_prefix),
        page_size=10 if page_size is None else page_size,
        show_source_in_message=False if show_in_message is None else show_in_message,
        show_source_in_inline=True if show_in_inline is None else show_in_inline,
    )


def load_bot_configs(
    *,
    config_path: Path,
    require_tokens: bool = True,
) -> list[BotConfig]:
    if is_catalog_db_path(config_path):
        raise ValueError(
            "Expected a service configuration with a [bots.<name>] table, "
            f"not a SQLite catalog: {config_path}"
        )
    document = read_document(config_path)
    if not isinstance(document, dict) or "bots" not in document:
        raise ValueError("Expected a service configuration with a [bots.<name>] table")
    if isinstance(document["bots"], list):
        raise ValueError("bots must be a table keyed by bot name, e.g. [bots.name]")
    service = ServiceSettings.model_validate(document)
    cache_path = _cache_path(config_path)
    bots: list[BotConfig] = []
    for name, bot in service.bots.items():
        runtime = _resolve_runtime(service, bot)
        catalog_path = config_path.parent / bot.catalog
        try:
            if is_catalog_db_path(catalog_path):
                catalog = _build_db_catalog(
                    catalog_path,
                    cache_path=cache_path,
                    runtime=runtime,
                )
            else:
                catalog = _build_catalog(
                    load_catalog_settings(catalog_path),
                    base=catalog_path.parent,
                    cache_path=cache_path,
                    runtime=runtime,
                )
        except ValueError as exc:
            raise ValueError(f"Bot {name}: {exc}") from exc
        bots.append(
            BotConfig(
                name=name,
                token=_resolve_token(name, bot, require=require_tokens),
                catalog=catalog,
            )
        )
    seen_tokens: dict[str, str] = {}
    for bot_config in bots:
        resolved = bot_config.token
        if resolved is None:
            continue
        if resolved in seen_tokens:
            raise ValueError(
                f"Bots {seen_tokens[resolved]} and {bot_config.name} use the same token"
            )
        seen_tokens[resolved] = bot_config.name
    return bots
