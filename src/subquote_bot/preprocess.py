"""Turn subtitle or lyric files and local media into a bot-ready voice/audio catalog."""

import json
import logging
import re
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from unicodedata import normalize

from subquote_bot.config import (
    AUDIO_MODE_EXTENSIONS,
    MAX_AUDIO_TEXT_LENGTH,
    MAX_TEXT_LENGTH,
    AudioMode,
    CatalogSettings,
    format_quote_text,
    resolve_audio,
)
from subquote_bot.subtitles import Cue, read_cues

logger = logging.getLogger(__name__)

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
class PreparedCue:
    media: Path | None
    cue: Cue
    work: str | None
    episode: str | None
    timestamp: str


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


def _media_files_in_dir(directory: Path) -> list[Path]:
    return sorted(
        path
        for path in directory.iterdir()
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

    media_inputs = [media] if isinstance(media, Path) else list(media)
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
            candidates.extend(_media_files_in_dir(item))
        elif item.is_file():
            candidates.append(item)
        else:
            raise ValueError(f"Media file not found: {item}")

    return [
        (subtitle, match_media(subtitle, candidates).resolve())
        for subtitle in subtitles
    ]


def extract_clip(
    media: Path,
    track: int,
    cue: Cue,
    output: Path,
    audio_mode: AudioMode = "voice",
) -> None:
    # Seek before decoding so late cues do not require replaying the whole movie.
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


def preprocess(
    *,
    subtitles: Path | Sequence[Path],
    output: Path,
    media: Path | Sequence[Path] | None = None,
    audio_track: int = 0,
    subtitle_encoding: str | None = None,
    include_styles: Sequence[str] | None = None,
    exclude_styles: Sequence[str] | None = None,
    audio_mode: AudioMode = "voice",
) -> Path:
    if audio_track < 0:
        raise ValueError("--audio-track must be zero or greater")
    if audio_mode not in AUDIO_MODE_EXTENSIONS:
        raise ValueError("audio_mode must be 'voice' or 'audio'")
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise ValueError(f"Choose a new or empty output directory: {output}")

    subtitle_paths = [subtitles] if isinstance(subtitles, Path) else list(subtitles)
    pairs = resolve_media_pairs(subtitle_paths, media)

    tasks: list[PreparedCue] = []
    for subtitle, media_path in pairs:
        metadata_source = media_path if media_path is not None else subtitle
        work, episode = _guess_source_metadata(metadata_source)
        cues = read_cues(
            subtitle,
            subtitle_encoding,
            include_styles=include_styles,
            exclude_styles=exclude_styles,
        )
        limit = MAX_AUDIO_TEXT_LENGTH if media_path is not None else MAX_TEXT_LENGTH
        kind = "caption" if media_path is not None else "quote"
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
                cue.text, work=work, episode=episode, timestamp=timestamp
            )
            if len(display_text) > limit:
                raise ValueError(
                    f"{subtitle}: cue {index} exceeds the {limit}-character {kind} limit"
                )
            tasks.append(PreparedCue(media_path, cue, work, episode, timestamp))

    if not tasks:
        raise ValueError("No valid subtitle cues found")

    total_clips = sum(task.media is not None for task in tasks)
    settings = CatalogSettings.model_validate(
        {"audio_mode": audio_mode if total_clips else None}
    )
    extension = AUDIO_MODE_EXTENSIONS[audio_mode]
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    # Publish only a complete set. A failed extraction leaves no partial config or clips.
    with TemporaryDirectory(dir=output.parent) as temp:
        staging = Path(temp)
        clips = staging / "clips"
        if total_clips:
            clips.mkdir()
        quotes: list[dict[str, str]] = []
        clip_index = 0
        for task in tasks:
            entry: dict[str, str] = {"text": task.cue.text}
            if task.media is not None:
                clip_index += 1
                name = f"{clip_index:06}{extension}"
                extract_clip(
                    task.media,
                    audio_track,
                    task.cue,
                    clips / name,
                    audio_mode=audio_mode,
                )
                source = f"clips/{name}"
                resolve_audio(source, settings, base=staging)
                entry["audio"] = source
                if clip_index % 50 == 0:
                    print(f"Extracted {clip_index}/{total_clips} clips", flush=True)
            if task.work:
                entry["work"] = task.work
            if task.episode:
                entry["episode"] = task.episode
            entry["timestamp"] = task.timestamp
            quotes.append(entry)

        data = settings.model_dump(
            mode="json", exclude_none=True, exclude_defaults=True
        )
        data["quotes"] = quotes
        (staging / "config.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        staging.rename(output)
    return output / "config.json"
