"""Glob-style path filtering for subtitle candidates in preprocessing."""

from __future__ import annotations

import re
from collections.abc import Sequence
from functools import lru_cache
from unicodedata import normalize


def _normalize(value: str) -> str:
    return normalize("NFC", value)


@lru_cache(maxsize=256)
def _compile_segment(pattern: str) -> re.Pattern[str]:
    parts: list[str] = []
    index = 0
    while index < len(pattern):
        character = pattern[index]
        if character == "*":
            while index + 1 < len(pattern) and pattern[index + 1] == "*":
                index += 1
            parts.append(".*")
        elif character == "?":
            parts.append(".")
        elif character == "[":
            end = index + 1
            if end < len(pattern) and pattern[end] in {"!", "^"}:
                end += 1
            if end < len(pattern) and pattern[end] == "]":
                end += 1
            while end < len(pattern) and pattern[end] != "]":
                end += 1
            if end >= len(pattern):
                parts.append(r"\[")
            else:
                body = pattern[index + 1 : end]
                negated = body.startswith(("!", "^"))
                if negated:
                    body = body[1:]
                body = body.replace("\\", "\\\\").replace("]", r"\]")
                negation = "^" if negated else ""
                parts.append(f"[{negation}{body}]")
                index = end
        else:
            parts.append(re.escape(character))
        index += 1
    return re.compile("".join(parts) + r"\Z")


def _match_segments(
    path_segments: tuple[str, ...], pattern_segments: tuple[str, ...]
) -> bool:
    @lru_cache(maxsize=None)
    def match(pattern_index: int, path_index: int) -> bool:
        if pattern_index == len(pattern_segments):
            return path_index == len(path_segments)
        segment = pattern_segments[pattern_index]
        if segment == "**":
            if match(pattern_index + 1, path_index):
                return True
            if path_index < len(path_segments):
                return match(pattern_index, path_index + 1)
            return False
        if path_index >= len(path_segments):
            return False
        if _compile_segment(segment).fullmatch(path_segments[path_index]) is None:
            return False
        return match(pattern_index + 1, path_index + 1)

    return match(0, 0)


def matches_path_pattern(relative_path: str, pattern: str) -> bool:
    """Match a POSIX relative path against a glob pattern.

    Patterns without ``/`` match the candidate basename; patterns containing
    ``/`` match the full relative path. ``**`` matches zero or more path
    segments, while ``*``, ``?``, and ``[...]`` operate within one segment.
    """
    normalized_path = _normalize(relative_path)
    normalized_pattern = _normalize(pattern)
    if "/" not in normalized_pattern:
        target = normalized_path.rsplit("/", 1)[-1]
    else:
        target = normalized_path
    return _match_segments(
        tuple(target.split("/")),
        tuple(normalized_pattern.split("/")),
    )


def is_subtitle_path_allowed(
    relative_path: str,
    *,
    include_patterns: Sequence[str] | None = None,
    exclude_patterns: Sequence[str] | None = None,
) -> bool:
    """Apply include/exclude path patterns with exclusion taking priority."""
    include = list(include_patterns or ())
    exclude = list(exclude_patterns or ())
    if exclude and any(
        matches_path_pattern(relative_path, pattern) for pattern in exclude
    ):
        return False
    if include and not any(
        matches_path_pattern(relative_path, pattern) for pattern in include
    ):
        return False
    return True
