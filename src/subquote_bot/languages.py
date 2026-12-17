"""Language label detection and filtering for subtitle preprocessing."""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from subquote_bot.subtitles import extract_subtitle_text

logger = logging.getLogger(__name__)

LanguageDetection = Literal["auto", "filename", "content"]
LANGUAGE_DETECTION_MODES: tuple[LanguageDetection, ...] = (
    "auto",
    "filename",
    "content",
)
MIN_CONTENT_LETTERS = 4
MIN_SCRIPT_RATIO = 0.15

_ALIAS_GROUPS: dict[str, tuple[str, ...]] = {
    "zh-hans": (
        "chs",
        "sc",
        "zhs",
        "zh-hans",
        "zh_hans",
        "zh-cn",
        "zh_cn",
        "zh-sg",
        "zh_sg",
        "gb",
        "gb2312",
        "cn",
    ),
    "zh-hant": (
        "cht",
        "tc",
        "zht",
        "zh-hant",
        "zh_hant",
        "zh-tw",
        "zh_tw",
        "zh-hk",
        "zh_hk",
        "big5",
        "tw",
    ),
    "zh": ("zh", "chi", "zho"),
    "ja": ("ja", "jp", "jpn", "jap"),
    "ko": ("ko", "kor", "kr"),
    "en": ("en", "eng", "en-us", "en_us", "en-gb", "en_gb"),
    "fr": ("fr", "fra", "fre"),
    "de": ("de", "deu", "ger"),
    "es": ("es", "spa"),
    "ru": ("ru", "rus"),
    "ar": ("ar", "ara"),
    "pt": ("pt", "por"),
    "it": ("it", "ita"),
}

_LANGUAGE_ALIASES: dict[str, tuple[str, ...]] = {}
for _canonical, _aliases in _ALIAS_GROUPS.items():
    for _alias in _aliases:
        _LANGUAGE_ALIASES[_alias] = (_canonical,)
# Compound tags without separators; tags with & or _ are matched token by token.
_LANGUAGE_ALIASES.update(
    {
        "jpsc": ("ja", "zh-hans"),
        "scjp": ("ja", "zh-hans"),
        "jptc": ("ja", "zh-hant"),
        "tcjp": ("ja", "zh-hant"),
    }
)

_LANGUAGE_ALIAS_RE = re.compile(
    r"(?<![a-z0-9])(?:"
    + "|".join(
        re.escape(alias) for alias in sorted(_LANGUAGE_ALIASES, key=len, reverse=True)
    )
    + r")(?![a-z0-9])"
)


def extract_language_labels(text: str) -> set[str]:
    """Extract canonical language labels from separated filename/path tokens."""
    normalized = unicodedata.normalize("NFC", text).casefold()
    languages: set[str] = set()
    for match in _LANGUAGE_ALIAS_RE.finditer(normalized):
        languages.update(_LANGUAGE_ALIASES[match.group(0)])
    return languages


def detect_path_languages(
    path: Path, *, directory_names: Sequence[str] | None = None
) -> set[str]:
    """Detect language labels from the filename stem and directory names."""
    directories = (
        tuple(directory_names) if directory_names is not None else path.parent.parts
    )
    languages: set[str] = set()
    for name in (*directories, path.stem):
        languages.update(extract_language_labels(name))
    return languages


def _classify_letter(character: str) -> str:
    code = ord(character)
    if (
        0x3040 <= code <= 0x309F
        or 0x30A0 <= code <= 0x30FF
        or 0x31F0 <= code <= 0x31FF
        or 0xFF66 <= code <= 0xFF9F
    ):
        return "kana"
    if (
        0x3400 <= code <= 0x4DBF
        or 0x4E00 <= code <= 0x9FFF
        or 0xF900 <= code <= 0xFAFF
        or 0x20000 <= code <= 0x2FA1F
    ):
        return "han"
    if 0x1100 <= code <= 0x11FF or 0x3130 <= code <= 0x318F or 0xAC00 <= code <= 0xD7AF:
        return "hangul"
    name = unicodedata.name(character, "")
    if "LATIN" in name:
        return "latin"
    if "CYRILLIC" in name:
        return "cyrillic"
    if "ARABIC" in name:
        return "arabic"
    return "other"


def detect_text_languages(text: str) -> set[str]:
    """Heuristically detect language families from decoded subtitle text."""
    normalized = unicodedata.normalize("NFC", text)
    counts = {
        "kana": 0,
        "han": 0,
        "hangul": 0,
        "latin": 0,
        "cyrillic": 0,
        "arabic": 0,
        "other": 0,
    }
    total = 0
    for character in normalized:
        if not unicodedata.category(character).startswith("L"):
            continue
        total += 1
        counts[_classify_letter(character)] += 1
    if total < MIN_CONTENT_LETTERS:
        return set()

    languages: set[str] = set()
    cjk = counts["han"] + counts["kana"]
    if cjk / total >= MIN_SCRIPT_RATIO:
        if counts["kana"] and (counts["kana"] / cjk >= 0.05 or counts["kana"] >= 3):
            languages.add("ja")
        elif counts["han"]:
            # Content detection cannot reliably distinguish simplified and
            # traditional Chinese, so only the generic "zh" label is returned.
            languages.add("zh")
        else:
            languages.add("ja")
    if counts["hangul"] / total >= MIN_SCRIPT_RATIO:
        languages.add("ko")
    if counts["latin"] / total >= MIN_SCRIPT_RATIO:
        languages.add("en")
    if counts["cyrillic"] / total >= MIN_SCRIPT_RATIO:
        languages.add("ru")
    if counts["arabic"] / total >= MIN_SCRIPT_RATIO:
        languages.add("ar")
    return languages


def detect_subtitle_content_languages(
    path: Path, encoding: str | None = None
) -> set[str]:
    """Detect language families from a subtitle/lyric file's visible text."""
    try:
        text = extract_subtitle_text(path, encoding=encoding)
    except (OSError, ValueError, UnicodeError) as exc:
        logger.warning("Cannot inspect %s for language detection: %s", path, exc)
        return set()
    return detect_text_languages(text)


def normalize_language_filters(values: Sequence[str] | None) -> list[str]:
    """Resolve aliases in language filter values to canonical language labels."""
    normalized: list[str] = []
    for value in values or ():
        key = unicodedata.normalize("NFC", value).strip().casefold()
        labels = _LANGUAGE_ALIASES.get(key)
        if labels is None:
            raise ValueError(f"Unknown language label: {value!r}")
        for label in labels:
            if label not in normalized:
                normalized.append(label)
    return normalized


def _matches_language(requested: str, detected: str) -> bool:
    if requested == detected:
        return True
    # Generic Chinese from content detection also satisfies explicit variant
    # filters, and a generic "zh" filter accepts simplified/traditional labels.
    if requested == "zh":
        return detected in {"zh-hans", "zh-hant"}
    if detected == "zh":
        return requested in {"zh-hans", "zh-hant"}
    return False


def _coerce_paths(value: Path | Sequence[Path]) -> list[Path]:
    return [value] if isinstance(value, Path) else list(value)


def _directory_hints(path: Path, inputs: Sequence[Path]) -> list[str]:
    resolved = path.resolve()
    hints: list[str] = []
    for raw_input in inputs:
        item = raw_input.expanduser()
        resolved_item = item.resolve()
        if resolved_item.is_dir() and resolved.is_relative_to(resolved_item):
            relative = resolved.relative_to(resolved_item)
            if resolved_item.name:
                hints.append(resolved_item.name)
            hints.extend(
                part for part in relative.parent.parts if part not in {"", "."}
            )
        elif resolved_item.is_file() and resolved == resolved_item:
            if resolved_item.parent.name:
                hints.append(resolved_item.parent.name)
    return list(dict.fromkeys(hints))


def detect_subtitle_languages(
    path: Path,
    *,
    language_detection: LanguageDetection = "auto",
    directory_names: Sequence[str] = (),
    subtitle_encoding: str | None = None,
) -> set[str]:
    """Detect languages using the configured filename/content strategy."""
    if language_detection not in LANGUAGE_DETECTION_MODES:
        raise ValueError("language_detection must be 'auto', 'filename', or 'content'")
    if language_detection == "filename":
        return detect_path_languages(path, directory_names=directory_names)
    if language_detection == "content":
        return detect_subtitle_content_languages(path, subtitle_encoding)
    labels = detect_path_languages(path, directory_names=directory_names)
    if labels:
        return labels
    return detect_subtitle_content_languages(path, subtitle_encoding)


def filter_subtitle_paths(
    subtitles: Sequence[Path],
    *,
    include_languages: Sequence[str] | None = None,
    exclude_languages: Sequence[str] | None = None,
    language_detection: LanguageDetection = "auto",
    subtitle_encoding: str | None = None,
    path_inputs: Path | Sequence[Path] | None = None,
) -> list[Path]:
    """Keep subtitle paths matching include/exclude language filters."""
    if language_detection not in LANGUAGE_DETECTION_MODES:
        raise ValueError("language_detection must be 'auto', 'filename', or 'content'")
    include = normalize_language_filters(include_languages)
    exclude = normalize_language_filters(exclude_languages)
    if not include and not exclude:
        return list(subtitles)

    inputs = _coerce_paths(path_inputs) if path_inputs is not None else []
    kept: list[Path] = []
    for path in subtitles:
        detected = detect_subtitle_languages(
            path,
            language_detection=language_detection,
            directory_names=_directory_hints(path, inputs),
            subtitle_encoding=subtitle_encoding,
        )
        if exclude and any(
            _matches_language(requested, language)
            for requested in exclude
            for language in detected
        ):
            continue
        if include and not any(
            _matches_language(requested, language)
            for requested in include
            for language in detected
        ):
            continue
        kept.append(path)
    return kept
