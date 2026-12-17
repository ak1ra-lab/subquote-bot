import unicodedata

import pytest
from pydantic import ValidationError

from subquote_bot.path_filters import (
    is_subtitle_path_allowed,
    matches_path_pattern,
)
from subquote_bot.preprocess import ManifestSource, PreprocessManifest


def test_manifest_path_fields_and_defaults():
    manifest = PreprocessManifest.model_validate({"sources": [{"subtitles": "subs"}]})
    assert manifest.include_paths == []
    assert manifest.exclude_paths == []
    assert manifest.sources[0].include_paths is None
    assert manifest.sources[0].exclude_paths is None

    source_model = ManifestSource.model_validate({"subtitles": "subs"})
    assert source_model.include_paths is None
    assert source_model.exclude_paths is None


def test_manifest_path_fields_parse_and_source_empty_override():
    manifest = PreprocessManifest.model_validate(
        {
            "include_paths": ["Season*/*", "*.chs.ass"],
            "exclude_paths": ["Preview*/**", "Bonus/*"],
            "sources": [
                {"subtitles": "subs/a"},
                {
                    "subtitles": "subs/b",
                    "include_paths": [],
                    "exclude_paths": [],
                },
            ],
        }
    )
    assert manifest.include_paths == ["Season*/*", "*.chs.ass"]
    assert manifest.exclude_paths == ["Preview*/**", "Bonus/*"]
    assert manifest.sources[0].include_paths is None
    assert manifest.sources[0].exclude_paths is None
    assert manifest.sources[1].include_paths == []
    assert manifest.sources[1].exclude_paths == []


@pytest.mark.parametrize(
    "payload",
    [
        {"include_paths": [123], "sources": [{"subtitles": "subs"}]},
        {"include_paths": ["   "], "sources": [{"subtitles": "subs"}]},
        {"exclude_paths": [None], "sources": [{"subtitles": "subs"}]},
        {"include_paths": "Preview/*", "sources": [{"subtitles": "subs"}]},
        {"path_filters": [], "sources": [{"subtitles": "subs"}]},
        {"sources": [{"subtitles": "subs", "include_paths": [123]}]},
        {"sources": [{"subtitles": "subs", "exclude_paths": ["  "]}]},
        {"sources": [{"subtitles": "subs", "exclude_paths": None, "extra": 1}]},
    ],
)
def test_manifest_path_fields_reject_invalid_payloads(payload):
    with pytest.raises(ValidationError):
        PreprocessManifest.model_validate(payload)


@pytest.mark.parametrize(
    ("relative_path", "pattern", "expected"),
    [
        # Root files and basename patterns.
        ("ep01.chs.ass", "ep*.ass", True),
        ("ep01.chs.ass", "*.chs.ass", True),
        ("ep01.chs.ass", "ep01.cht.ass", False),
        ("ep01.chs.ass", "ep0?.chs.ass", True),
        ("ep0.ass", "ep0?.ass", False),
        ("ep01.chs.ass", "ep0[1-3].chs.ass", True),
        ("ep04.chs.ass", "ep0[1-3].chs.ass", False),
        ("ep0a.ass", "ep0[abc].ass", True),
        ("ep0d.ass", "ep0[!abc].ass", True),
        ("ep0a.ass", "ep0[!abc].ass", False),
        # Single-level directory patterns.
        ("Web Preview/ep01.chs.ass", "Web Preview/*", True),
        ("Web Preview/sub/ep01.chs.ass", "Web Preview/*", False),
        ("Bonus/extra.chs.ass", "Bonus/*", True),
        ("Bonus/sub/extra.chs.ass", "Bonus/*", False),
        ("Preview 23.976/ep02.chs.ass", "Preview 23.976/*", True),
        # Globstar patterns.
        ("Preview 23.976/ep02.chs.ass", "Preview*/**", True),
        ("Preview 29.970/X/ep02.chs.ass", "Preview*/**", True),
        ("ep01.chs.ass", "Preview*/**", False),
        ("Bonus/a.ass", "**/Bonus/**", True),
        ("X/Bonus/a.ass", "**/Bonus/**", True),
        ("X/Y/Bonus/z/a.ass", "**/Bonus/**", True),
        ("X/BonusExtra/a.ass", "**/Bonus/**", False),
        ("Bonus/a.ass", "Bonus/**", True),
        ("Bonus/sub/a.ass", "Bonus/**", True),
        ("A/B.ass", "A/**/B.ass", True),
        ("A/x/y/B.ass", "A/**/B.ass", True),
        ("a.ass", "**/*.ass", True),
        ("X/a.ass", "**/*.ass", True),
        # Patterns without slash match basename in any subdirectory.
        ("Season/op.lrc", "*.lrc", True),
        ("Season/sub/op.lrc", "*.lrc", True),
        ("Season/Preview.ass", "*Preview*", True),
        ("Preview/other.ass", "*Preview*", False),
        ("Season/op.lrc", "Season/*.lrc", True),
        ("Season/sub/op.lrc", "Season/*.lrc", False),
        # Case-sensitive and NFC-normalized matching.
        ("Preview/ep.ass", "Preview/*", True),
        ("Preview/ep.ass", "preview/*", False),
        ("Preview/ep.ass", "PREVIEW/*", False),
        (
            unicodedata.normalize("NFD", "Café/ep.ass"),
            unicodedata.normalize("NFC", "Café/*"),
            True,
        ),
        (
            unicodedata.normalize("NFC", "Café/ep.ass"),
            unicodedata.normalize("NFD", "Café/*"),
            True,
        ),
        (
            unicodedata.normalize("NFD", "Café.ass"),
            unicodedata.normalize("NFC", "Café.*"),
            True,
        ),
        # POSIX separator and literal handling.
        ("Web Preview/ep01.ass", "Web Preview/ep01.ass", True),
        ("Web Preview/ep01.ass", "Web\\ Preview/ep01.ass", False),
    ],
)
def test_matches_path_pattern(relative_path: str, pattern: str, expected: bool):
    assert matches_path_pattern(relative_path, pattern) is expected


def test_filter_path_include_exclude_priority_and_empty_config():
    path = "Preview/ep01.chs.ass"
    assert is_subtitle_path_allowed(path) is True
    assert is_subtitle_path_allowed(path, include_patterns=[]) is True
    assert is_subtitle_path_allowed(path, exclude_patterns=[]) is True
    assert is_subtitle_path_allowed(path, include_patterns=["Preview/*"]) is True
    assert is_subtitle_path_allowed(path, include_patterns=["Bonus/*"]) is False
    assert is_subtitle_path_allowed(path, exclude_patterns=["Preview/*"]) is False
    assert is_subtitle_path_allowed(path, exclude_patterns=["Bonus/*"]) is True
    assert (
        is_subtitle_path_allowed(
            path,
            include_patterns=["*.ass"],
            exclude_patterns=["Preview/*"],
        )
        is False
    )
    assert (
        is_subtitle_path_allowed(
            path,
            include_patterns=["*.ass"],
            exclude_patterns=["Bonus/*"],
        )
        is True
    )
