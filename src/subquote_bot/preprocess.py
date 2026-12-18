"""Turn subtitle or lyric files and local media into a SQLite-backed quote catalog."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import uuid
from collections.abc import Collection, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from unicodedata import normalize

from pydantic import BaseModel, ConfigDict, Field, model_validator

from subquote_bot.config import (
    AUDIO_MODE_EXTENSIONS,
    MAX_AUDIO_TEXT_LENGTH,
    MAX_LOCAL_AUDIO_BYTES,
    MAX_TEXT_LENGTH,
    QUOTE_FILE_EXTENSIONS,
    AudioMode,
    ExpandedPath,
    NonEmpty,
    expand_path_entries,
    format_quote_text,
    read_document,
    read_quote_file_lines,
    search_key,
)
from subquote_bot.languages import (
    LanguageDetection,
    filter_subtitle_paths,
)
from subquote_bot.path_filters import is_subtitle_path_allowed
from subquote_bot.store import (
    CATALOG_DB_FILENAME,
    QuoteInput,
    existing_source_clips,
    get_source,
    init_catalog_db,
    prune_sources,
    replace_source_quotes,
)
from subquote_bot.subtitles import SUBTITLE_EXTENSIONS, Cue, read_cues

logger = logging.getLogger(__name__)

_FINGERPRINT_SAMPLE_BYTES = 64 * 1024

MEDIA_EXTENSIONS = frozenset(
    {
        ".mkv",
        ".mp4",
        ".m4v",
        ".webm",
        ".mov",
        ".avi",
        ".ts",
        ".m2ts",
        ".flv",
        ".wmv",
        ".mka",
        ".flac",
        ".mp3",
        ".m4a",
        ".ogg",
        ".opus",
        ".wav",
        ".aac",
        ".wma",
        ".alac",
    }
)
STEM_SEPARATORS = (".", "_", "-", " ", "[", "(", "【", "（")
LANGUAGE_TAGS = frozenset(
    {
        "zh",
        "zh-cn",
        "zh-tw",
        "zh-hk",
        "zh-sg",
        "zh-hans",
        "zh-hant",
        "zh_cn",
        "zh_tw",
        "zh_hans",
        "zh_hant",
        "chs",
        "cht",
        "sc",
        "tc",
        "gb",
        "big5",
        "cn",
        "tw",
        "en",
        "eng",
        "en-us",
        "en-gb",
        "ja",
        "jp",
        "jpn",
        "ko",
        "kor",
        "kr",
        "fr",
        "fra",
        "fre",
        "de",
        "deu",
        "ger",
        "es",
        "spa",
        "ru",
        "rus",
        "ar",
        "ara",
        "pt",
        "por",
        "it",
        "ita",
        "forced",
        "default",
        "sdh",
        "cc",
        "hi",
        "sub",
        "subs",
        "chs&jpn",
        "cht&jpn",
        "chs_jpn",
        "cht_jpn",
        "jpsc",
        "jptc",
        "scjp",
        "tcjp",
    }
)
_LANGUAGE_TAG_ALTERNATION = "|".join(
    re.escape(tag) for tag in sorted(LANGUAGE_TAGS, key=len, reverse=True)
)
TRAILING_TAG_RE = re.compile(
    rf"(?:[._\-\s]+({_LANGUAGE_TAG_ALTERNATION})"
    rf"|[\s._\-]*[\[(【（]([^\[\]()【】（）]+)[\])】）])$",
    re.IGNORECASE,
)


def _normalize_stem(stem: str) -> str:
    return normalize("NFC", stem).casefold()


def _trim_language_tag(stem: str) -> str | None:
    match = TRAILING_TAG_RE.search(stem)
    if match is None:
        return None
    tag = (match.group(1) or match.group(2) or "").strip()
    if _normalize_stem(tag) not in LANGUAGE_TAGS:
        return None
    trimmed = stem[: match.start()].rstrip("._- ")
    return trimmed or None


def _strip_known_language_tags(stem: str) -> list[str]:
    prefixes = [stem]
    current = stem
    while trimmed := _trim_language_tag(current):
        prefixes.append(trimmed)
        current = trimmed
    return prefixes


def format_timestamp(milliseconds: int) -> str:
    seconds = milliseconds // 1000
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def _format_episode_value(value: object) -> str:
    if isinstance(value, int):
        return f"{value:02d}"
    if isinstance(value, (list, tuple)):
        return "-E".join(_format_episode_value(item) for item in value)
    return str(value)


@dataclass(frozen=True)
class PreparedEntry:
    text: str
    timestamp: str | None
    start_ms: int | None
    end_ms: int | None


@dataclass(frozen=True)
class PreparedSource:
    source_path: Path
    media: Path | None
    source_name: str
    source_sha256: str
    media_fingerprint: str | None
    audio_track: int | None
    audio_mode: AudioMode | None
    params_hash: str
    work: str | None
    episode: str | None
    entries: tuple[PreparedEntry, ...]


class ManifestSource(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    subtitles: NonEmpty | list[NonEmpty] | None = None
    quote_files: NonEmpty | list[NonEmpty] | None = None
    media: NonEmpty | list[NonEmpty] | None = None
    subtitle_encoding: NonEmpty | None = None
    include_styles: list[NonEmpty] | None = None
    exclude_styles: list[NonEmpty] | None = None
    include_languages: list[NonEmpty] | None = None
    exclude_languages: list[NonEmpty] | None = None
    language_detection: LanguageDetection | None = None
    include_paths: list[NonEmpty] | None = None
    exclude_paths: list[NonEmpty] | None = None
    audio_track: int | None = Field(default=None, ge=0)
    audio_mode: AudioMode | None = None
    work: NonEmpty | None = None

    @model_validator(mode="after")
    def _check_non_empty_paths(self) -> "ManifestSource":
        if (self.subtitles is None) == (self.quote_files is None):
            raise ValueError("Provide exactly one of subtitles or quote_files")
        if isinstance(self.subtitles, list) and not self.subtitles:
            raise ValueError("subtitles must not be empty")
        if isinstance(self.quote_files, list) and not self.quote_files:
            raise ValueError("quote_files must not be empty")
        if isinstance(self.media, list) and not self.media:
            raise ValueError("media must not be empty")
        if self.quote_files is not None:
            disallowed = [
                name
                for name in (
                    "media",
                    "subtitle_encoding",
                    "include_styles",
                    "exclude_styles",
                    "include_languages",
                    "exclude_languages",
                    "language_detection",
                    "include_paths",
                    "exclude_paths",
                    "audio_track",
                    "audio_mode",
                )
                if getattr(self, name) is not None
            ]
            if disallowed:
                raise ValueError(
                    f"{', '.join(disallowed)} cannot be used with quote_files"
                )
        return self


class PreprocessManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    output: NonEmpty | None = None
    subtitle_encoding: NonEmpty | None = None
    include_styles: list[NonEmpty] = Field(default_factory=list)
    exclude_styles: list[NonEmpty] = Field(default_factory=list)
    include_languages: list[NonEmpty] = Field(default_factory=list)
    exclude_languages: list[NonEmpty] = Field(default_factory=list)
    language_detection: LanguageDetection = "auto"
    include_paths: list[NonEmpty] = Field(default_factory=list)
    exclude_paths: list[NonEmpty] = Field(default_factory=list)
    audio_track: int = Field(default=0, ge=0)
    audio_mode: AudioMode = "voice"
    sources: list[ManifestSource] = Field(min_length=1)


def load_preprocess_manifest(path: Path) -> PreprocessManifest:
    path = path.expanduser()
    if not path.is_file():
        raise ValueError(f"Manifest file not found: {path}")
    return PreprocessManifest.model_validate(read_document(path))


def _expand_subtitle_entries(
    subtitles: Path | Sequence[Path],
    *,
    extensions: Collection[str] | None = None,
) -> list[ExpandedPath]:
    raw_items = [subtitles] if isinstance(subtitles, Path) else list(subtitles)
    if not raw_items:
        raise ValueError("Provide at least one subtitle file or directory")
    return expand_path_entries(
        raw_items,
        extensions=extensions if extensions is not None else SUBTITLE_EXTENSIONS,
        label="subtitle",
    )


def expand_subtitle_paths(
    subtitles: Path | Sequence[Path],
    *,
    extensions: Collection[str] | None = None,
) -> list[Path]:
    """Expand subtitle files and directories (recursively) into a deduplicated list."""
    return [
        entry.path
        for entry in _expand_subtitle_entries(subtitles, extensions=extensions)
    ]


def _guess_source_metadata(path: Path) -> tuple[str | None, str | None]:
    from guessit import guessit

    # Let Guessit classify the full filename itself. Forcing an episode type
    # or stripping suffix tags first can turn numbers in titles or track labels
    # into extra episodes, e.g. "White Album 2 [01]" or "... .chi.2.ass".
    matches = guessit(path.name)
    raw_title = matches.get("title")
    if isinstance(raw_title, (list, tuple)):
        raw_title = raw_title[0] if raw_title else None
    work = str(raw_title).strip() if raw_title is not None else None
    raw_episode = matches.get("episode")
    if raw_episode is None:
        return work or None, None
    episode = f"E{_format_episode_value(raw_episode)}"
    raw_season = matches.get("season")
    if raw_season is not None:
        episode = f"S{_format_episode_value(raw_season)}{episode}"
    return work or None, episode


def _pick_unique(subtitle: Path, matches: list[Path]) -> Path:
    unique = list({path.resolve(): path for path in matches}.values())
    if len(unique) == 1:
        return unique[0]
    names = ", ".join(str(path) for path in sorted(unique))
    raise ValueError(
        f"Multiple media files match {subtitle}: {names}. Specify --media to disambiguate"
    )


def _find_matching_media(subtitle: Path, candidates: Sequence[Path]) -> Path | None:
    sub_resolved = subtitle.resolve()
    indexed = [
        (candidate, _normalize_stem(candidate.stem))
        for candidate in candidates
        if candidate.resolve() != sub_resolved
    ]
    sub_key = _normalize_stem(subtitle.stem)

    exact = [path for path, key in indexed if key == sub_key]
    if exact:
        return _pick_unique(subtitle, exact)

    prefix = sub_key
    while "." in prefix:
        prefix = prefix.rsplit(".", 1)[0]
        if not prefix:
            break
        matches = [path for path, key in indexed if key == prefix]
        if matches:
            return _pick_unique(subtitle, matches)

    prefix_matches = [
        (len(key), path)
        for path, key in indexed
        if key
        and sub_key.startswith(key)
        and len(sub_key) > len(key)
        and sub_key[len(key)] in STEM_SEPARATORS
    ]
    if prefix_matches:
        best_length = max(length for length, _ in prefix_matches)
        return _pick_unique(
            subtitle,
            [path for length, path in prefix_matches if length == best_length],
        )

    for base in _strip_known_language_tags(sub_key):
        reverse_matches = [
            path
            for path, key in indexed
            if key.startswith(base)
            and len(key) > len(base)
            and key[len(base)] in STEM_SEPARATORS
        ]
        if reverse_matches:
            return _pick_unique(subtitle, reverse_matches)

    return None


def match_media(subtitle: Path, candidates: Sequence[Path]) -> Path:
    matched = _find_matching_media(subtitle, candidates)
    if matched is None:
        raise ValueError(f"No matching media file found for {subtitle}")
    return matched


def _media_files_in_dir(directory: Path, *, recursive: bool = False) -> list[Path]:
    entries = directory.rglob("*") if recursive else directory.iterdir()
    return sorted(
        path
        for path in entries
        if path.is_file() and path.suffix.lower() in MEDIA_EXTENSIONS
    )


def resolve_media_pairs(
    subtitles: Sequence[Path], media: Path | Sequence[Path] | None
) -> list[tuple[Path, Path | None]]:
    if not subtitles:
        raise ValueError("Provide at least one subtitle file")

    if media is None:
        dir_cache: dict[Path, list[Path]] = {}
        pairs: list[tuple[Path, Path | None]] = []
        for subtitle in subtitles:
            parent = subtitle.parent.resolve()
            if parent not in dir_cache:
                dir_cache[parent] = _media_files_in_dir(parent)
            matched = _find_matching_media(subtitle, dir_cache[parent])
            if matched is None:
                logger.warning(
                    "No matching media file found for %s; extracting text only",
                    subtitle,
                )
                pairs.append((subtitle, None))
            else:
                pairs.append((subtitle, matched.resolve()))
        return pairs

    raw_media_inputs = [media] if isinstance(media, Path) else list(media)
    media_inputs = [item.expanduser() for item in raw_media_inputs]
    if not media_inputs:
        raise ValueError("Provide at least one media file or directory")
    for item in media_inputs:
        if not item.exists():
            raise ValueError(f"Media file not found: {item}")

    if len(subtitles) == 1 and len(media_inputs) == 1 and media_inputs[0].is_file():
        return [(subtitles[0], media_inputs[0].resolve())]

    candidates: list[Path] = []
    for item in media_inputs:
        if item.is_dir():
            candidates.extend(_media_files_in_dir(item, recursive=True))
        elif item.is_file():
            candidates.append(item)
        else:
            raise ValueError(f"Media file not found: {item}")

    return [
        (subtitle, match_media(subtitle, candidates).resolve())
        for subtitle in subtitles
    ]


def _sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


def _media_fingerprint(path: Path) -> str:
    """Fast content fingerprint using file size plus first and last 64 KiB."""
    size = path.stat().st_size
    hasher = hashlib.sha256()
    hasher.update(str(size).encode("ascii"))
    with path.open("rb") as handle:
        hasher.update(handle.read(_FINGERPRINT_SAMPLE_BYTES))
        if size > _FINGERPRINT_SAMPLE_BYTES:
            handle.seek(max(0, size - _FINGERPRINT_SAMPLE_BYTES))
            hasher.update(handle.read(_FINGERPRINT_SAMPLE_BYTES))
    return hasher.hexdigest()


def _params_hash(
    *,
    subtitle_encoding: str | None,
    include_styles: Sequence[str] | None,
    exclude_styles: Sequence[str] | None,
    audio_track: int | None,
    audio_mode: AudioMode | None,
    work: str | None,
    episode: str | None,
    include_languages: Sequence[str] | None = None,
    exclude_languages: Sequence[str] | None = None,
    language_detection: str = "auto",
    include_paths: Sequence[str] | None = None,
    exclude_paths: Sequence[str] | None = None,
) -> str:
    payload = {
        "subtitle_encoding": subtitle_encoding,
        "include_styles": list(include_styles or ()),
        "exclude_styles": list(exclude_styles or ()),
        "include_languages": list(include_languages or ()),
        "exclude_languages": list(exclude_languages or ()),
        "language_detection": language_detection,
        "include_paths": list(include_paths or ()),
        "exclude_paths": list(exclude_paths or ()),
        "audio_track": audio_track,
        "audio_mode": audio_mode,
        "work": work,
        "episode": episode,
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _source_name(path: Path) -> str:
    return normalize("NFC", path.resolve().name)


_subtitle_name = _source_name


def extract_clip(
    media: Path,
    track: int,
    cue: Cue,
    output: Path,
    audio_mode: AudioMode = "voice",
) -> None:
    # Seek before decoding so late cues do not require replaying the whole movie.
    # -bitexact keeps container headers (such as Ogg serial numbers) deterministic.
    command = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-abort_on",
        "empty_output",
        "-protocol_whitelist",
        "file",
        "-ss",
        f"{cue.start / 1000:.3f}",
        "-i",
        str(media),
    ]
    if cue.end is not None:
        command.extend(["-t", f"{(cue.end - cue.start) / 1000:.3f}"])
    command.extend(
        [
            "-map",
            f"0:a:{track}",
            "-map_metadata",
            "-1",
            "-map_chapters",
            "-1",
            "-bitexact",
        ]
    )
    if audio_mode == "voice":
        command.extend(
            [
                "-ac",
                "1",
                "-ar",
                "48000",
                "-c:a",
                "libopus",
                "-b:a",
                "64k",
            ]
        )
    else:
        command.extend(
            [
                "-ac",
                "2",
                "-c:a",
                "libmp3lame",
                "-q:a",
                "4",
            ]
        )
    command.append(str(output))
    try:
        result = subprocess.run(
            command, check=False, stderr=subprocess.PIPE, timeout=300
        )
    except FileNotFoundError as exc:
        raise ValueError("Install FFmpeg and make sure ffmpeg is on PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"FFmpeg timed out at {cue.start} ms") from exc
    if result.returncode:
        detail = (
            result.stderr.decode(errors="replace").strip() or "no audio in this range"
        )
        raise ValueError(
            f"FFmpeg failed at {cue.start} ms (audio track {track}): {detail}"
        )


def _extract_and_store_clip(
    *,
    media: Path,
    audio_track: int,
    cue: Cue,
    audio_mode: AudioMode,
    output_dir: Path,
    tmp_dir: Path,
) -> tuple[str, str]:
    extension = AUDIO_MODE_EXTENSIONS[audio_mode]
    tmp_path = tmp_dir / f"{uuid.uuid4().hex}{extension}"
    try:
        extract_clip(media, audio_track, cue, tmp_path, audio_mode=audio_mode)
        size = tmp_path.stat().st_size
        if not 0 < size <= MAX_LOCAL_AUDIO_BYTES:
            max_mb = MAX_LOCAL_AUDIO_BYTES // (1024 * 1024)
            raise ValueError(
                f"Extracted clip must be nonempty and at most {max_mb} MB: {tmp_path}"
            )
        digest = _sha256_file(tmp_path)
        rel_path = f"clips/{digest[:2]}/{digest}{extension}"
        dest = output_dir / rel_path
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.is_file() and dest.stat().st_size > 0:
            tmp_path.unlink(missing_ok=True)
        else:
            os.replace(tmp_path, dest)
        return rel_path, digest
    finally:
        tmp_path.unlink(missing_ok=True)


def _validate_output_dir(output: Path) -> None:
    if not output.exists():
        return
    if not output.is_dir():
        raise ValueError(f"Output path is not a directory: {output}")
    if not any(output.iterdir()):
        return

    db_path = output / CATALOG_DB_FILENAME
    if not db_path.is_file():
        raise ValueError(
            f"Output directory is not empty and has no {CATALOG_DB_FILENAME}: {output}"
        )


def _prepare_sources(
    *,
    subtitles: Path | Sequence[Path],
    media: Path | Sequence[Path] | None = None,
    audio_track: int = 0,
    subtitle_encoding: str | None = None,
    include_styles: Sequence[str] | None = None,
    exclude_styles: Sequence[str] | None = None,
    include_languages: Sequence[str] | None = None,
    exclude_languages: Sequence[str] | None = None,
    language_detection: LanguageDetection = "auto",
    include_paths: Sequence[str] | None = None,
    exclude_paths: Sequence[str] | None = None,
    audio_mode: AudioMode = "voice",
    work: str | None = None,
    seen_names: set[str] | None = None,
) -> list[PreparedSource]:
    if audio_track < 0:
        raise ValueError("--audio-track must be zero or greater")
    if audio_mode not in AUDIO_MODE_EXTENSIONS:
        raise ValueError("audio_mode must be 'voice' or 'audio'")
    work_override = work.strip() if work is not None else None
    if work is not None and not work_override:
        raise ValueError("--work cannot be empty")

    subtitle_inputs = [subtitles] if isinstance(subtitles, Path) else list(subtitles)
    subtitle_entries = _expand_subtitle_entries(subtitles)
    if include_paths or exclude_paths:
        subtitle_entries = [
            entry
            for entry in subtitle_entries
            if is_subtitle_path_allowed(
                (
                    entry.path.relative_to(entry.root).as_posix()
                    if entry.root is not None
                    else entry.path.name
                ),
                include_patterns=include_paths,
                exclude_patterns=exclude_paths,
            )
        ]
    subtitle_paths = [entry.path for entry in subtitle_entries]
    subtitle_paths = filter_subtitle_paths(
        subtitle_paths,
        include_languages=include_languages,
        exclude_languages=exclude_languages,
        language_detection=language_detection,
        subtitle_encoding=subtitle_encoding,
        path_inputs=subtitle_inputs,
    )
    if not subtitle_paths:
        raise ValueError(
            "No subtitle files remain after language filtering and path filtering "
            f"(work={work!r}, "
            f"include_paths={list(include_paths or ())!r}, "
            f"exclude_paths={list(exclude_paths or ())!r}, "
            f"include_languages={list(include_languages or ())!r}, "
            f"exclude_languages={list(exclude_languages or ())!r}, "
            f"language_detection={language_detection!r}, "
            f"subtitles={[str(item) for item in subtitle_inputs]!r})"
        )
    pairs = resolve_media_pairs(subtitle_paths, media)

    prepared_sources: list[PreparedSource] = []
    names = seen_names if seen_names is not None else set()
    for subtitle, media_path in pairs:
        metadata_source = media_path if media_path is not None else subtitle
        guessed_work, episode = _guess_source_metadata(metadata_source)
        resolved_work = work_override if work_override is not None else guessed_work
        name = _source_name(subtitle)
        if name in names:
            raise ValueError(
                f"Duplicate subtitle filename {name!r} in the same preprocess run"
            )
        names.add(name)

        cues = read_cues(
            subtitle,
            subtitle_encoding,
            include_styles=include_styles,
            exclude_styles=exclude_styles,
        )
        limit = MAX_AUDIO_TEXT_LENGTH if media_path is not None else MAX_TEXT_LENGTH
        kind = "caption" if media_path is not None else "quote"
        valid_entries: list[PreparedEntry] = []
        for index, cue in enumerate(cues, 1):
            if cue.start < 0 or (cue.end is not None and cue.end <= cue.start):
                logger.warning(
                    "%s: skipping cue %d with invalid time range (%d..%s ms)",
                    subtitle,
                    index,
                    cue.start,
                    cue.end,
                )
                continue
            timestamp = format_timestamp(cue.start)
            display_text = format_quote_text(
                cue.text, work=resolved_work, episode=episode, timestamp=timestamp
            )
            if len(display_text) > limit:
                raise ValueError(
                    f"{subtitle}: cue {index} exceeds the {limit}-character {kind} limit"
                )
            valid_entries.append(PreparedEntry(cue.text, timestamp, cue.start, cue.end))

        if not valid_entries:
            continue

        source_audio_track = audio_track if media_path is not None else None
        source_audio_mode: AudioMode | None = (
            audio_mode if media_path is not None else None
        )
        prepared_sources.append(
            PreparedSource(
                source_path=subtitle,
                media=media_path,
                source_name=name,
                source_sha256=_sha256_file(subtitle),
                media_fingerprint=(
                    _media_fingerprint(media_path) if media_path is not None else None
                ),
                audio_track=source_audio_track,
                audio_mode=source_audio_mode,
                params_hash=_params_hash(
                    subtitle_encoding=subtitle_encoding,
                    include_styles=include_styles,
                    exclude_styles=exclude_styles,
                    include_languages=include_languages,
                    exclude_languages=exclude_languages,
                    language_detection=language_detection,
                    include_paths=include_paths,
                    exclude_paths=exclude_paths,
                    audio_track=source_audio_track,
                    audio_mode=source_audio_mode,
                    work=resolved_work,
                    episode=episode,
                ),
                work=resolved_work,
                episode=episode,
                entries=tuple(valid_entries),
            )
        )
    return prepared_sources


def _prepare_quote_files(
    quote_files: Path | Sequence[Path],
    *,
    work: str | None = None,
    seen_names: set[str] | None = None,
) -> list[PreparedSource]:
    work_override = work.strip() if work is not None else None
    if work is not None and not work_override:
        raise ValueError("--work cannot be empty")
    paths = [quote_files] if isinstance(quote_files, Path) else list(quote_files)
    if not paths:
        raise ValueError("Provide at least one quote file or directory")
    expanded = expand_path_entries(
        paths,
        extensions=QUOTE_FILE_EXTENSIONS,
        label="quote",
    )
    prepared_sources: list[PreparedSource] = []
    names = seen_names if seen_names is not None else set()
    for expanded_path in expanded:
        source_path = expanded_path.path
        name = _source_name(source_path)
        if name in names:
            raise ValueError(
                f"Duplicate quote filename {name!r} in the same preprocess run"
            )
        names.add(name)
        lines = read_quote_file_lines(source_path)
        if not lines:
            continue
        entries = tuple(PreparedEntry(line, None, None, None) for line in lines)
        prepared_sources.append(
            PreparedSource(
                source_path=source_path,
                media=None,
                source_name=name,
                source_sha256=_sha256_file(source_path),
                media_fingerprint=None,
                audio_track=None,
                audio_mode=None,
                params_hash=_params_hash(
                    subtitle_encoding=None,
                    include_styles=None,
                    exclude_styles=None,
                    include_languages=None,
                    exclude_languages=None,
                    language_detection="auto",
                    include_paths=None,
                    exclude_paths=None,
                    audio_track=None,
                    audio_mode=None,
                    work=work_override,
                    episode=None,
                ),
                work=work_override,
                episode=None,
                entries=entries,
            )
        )
    return prepared_sources


def _commit_sources(
    prepared_sources: Sequence[PreparedSource],
    *,
    output: Path,
    force: bool = False,
    workers: int = 1,
    prune: bool = False,
) -> Path:
    if workers < 1:
        raise ValueError("--workers must be 1 or greater")
    if not prepared_sources:
        raise ValueError("No valid subtitle cues or quote entries found")

    output = output.resolve()
    _validate_output_dir(output)

    created_output = not output.exists()
    output.mkdir(parents=True, exist_ok=True)
    db_path = output / CATALOG_DB_FILENAME
    tmp_dir = output / "clips" / ".tmp"
    committed_sources = 0

    try:
        with closing(init_catalog_db(db_path)) as conn:
            for source in prepared_sources:
                existing = get_source(conn, source.source_name)
                source_audio_track = source.audio_track
                source_audio_mode = source.audio_mode
                if (
                    existing is not None
                    and not force
                    and existing.subtitle_sha256 == source.source_sha256
                    and existing.media_fingerprint == source.media_fingerprint
                    and existing.audio_track == source_audio_track
                    and existing.audio_mode == source_audio_mode
                    and existing.params_hash == source.params_hash
                ):
                    logger.info("Skipped unchanged source: %s", source.source_name)
                    continue

                reusable_clips: dict[
                    tuple[int | None, int | None], tuple[str, str]
                ] = {}
                if (
                    existing is not None
                    and not force
                    and source.media is not None
                    and existing.media_fingerprint == source.media_fingerprint
                    and existing.audio_track == source_audio_track
                    and existing.audio_mode == source_audio_mode
                ):
                    reusable_clips = existing_source_clips(conn, existing.id)

                clip_results: list[tuple[str | None, str | None]] = [
                    (None, None)
                ] * len(source.entries)
                to_extract: list[tuple[int, Cue]] = []

                if source.media is not None:
                    assert source_audio_track is not None
                    assert source_audio_mode is not None
                    for idx, entry in enumerate(source.entries):
                        assert entry.start_ms is not None
                        range_key = (entry.start_ms, entry.end_ms)
                        reused = reusable_clips.get(range_key)
                        if reused is not None and (output / reused[0]).is_file():
                            clip_results[idx] = reused
                        else:
                            to_extract.append(
                                (
                                    idx,
                                    Cue(
                                        entry.text,
                                        entry.start_ms,
                                        entry.end_ms,
                                    ),
                                )
                            )

                    if to_extract:
                        tmp_dir.mkdir(parents=True, exist_ok=True)
                        media_path = source.media
                        total_to_extract = len(to_extract)
                        if workers == 1 or total_to_extract == 1:
                            for done_count, (idx, cue) in enumerate(to_extract, 1):
                                clip_results[idx] = _extract_and_store_clip(
                                    media=media_path,
                                    audio_track=source_audio_track,
                                    cue=cue,
                                    audio_mode=source_audio_mode,
                                    output_dir=output,
                                    tmp_dir=tmp_dir,
                                )
                                if done_count % 50 == 0:
                                    print(
                                        f"Extracted {done_count}/{total_to_extract} clips "
                                        f"({source.source_path.name})",
                                        flush=True,
                                    )
                        else:
                            with ThreadPoolExecutor(max_workers=workers) as executor:
                                futures = [
                                    (
                                        idx,
                                        executor.submit(
                                            _extract_and_store_clip,
                                            media=media_path,
                                            audio_track=source_audio_track,
                                            cue=cue,
                                            audio_mode=source_audio_mode,
                                            output_dir=output,
                                            tmp_dir=tmp_dir,
                                        ),
                                    )
                                    for idx, cue in to_extract
                                ]
                                for done_count, (idx, future) in enumerate(futures, 1):
                                    clip_results[idx] = future.result()
                                    if done_count % 50 == 0:
                                        print(
                                            f"Extracted {done_count}/{total_to_extract} clips "
                                            f"({source.source_path.name})",
                                            flush=True,
                                        )

                quote_inputs: list[QuoteInput] = []
                seen_entries: set[
                    tuple[str, str | None, str | None, str | None, str | None]
                ] = set()
                for idx, entry in enumerate(source.entries, 1):
                    audio_path, audio_digest = clip_results[idx - 1]
                    dedup_key = (
                        entry.text,
                        audio_path,
                        source.work,
                        source.episode,
                        entry.timestamp,
                    )
                    if dedup_key in seen_entries:
                        continue
                    seen_entries.add(dedup_key)
                    display_text = format_quote_text(
                        entry.text,
                        work=source.work,
                        episode=source.episode,
                        timestamp=entry.timestamp,
                    )
                    quote_inputs.append(
                        QuoteInput(
                            cue_index=idx,
                            text=entry.text,
                            work=source.work,
                            episode=source.episode,
                            timestamp=entry.timestamp,
                            start_ms=entry.start_ms,
                            end_ms=entry.end_ms,
                            audio_path=audio_path,
                            audio_digest=audio_digest,
                            audio_mode=source_audio_mode if audio_path else None,
                            search_text=search_key(display_text),
                        )
                    )

                replace_source_quotes(
                    conn,
                    subtitle_name=source.source_name,
                    subtitle_sha256=source.source_sha256,
                    media_name=source.media.name if source.media is not None else None,
                    media_fingerprint=source.media_fingerprint,
                    audio_track=source_audio_track,
                    audio_mode=source_audio_mode,
                    params_hash=source.params_hash,
                    work=source.work,
                    episode=source.episode,
                    quotes=quote_inputs,
                )
                committed_sources += 1

            if prune:
                pruned_sources, pruned_quotes = prune_sources(
                    conn,
                    keep_subtitle_names={
                        source.source_name for source in prepared_sources
                    },
                )
                if pruned_sources:
                    logger.info(
                        "Pruned %d stale source(s) and %d quote(s)",
                        pruned_sources,
                        pruned_quotes,
                    )

        return db_path
    except Exception:
        if created_output and committed_sources == 0:
            shutil.rmtree(output, ignore_errors=True)
        raise
    finally:
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)


def preprocess(
    *,
    subtitles: Path | Sequence[Path],
    output: Path,
    media: Path | Sequence[Path] | None = None,
    audio_track: int = 0,
    subtitle_encoding: str | None = None,
    include_styles: Sequence[str] | None = None,
    exclude_styles: Sequence[str] | None = None,
    include_languages: Sequence[str] | None = None,
    exclude_languages: Sequence[str] | None = None,
    language_detection: LanguageDetection = "auto",
    include_paths: Sequence[str] | None = None,
    exclude_paths: Sequence[str] | None = None,
    audio_mode: AudioMode = "voice",
    work: str | None = None,
    force: bool = False,
    workers: int = 1,
    prune: bool = False,
) -> Path:
    if workers < 1:
        raise ValueError("--workers must be 1 or greater")
    output = output.expanduser().resolve()
    _validate_output_dir(output)
    prepared_sources = _prepare_sources(
        subtitles=subtitles,
        media=media,
        audio_track=audio_track,
        subtitle_encoding=subtitle_encoding,
        include_styles=include_styles,
        exclude_styles=exclude_styles,
        include_languages=include_languages,
        exclude_languages=exclude_languages,
        language_detection=language_detection,
        include_paths=include_paths,
        exclude_paths=exclude_paths,
        audio_mode=audio_mode,
        work=work,
    )
    return _commit_sources(
        prepared_sources,
        output=output,
        force=force,
        workers=workers,
        prune=prune,
    )


def _resolve_manifest_paths(raw: str | Sequence[str], base_dir: Path) -> list[Path]:
    values = [raw] if isinstance(raw, str) else list(raw)
    paths: list[Path] = []
    for value in values:
        path = Path(value).expanduser()
        paths.append(path if path.is_absolute() else base_dir / path)
    return paths


def preprocess_manifest(
    *,
    manifest: Path,
    output: Path | None = None,
    force: bool = False,
    workers: int = 1,
    prune: bool = False,
) -> Path:
    if workers < 1:
        raise ValueError("--workers must be 1 or greater")
    resolved_manifest = manifest.expanduser().resolve()
    parsed = load_preprocess_manifest(resolved_manifest)
    manifest_dir = resolved_manifest.parent

    if output is not None:
        target_output = output.expanduser().resolve()
    elif parsed.output is not None:
        configured = Path(parsed.output).expanduser()
        target_output = (
            configured.resolve()
            if configured.is_absolute()
            else (manifest_dir / configured).resolve()
        )
    else:
        raise ValueError("Specify --output or set 'output' in the manifest")

    _validate_output_dir(target_output)

    prepared_sources: list[PreparedSource] = []
    seen_names: set[str] = set()
    for entry in parsed.sources:
        if entry.quote_files is not None:
            quote_paths = _resolve_manifest_paths(entry.quote_files, manifest_dir)
            prepared_sources.extend(
                _prepare_quote_files(
                    quote_paths,
                    work=entry.work,
                    seen_names=seen_names,
                )
            )
            continue
        assert entry.subtitles is not None
        subtitle_paths = _resolve_manifest_paths(entry.subtitles, manifest_dir)
        media_paths = (
            _resolve_manifest_paths(entry.media, manifest_dir)
            if entry.media is not None
            else None
        )
        prepared_sources.extend(
            _prepare_sources(
                subtitles=subtitle_paths,
                media=media_paths,
                audio_track=(
                    entry.audio_track
                    if entry.audio_track is not None
                    else parsed.audio_track
                ),
                subtitle_encoding=(
                    entry.subtitle_encoding
                    if entry.subtitle_encoding is not None
                    else parsed.subtitle_encoding
                ),
                include_styles=(
                    entry.include_styles
                    if entry.include_styles is not None
                    else parsed.include_styles
                ),
                exclude_styles=(
                    entry.exclude_styles
                    if entry.exclude_styles is not None
                    else parsed.exclude_styles
                ),
                include_languages=(
                    entry.include_languages
                    if entry.include_languages is not None
                    else parsed.include_languages
                ),
                exclude_languages=(
                    entry.exclude_languages
                    if entry.exclude_languages is not None
                    else parsed.exclude_languages
                ),
                language_detection=(
                    entry.language_detection
                    if entry.language_detection is not None
                    else parsed.language_detection
                ),
                include_paths=(
                    entry.include_paths
                    if entry.include_paths is not None
                    else parsed.include_paths
                ),
                exclude_paths=(
                    entry.exclude_paths
                    if entry.exclude_paths is not None
                    else parsed.exclude_paths
                ),
                audio_mode=(
                    entry.audio_mode
                    if entry.audio_mode is not None
                    else parsed.audio_mode
                ),
                work=entry.work,
                seen_names=seen_names,
            )
        )

    return _commit_sources(
        prepared_sources,
        output=target_output,
        force=force,
        workers=workers,
        prune=prune,
    )
