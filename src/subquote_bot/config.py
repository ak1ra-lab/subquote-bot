"""Read startup settings and turn all quote sources into a single catalog."""

import json
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated
from urllib.parse import unquote, urlsplit

import yaml
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, SecretStr, StringConstraints

from subquote_bot.subtitles import read_cues

NonEmpty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
MAX_TEXT_LENGTH = 4096
MAX_AUDIO_TEXT_LENGTH = 1024


class Entry(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    text: NonEmpty | None = None
    audio: NonEmpty | None = None


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    token: SecretStr | None = None
    quotes_file: NonEmpty | None = None
    subtitles: list[NonEmpty] = Field(default_factory=list)
    subtitle_encoding: NonEmpty | None = None
    include_styles: list[NonEmpty] = Field(default_factory=list)
    exclude_styles: list[NonEmpty] = Field(default_factory=list)
    quotes: list[NonEmpty | Entry] = Field(default_factory=list)
    url_prefix: HttpUrl | None = None
    upload_chat_id: int | NonEmpty | None = None
    page_size: int = Field(default=10, ge=1, le=50)


@dataclass(frozen=True)
class Quote:
    text: str
    audio: str | Path | None = None


@dataclass(frozen=True)
class Config:
    quotes: tuple[Quote, ...]
    token: str | None = field(repr=False)
    page_size: int
    upload_chat_id: int | str | None
    cache_path: Path


def read_settings(path: Path) -> Settings:
    source = path.read_text(encoding="utf-8-sig")
    match path.suffix.lower():
        case ".toml":
            data = tomllib.loads(source)
        case ".json":
            data = json.loads(source)
        case ".yaml" | ".yml":
            try:
                data = yaml.safe_load(source)
            except yaml.YAMLError as exc:
                # YAML error messages can include the line containing the bot token.
                mark = getattr(exc, "problem_mark", None)
                location = f"line {mark.line + 1}" if mark else ""
                raise ValueError(f"{path} {location}: invalid YAML") from exc
        case _:
            raise ValueError(
                "Expected a .toml, .yaml, .yml or .json configuration file"
            )
    return Settings.model_validate(data)


def resolve_audio(source: str, settings: Settings) -> str | Path:
    if source.startswith("//"):
        raise ValueError("Use an absolute http:// or https:// URL")
    path = Path(source)
    if path.is_absolute():
        if path.suffix.lower() != ".mp3" or not path.is_file():
            raise ValueError(f"Expected an existing local MP3 file: {path}")
        if not 0 < path.stat().st_size <= 50 * 1024 * 1024:
            raise ValueError(
                f"Local MP3 files must be nonempty and at most 50 MB: {path}"
            )
        return path

    parts = urlsplit(source)
    if parts.scheme:
        if not parts.netloc:
            raise ValueError("Missing host in audio URL")
        return str(HttpUrl(source))

    prefix = settings.url_prefix
    if prefix is None:
        raise ValueError("Relative audio paths require url_prefix")
    if prefix.query or prefix.fragment:
        raise ValueError("url_prefix cannot contain a query or fragment")
    if not parts.path or ".." in unquote(parts.path).replace("\\", "/").split("/"):
        raise ValueError("Expected a file path under url_prefix")
    return str(HttpUrl(f"{str(prefix).rstrip('/')}/{source}"))


def make_quote(entry: str | Entry, settings: Settings) -> Quote:
    if isinstance(entry, str):
        return Quote(entry)
    if entry.audio is None:
        if not entry.text:
            raise ValueError("Expected text or audio")
        return Quote(entry.text)
    audio = resolve_audio(entry.audio, settings)
    filename = audio if isinstance(audio, Path) else Path(unquote(urlsplit(audio).path))
    title = entry.text or filename.stem
    if not title.strip():
        raise ValueError("Cannot infer an audio title. Provide text")
    return Quote(title, audio)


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


def load_config(
    *,
    config_path: Path | None = None,
    quotes_file: Path | None = None,
    subtitles: list[Path] | None = None,
    subtitle_encoding: str | None = None,
    include_styles: Sequence[str] | None = None,
    exclude_styles: Sequence[str] | None = None,
    upload_chat_id: str | None = None,
    token: str | None = None,
) -> Config:
    settings = read_settings(config_path) if config_path else Settings()
    base = config_path.parent if config_path else Path.cwd()
    if quotes_file is None and settings.quotes_file:
        quotes_file = base / settings.quotes_file
    if not token and settings.token:
        token = settings.token.get_secret_value()

    quotes = _read_text_quotes(quotes_file) if quotes_file else []
    encoding = subtitle_encoding or settings.subtitle_encoding
    resolved_include = (
        include_styles if include_styles is not None else settings.include_styles
    )
    resolved_exclude = (
        exclude_styles if exclude_styles is not None else settings.exclude_styles
    )
    subtitle_paths = (
        subtitles
        if subtitles is not None
        else [base / name for name in settings.subtitles]
    )
    quotes.extend(
        _read_subtitle_quotes(
            subtitle_paths,
            encoding,
            include_styles=resolved_include,
            exclude_styles=resolved_exclude,
        )
    )

    for index, entry in enumerate(settings.quotes):
        try:
            quote = make_quote(entry, settings)
        except ValueError as exc:
            raise ValueError(f"quotes[{index}]: {exc}") from exc
        limit = MAX_AUDIO_TEXT_LENGTH if quote.audio else MAX_TEXT_LENGTH
        if len(quote.text) > limit:
            raise ValueError(f"quotes[{index}] quote exceeds {limit} characters")
        quotes.append(quote)

    if not quotes:
        raise ValueError(
            "No quotes found. Provide a nonempty text file, subtitle files or quotes list"
        )
    return Config(
        quotes=tuple(dict.fromkeys(quotes)),
        token=token.strip() if token else None,
        page_size=settings.page_size,
        upload_chat_id=upload_chat_id or settings.upload_chat_id,
        cache_path=base / ".subquote-bot.sqlite3",
    )
