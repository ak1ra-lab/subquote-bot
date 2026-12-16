"""Load quote catalogs and runtime bot settings."""

import json
import os
import tomllib
from collections.abc import Sequence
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

from subquote_bot.subtitles import read_cues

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

    quotes_db: NonEmpty | None = None
    quotes_file: NonEmpty | None = None
    subtitles: list[NonEmpty] = Field(default_factory=list)
    subtitle_encoding: NonEmpty | None = None
    include_styles: list[NonEmpty] = Field(default_factory=list)
    exclude_styles: list[NonEmpty] = Field(default_factory=list)
    audio_mode: AudioMode | None = None
    quotes: list[NonEmpty | Entry] = Field(default_factory=list)
    url_prefix: HttpUrl | None = None
    upload_chat_id: int | NonEmpty | None = None
    admin_ids: list[int] = Field(default_factory=list)
    page_size: int = Field(default=10, ge=1, le=50)
    show_source_in_message: bool = False
    show_source_in_inline: bool = True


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

    bots: dict[BotName, BotSettings] = Field(min_length=1)

    @model_validator(mode="after")
    def _check_bot_names(self) -> "ServiceSettings":
        if any(name in {".", ".."} for name in self.bots):
            raise ValueError("Bot names cannot be '.' or '..'")
        return self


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
    quotes_db: Path | None = None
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


def _is_catalog_db_path(path: Path) -> bool:
    return path.suffix.lower() in CATALOG_DB_EXTENSIONS


def _load_catalog_settings(path: Path) -> CatalogSettings:
    if _is_catalog_db_path(path):
        return CatalogSettings(quotes_db=path.name)
    return CatalogSettings.model_validate(read_document(path))


def _apply_bot_overrides(
    settings: CatalogSettings, bot: BotSettings
) -> CatalogSettings:
    updates: dict[str, object] = {}
    if bot.admin_ids is not None:
        updates["admin_ids"] = bot.admin_ids
    if bot.url_prefix is not None:
        updates["url_prefix"] = bot.url_prefix
    if bot.page_size is not None:
        updates["page_size"] = bot.page_size
    if bot.show_source_in_message is not None:
        updates["show_source_in_message"] = bot.show_source_in_message
    if bot.show_source_in_inline is not None:
        updates["show_source_in_inline"] = bot.show_source_in_inline
    return settings.model_copy(update=updates) if updates else settings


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

    prefix = settings.url_prefix
    if prefix is None:
        return _resolve_local_audio(
            (base or Path.cwd()) / path, settings.audio_mode, hint_url_prefix=True
        )
    if prefix.query or prefix.fragment:
        raise ValueError("url_prefix cannot contain a query or fragment")
    if not parts.path or ".." in unquote(parts.path).replace("\\", "/").split("/"):
        raise ValueError("Expected a file path under url_prefix")
    url = str(HttpUrl(f"{str(prefix).rstrip('/')}/{source}"))
    return url, infer_audio_mode(url, settings.audio_mode)


def make_quote(
    entry: str | Entry,
    settings: CatalogSettings,
    *,
    base: Path | None = None,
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
    audio, resolved_mode = resolve_audio(entry.audio, settings, base=base)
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


def _read_text_quotes(path: Path) -> list[Quote]:
    quotes: list[Quote] = []
    with path.open(encoding="utf-8-sig") as lines:
        for number, line in enumerate(lines, 1):
            text = line.strip()
            if not text:
                continue
            if len(text) > MAX_TEXT_LENGTH:
                raise ValueError(
                    f"{path}:{number} quote exceeds {MAX_TEXT_LENGTH} characters"
                )
            quotes.append(Quote(text))
    return quotes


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


def _build_catalog(
    settings: CatalogSettings,
    *,
    base: Path,
    cache_path: Path,
    upload_chat_id: int | str | None = None,
) -> CatalogConfig:
    quotes_file = base / settings.quotes_file if settings.quotes_file else None
    quotes = _read_text_quotes(quotes_file) if quotes_file else []
    subtitle_paths = [base / name for name in settings.subtitles]
    quotes.extend(
        _read_subtitle_quotes(
            subtitle_paths,
            settings.subtitle_encoding,
            include_styles=settings.include_styles,
            exclude_styles=settings.exclude_styles,
        )
    )

    for index, entry in enumerate(settings.quotes):
        try:
            quote = make_quote(entry, settings, base=base)
        except ValueError as exc:
            raise ValueError(f"quotes[{index}]: {exc}") from exc
        limit = MAX_AUDIO_TEXT_LENGTH if quote.audio else MAX_TEXT_LENGTH
        if len(quote.display_text) > limit:
            raise ValueError(f"quotes[{index}] quote exceeds {limit} characters")
        quotes.append(quote)

    quotes_db: Path | None = None
    db_quote_count = 0
    if settings.quotes_db is not None:
        from subquote_bot.store import inspect_catalog_db

        if settings.url_prefix is not None and (
            settings.url_prefix.query or settings.url_prefix.fragment
        ):
            raise ValueError("url_prefix cannot contain a query or fragment")
        quotes_db = (base / settings.quotes_db).resolve()
        db_quote_count, _ = inspect_catalog_db(quotes_db)

    if not quotes and db_quote_count == 0:
        raise ValueError(
            "No quotes found. Provide a nonempty catalog database, text file, "
            "subtitle files or quotes list"
        )
    override = (
        upload_chat_id.strip() if isinstance(upload_chat_id, str) else upload_chat_id
    )
    resolved_upload_chat_id = override or settings.upload_chat_id
    return CatalogConfig(
        quotes=tuple(dict.fromkeys(quotes)),
        page_size=settings.page_size,
        upload_chat_id=resolved_upload_chat_id,
        cache_path=cache_path,
        show_source_in_message=settings.show_source_in_message,
        show_source_in_inline=settings.show_source_in_inline,
        quotes_db=quotes_db,
        base_dir=base.resolve(),
        url_prefix=str(settings.url_prefix)
        if settings.url_prefix is not None
        else None,
        audio_mode=settings.audio_mode,
        admin_ids=tuple(dict.fromkeys(settings.admin_ids)),
    )


def _cache_path(config_path: Path) -> Path:
    return config_path.parent / CACHE_FILENAME


def load_catalog(
    *,
    config_path: Path,
    upload_chat_id: int | str | None = None,
) -> CatalogConfig:
    settings = _load_catalog_settings(config_path)
    return _build_catalog(
        settings,
        base=config_path.parent,
        cache_path=_cache_path(config_path),
        upload_chat_id=upload_chat_id,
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


def load_bot_configs(
    *,
    config_path: Path,
    upload_chat_id: str | None = None,
    token: str | None = None,
    require_tokens: bool = True,
) -> list[BotConfig]:
    cache_path = _cache_path(config_path)
    if _is_catalog_db_path(config_path):
        settings = _load_catalog_settings(config_path)
    else:
        document = read_document(config_path)
        if isinstance(document, dict) and "bots" in document:
            if isinstance(document["bots"], list):
                raise ValueError(
                    "bots must be a table keyed by bot name, e.g. [bots.name]"
                )
            if upload_chat_id is not None or token is not None:
                raise ValueError(
                    "Single-bot options cannot be used with a multi-bot config"
                )
            service = ServiceSettings.model_validate(document)
            bots: list[BotConfig] = []
            for name, bot in service.bots.items():
                catalog_path = config_path.parent / bot.catalog
                try:
                    bot_catalog_settings = _apply_bot_overrides(
                        _load_catalog_settings(catalog_path), bot
                    )
                    catalog = _build_catalog(
                        bot_catalog_settings,
                        base=catalog_path.parent,
                        cache_path=cache_path,
                        upload_chat_id=bot.upload_chat_id,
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
                        f"Bots {seen_tokens[resolved]} and {bot_config.name} "
                        "use the same token"
                    )
                seen_tokens[resolved] = bot_config.name
            return bots
        settings = CatalogSettings.model_validate(document)

    base = config_path.parent
    name = config_path.stem
    raw_token = token if token is not None else os.getenv("BOT_TOKEN")
    resolved_token = None
    if raw_token is not None:
        resolved_token = raw_token.strip() or None
    if resolved_token is None and require_tokens:
        raise ValueError(
            "Provide a bot token via --token, BOT_TOKEN or the bot configuration"
        )
    resolved_upload_chat_id = (
        upload_chat_id if upload_chat_id is not None else os.getenv("UPLOAD_CHAT_ID")
    )
    catalog = _build_catalog(
        settings,
        base=base,
        cache_path=cache_path,
        upload_chat_id=resolved_upload_chat_id,
    )
    return [BotConfig(name=name, token=resolved_token, catalog=catalog)]
