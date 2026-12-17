"""Extract visible dialogue from subtitle and lyric files, keeping times in milliseconds."""

import codecs
import re
from collections.abc import Sequence
from dataclasses import dataclass
from fnmatch import fnmatchcase
from html import unescape
from itertools import groupby
from pathlib import Path
from unicodedata import normalize

SUBTITLE_EXTENSIONS = frozenset({".srt", ".ass", ".lrc"})

LRC_OFFSET_RE = re.compile(r"^\[offset:\s*([+-]?\d+)\s*\]$", re.IGNORECASE)
LRC_TIMESTAMP_RE = re.compile(r"\[(\d+):(\d{1,2})(?:[.:](\d{1,3}))?\]")
LRC_INLINE_TIME_RE = re.compile(r"<\d+:\d{1,2}(?:[.:]\d{1,3})?>")
BOM_ENCODINGS = (
    (codecs.BOM_UTF8, "utf-8-sig"),
    (codecs.BOM_UTF32_LE, "utf-32"),
    (codecs.BOM_UTF32_BE, "utf-32"),
    (codecs.BOM_UTF16_LE, "utf-16"),
    (codecs.BOM_UTF16_BE, "utf-16"),
)


@dataclass(frozen=True)
class Cue:
    text: str
    start: int
    end: int | None


def decode_subtitles(path: Path, encoding: str | None = None) -> str:
    data = path.read_bytes()
    if encoding is not None and encoding.lower() != "auto":
        try:
            return data.decode(encoding).removeprefix("\ufeff")
        except (UnicodeDecodeError, LookupError) as exc:
            raise ValueError(
                f"{path}: cannot read subtitles using {encoding}: {exc}"
            ) from exc

    for bom, bom_encoding in BOM_ENCODINGS:
        if data.startswith(bom):
            try:
                return data.decode(bom_encoding)
            except UnicodeDecodeError as exc:
                raise ValueError(
                    f"{path}: cannot read subtitles using {bom_encoding}: {exc}"
                ) from exc

    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass

    from charset_normalizer import from_bytes

    best = from_bytes(data).best()
    if best is None:
        raise ValueError(f"{path}: cannot detect subtitle encoding")
    if best.encoding in {"gb2312", "gbk", "gb_2312"}:
        try:
            return data.decode("gb18030")
        except UnicodeDecodeError:
            pass
    return str(best)


def parse_lrc(content: str) -> list[Cue]:
    offset = 0
    events: list[tuple[int, str]] = []
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if offset_match := LRC_OFFSET_RE.match(line):
            offset = int(offset_match.group(1))
            continue

        timestamps: list[int] = []
        position = 0
        while match := LRC_TIMESTAMP_RE.match(line, position):
            minutes = int(match.group(1))
            seconds = int(match.group(2))
            if seconds >= 60:
                timestamps.clear()
                break
            fraction = match.group(3) or ""
            milliseconds = int(fraction.ljust(3, "0"))
            timestamps.append((minutes * 60 + seconds) * 1000 + milliseconds)
            position = match.end()
        if not timestamps:
            continue

        body = LRC_INLINE_TIME_RE.sub("", line[position:]).strip()
        for timestamp in timestamps:
            events.append((timestamp, body))

    shifted = [(max(0, timestamp - offset), body) for timestamp, body in events]
    shifted.sort(key=lambda item: item[0])

    grouped: list[tuple[int, str]] = []
    for timestamp, items in groupby(shifted, key=lambda item: item[0]):
        parts = list(dict.fromkeys(body for _, body in items if body))
        grouped.append((timestamp, " ".join(parts)))

    cues: list[Cue] = []
    for index, (start, text) in enumerate(grouped):
        if not text:
            continue
        end = grouped[index + 1][0] if index + 1 < len(grouped) else None
        cues.append(Cue(text, start, end))
    return cues


def _normalize_style(style: str) -> str:
    return normalize("NFC", style.strip()).casefold()


def _matches_style_filters(
    style: str,
    include_patterns: Sequence[str],
    exclude_patterns: Sequence[str],
) -> bool:
    folded = _normalize_style(style)
    if include_patterns and not any(
        fnmatchcase(folded, pattern) for pattern in include_patterns
    ):
        return False
    if exclude_patterns and any(
        fnmatchcase(folded, pattern) for pattern in exclude_patterns
    ):
        return False
    return True


@dataclass(frozen=True)
class StyleSummary:
    style: str
    cue_count: int
    file_count: int
    sample: str


def _parse_ssa(path: Path, content: str, format_name: str):
    import pysubs2

    try:
        return pysubs2.SSAFile.from_string(content, format_=format_name)
    except (ValueError, pysubs2.Pysubs2Error) as exc:
        raise ValueError(
            f"{path}: cannot parse {format_name.upper()} subtitles: {exc}"
        ) from exc


def _extract_event_text(plaintext: str, *, unescape_html: bool) -> str:
    text = unescape(plaintext) if unescape_html else plaintext
    return " ".join(line.strip() for line in text.splitlines() if line.strip())


def inspect_ass_styles(
    paths: Sequence[Path], encoding: str | None = None
) -> list[StyleSummary]:
    """Summarize ASS dialogue styles across one or more .ass files."""
    counts: dict[str, int] = {}
    file_counts: dict[str, int] = {}
    samples: dict[str, str] = {}

    for path in paths:
        if path.suffix.lower() != ".ass":
            raise ValueError(f"{path}: expected an .ass subtitle file")
        content = decode_subtitles(path, encoding)
        subtitles = _parse_ssa(path, content, "ass")
        seen_in_file: set[str] = set()
        for event in subtitles.get_text_events():
            text = _extract_event_text(event.plaintext, unescape_html=False)
            if not text:
                continue
            style = event.style.strip()
            counts[style] = counts.get(style, 0) + 1
            seen_in_file.add(style)
            samples.setdefault(style, text)
        for style in seen_in_file:
            file_counts[style] = file_counts.get(style, 0) + 1

    return [
        StyleSummary(
            style=style,
            cue_count=counts[style],
            file_count=file_counts[style],
            sample=samples[style],
        )
        for style in sorted(counts, key=lambda name: (-counts[name], name.casefold()))
    ]


def extract_subtitle_text(path: Path, encoding: str | None = None) -> str:
    """Return visible dialogue/lyric text using the normal subtitle decoder."""
    suffix = path.suffix.lower()
    if suffix not in SUBTITLE_EXTENSIONS:
        raise ValueError(f"{path}: expected an .srt, .ass or .lrc subtitle file")
    format_name = suffix.lstrip(".")

    content = decode_subtitles(path, encoding)
    if format_name == "lrc":
        return "\n".join(cue.text for cue in parse_lrc(content))

    subtitles = _parse_ssa(path, content, format_name)
    texts: list[str] = []
    for event in subtitles.get_text_events():
        text = _extract_event_text(
            event.plaintext, unescape_html=(format_name == "srt")
        )
        if text:
            texts.append(text)
    return "\n".join(texts)


def read_cues(
    path: Path,
    encoding: str | None = None,
    *,
    include_styles: Sequence[str] | None = None,
    exclude_styles: Sequence[str] | None = None,
) -> list[Cue]:
    suffix = path.suffix.lower()
    if suffix not in SUBTITLE_EXTENSIONS:
        raise ValueError(f"{path}: expected an .srt, .ass or .lrc subtitle file")
    format_name = suffix.lstrip(".")

    content = decode_subtitles(path, encoding)
    available_styles: list[str] = []
    if format_name == "lrc":
        cues = parse_lrc(content)
    else:
        subtitles = _parse_ssa(path, content, format_name)
        include_patterns = [
            _normalize_style(pattern) for pattern in include_styles or ()
        ]
        exclude_patterns = [
            _normalize_style(pattern) for pattern in exclude_styles or ()
        ]
        cues = []
        seen_styles: dict[str, None] = {}
        for event in subtitles.get_text_events():
            text = _extract_event_text(
                event.plaintext, unescape_html=(format_name == "srt")
            )
            if not text:
                continue
            if format_name == "ass":
                style = event.style.strip()
                if style:
                    seen_styles.setdefault(style, None)
                if not _matches_style_filters(
                    style, include_patterns, exclude_patterns
                ):
                    continue
            cues.append(Cue(text, event.start, event.end))
        available_styles = list(seen_styles)

    if not cues:
        if (
            format_name == "ass"
            and available_styles
            and (include_styles or exclude_styles)
        ):
            styles = ", ".join(available_styles)
            raise ValueError(
                f"{path}: no subtitle dialogue matched style filters (available styles: {styles})"
            )
        raise ValueError(f"{path}: no subtitle dialogue found")
    return cues
