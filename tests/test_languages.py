import unicodedata
from pathlib import Path

import pytest
from pydantic import ValidationError

from subquote_bot.languages import (
    detect_path_languages,
    detect_subtitle_content_languages,
    detect_subtitle_languages,
    detect_text_languages,
    filter_subtitle_paths,
    normalize_language_filters,
)
from subquote_bot.preprocess import ManifestSource, PreprocessManifest


def write_ass(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        f"Dialogue: 0,0:00:00.10,0:00:01.00,Default,,0,0,0,,{text}\n",
        encoding="utf-8",
    )
    return path


def write_srt(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"1\n00:00:00,200 --> 00:00:00,700\n{text}\n",
        encoding="utf-8",
    )
    return path


def write_lrc(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"[00:00.20]{text}\n[00:01.00]\n", encoding="utf-8")
    return path


def test_manifest_language_fields_and_defaults():
    manifest = PreprocessManifest.model_validate({"sources": [{"subtitles": "subs"}]})
    assert manifest.include_languages == []
    assert manifest.exclude_languages == []
    assert manifest.language_detection == "auto"
    source = manifest.sources[0]
    assert source.include_languages is None
    assert source.exclude_languages is None
    assert source.language_detection is None

    source_model = ManifestSource.model_validate({"subtitles": "subs"})
    assert source_model.include_languages is None
    assert source_model.exclude_languages is None
    assert source_model.language_detection is None


def test_manifest_language_fields_parse_and_source_empty_list_override():
    manifest = PreprocessManifest.model_validate(
        {
            "include_languages": ["chs", "ja"],
            "exclude_languages": ["cht"],
            "language_detection": "content",
            "sources": [
                {"subtitles": "subs/a"},
                {
                    "subtitles": "subs/b",
                    "include_languages": [],
                    "exclude_languages": [],
                    "language_detection": "filename",
                },
            ],
        }
    )
    assert manifest.include_languages == ["chs", "ja"]
    assert manifest.exclude_languages == ["cht"]
    assert manifest.language_detection == "content"
    assert manifest.sources[0].include_languages is None
    assert manifest.sources[0].exclude_languages is None
    assert manifest.sources[0].language_detection is None
    assert manifest.sources[1].include_languages == []
    assert manifest.sources[1].exclude_languages == []
    assert manifest.sources[1].language_detection == "filename"


@pytest.mark.parametrize(
    "payload",
    [
        {
            "language_detection": "magic",
            "sources": [{"subtitles": "subs"}],
        },
        {
            "language_detection": [],
            "sources": [{"subtitles": "subs"}],
        },
        {
            "language_detection": "AUTO",
            "sources": [{"subtitles": "subs"}],
        },
        {
            "include_languages": [123],
            "sources": [{"subtitles": "subs"}],
        },
        {
            "include_languages": ["   "],
            "sources": [{"subtitles": "subs"}],
        },
        {
            "exclude_languages": [None],
            "sources": [{"subtitles": "subs"}],
        },
        {
            "language_filters": [],
            "sources": [{"subtitles": "subs"}],
        },
        {
            "sources": [{"subtitles": "subs", "language_detection": "bad"}],
        },
        {
            "sources": [{"subtitles": "subs", "language_detection": []}],
        },
        {
            "sources": [{"subtitles": "subs", "include_languages": [123]}],
        },
        {
            "sources": [{"subtitles": "subs", "language_filters": []}],
        },
    ],
)
def test_manifest_language_fields_reject_invalid_payloads(payload):
    with pytest.raises(ValidationError):
        PreprocessManifest.model_validate(payload)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Show.E01.chs.ass", {"zh-hans"}),
        ("Show.E01.cht.ass", {"zh-hant"}),
        ("Show.E01.sc.ass", {"zh-hans"}),
        ("Show.E01.tc.ass", {"zh-hant"}),
        ("Show.E01.zhs.ass", {"zh-hans"}),
        ("Show.E01.zht.ass", {"zh-hant"}),
        ("Show.E01.zh-Hans.ass", {"zh-hans"}),
        ("Show.E01.zh-Hant.ass", {"zh-hant"}),
        ("Show.E01.zh_cn.ass", {"zh-hans"}),
        ("Show.E01.zh-tw.ass", {"zh-hant"}),
        ("Show.E01.gb.ass", {"zh-hans"}),
        ("Show.E01.big5.ass", {"zh-hant"}),
        ("Show.E01.jpn.lrc", {"ja"}),
        ("Show.E01.jap.ass", {"ja"}),
        ("Show.E01.jp.ass", {"ja"}),
        ("Show.E01.eng.ass", {"en"}),
        ("Show.E01.en-US.ass", {"en"}),
        ("Show.E01.chs&jap.ass", {"zh-hans", "ja"}),
        ("Show.E01.chs_cht.ass", {"zh-hans", "zh-hant"}),
        ("Show.E01.jpsc.ass", {"zh-hans", "ja"}),
        ("Show.E01.jptc.ass", {"zh-hant", "ja"}),
        ("Show.E01.chi.2.ass", {"zh"}),
        ("name-chs.ass", {"zh-hans"}),
        ("chs_annotated.ass", {"zh-hans"}),
        ("chs_uncropped.ass", {"zh-hans"}),
        ("chs_min_caption.ass", {"zh-hans"}),
        ("Show.E01.CHS.ass", {"zh-hans"}),
        ("Show E01 [CHT].ass", {"zh-hant"}),
        ("Show.E01.zh-HANS.ass", {"zh-hans"}),
        ("Show.E01.ass", set()),
        ("Englishman.E01.ass", set()),
        ("Mischief.E01.ass", set()),
        ("Classroom.E01.ass", set()),
        ("SciFi.E01.ass", set()),
    ],
)
def test_language_labels_from_filenames(name: str, expected: set[str]):
    assert detect_path_languages(Path(name)) == expected


def test_language_labels_unicode_nfc_and_casefold():
    composed = unicodedata.normalize("NFC", "Café.E01.CHS.ass")
    decomposed = unicodedata.normalize("NFD", "Café.E01.CHS.ass")
    assert composed != decomposed
    assert detect_path_languages(Path(composed)) == {"zh-hans"}
    assert detect_path_languages(Path(decomposed)) == {"zh-hans"}


@pytest.mark.parametrize(
    ("directory", "expected"),
    [
        ("chs", {"zh-hans"}),
        ("cht", {"zh-hant"}),
        ("CHS", {"zh-hans"}),
        ("CHT", {"zh-hant"}),
        ("BD_chs", {"zh-hans"}),
        ("TV_cht", {"zh-hant"}),
        ("season1", set()),
    ],
)
def test_language_labels_from_parent_directories(directory: str, expected: set[str]):
    path = Path("/media") / directory / "episode.ass"
    assert detect_path_languages(path) == expected


def test_normalize_language_filters_aliases():
    assert normalize_language_filters(["chs", "SC", "zh-Hans", "zhs"]) == ["zh-hans"]
    assert normalize_language_filters(["cht", "big5", "zh_tw"]) == ["zh-hant"]
    assert normalize_language_filters(["jpn", "JAP"]) == ["ja"]
    assert normalize_language_filters(["eng"]) == ["en"]
    assert normalize_language_filters(["jpsc"]) == ["ja", "zh-hans"]
    assert normalize_language_filters(None) == []
    with pytest.raises(ValueError, match="Unknown language label"):
        normalize_language_filters(["klingon"])


def test_filter_language_include_exclude_semantics(tmp_path: Path):
    root = tmp_path / "subs"
    chs = write_ass(root / "Show.E01.chs.ass", "English dialogue line")
    cht = write_ass(root / "Show.E02.cht.ass", "English dialogue line")
    jpsc = write_ass(root / "Show.E03.jpsc.ass", "English dialogue line")
    plain = write_ass(root / "Show.E04.ass", "English dialogue line")
    paths = [chs, cht, jpsc, plain]

    assert filter_subtitle_paths(paths, path_inputs=root) == paths
    assert filter_subtitle_paths(
        paths, include_languages=["chs"], path_inputs=root
    ) == [chs, jpsc]
    assert filter_subtitle_paths(paths, include_languages=["ja"], path_inputs=root) == [
        jpsc
    ]
    assert filter_subtitle_paths(
        paths, include_languages=["zh-Hans"], path_inputs=root
    ) == [chs, jpsc]
    assert filter_subtitle_paths(paths, include_languages=["zh"], path_inputs=root) == [
        chs,
        cht,
        jpsc,
    ]
    assert filter_subtitle_paths(paths, exclude_languages=["ja"], path_inputs=root) == [
        chs,
        cht,
        plain,
    ]
    assert filter_subtitle_paths(
        paths, exclude_languages=["cht"], path_inputs=root
    ) == [chs, jpsc, plain]
    assert filter_subtitle_paths(paths, exclude_languages=["zh"], path_inputs=root) == [
        plain
    ]
    assert (
        filter_subtitle_paths(
            paths,
            include_languages=["chs"],
            exclude_languages=["chs"],
            path_inputs=root,
        )
        == []
    )
    assert (
        filter_subtitle_paths([plain], include_languages=["chs"], path_inputs=root)
        == []
    )
    assert filter_subtitle_paths(
        [plain], exclude_languages=["chs"], path_inputs=root
    ) == [plain]


def test_language_filter_detection_strategies(tmp_path: Path):
    tagged = write_srt(
        tmp_path / "Show.chs.srt",
        "The quick brown fox jumps over the lazy dog.",
    )
    unlabeled = write_srt(
        tmp_path / "Show.srt",
        "等雨停了我们就出发，窗外又下雨了，风把夏天吹回来了。",
    )
    plain_english = write_srt(
        tmp_path / "Other.srt",
        "The quick brown fox jumps over the lazy dog.",
    )

    assert detect_subtitle_languages(tagged, language_detection="filename") == {
        "zh-hans"
    }
    assert detect_subtitle_languages(tagged, language_detection="content") == {"en"}
    assert detect_subtitle_languages(tagged, language_detection="auto") == {"zh-hans"}

    assert detect_subtitle_languages(unlabeled, language_detection="filename") == set()
    assert detect_subtitle_languages(unlabeled, language_detection="content") == {"zh"}
    assert detect_subtitle_languages(unlabeled, language_detection="auto") == {"zh"}

    assert (
        filter_subtitle_paths(
            [tagged, unlabeled, plain_english],
            include_languages=["en"],
            language_detection="filename",
            path_inputs=tmp_path,
        )
        == []
    )
    assert filter_subtitle_paths(
        [tagged, unlabeled, plain_english],
        include_languages=["en"],
        language_detection="content",
        path_inputs=tmp_path,
    ) == [tagged, plain_english]
    assert filter_subtitle_paths(
        [tagged, unlabeled, plain_english],
        include_languages=["en"],
        language_detection="auto",
        path_inputs=tmp_path,
    ) == [plain_english]
    assert filter_subtitle_paths(
        [unlabeled],
        include_languages=["zh-Hans"],
        language_detection="auto",
        path_inputs=tmp_path,
    ) == [unlabeled]

    with pytest.raises(ValueError, match="language_detection"):
        detect_subtitle_languages(
            tagged,
            language_detection="magic",  # type: ignore[arg-type]
        )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "等雨停了我们就出发，窗外又下雨了，风把夏天吹回来了。",
            {"zh"},
        ),
        (
            "おはようございます、今日はいい天気ですね、散歩しましょう。",
            {"ja"},
        ),
        (
            "안녕하세요, 오늘 날씨가 정말 좋네요. 산책을 해요.",
            {"ko"},
        ),
        (
            "The quick brown fox jumps over the lazy dog.",
            {"en"},
        ),
        (
            "Hello world. 你好，今天天气很好，我们出去散步吧。",
            {"zh", "en"},
        ),
        (
            "Hello world. おはようございます、今日はいい天気ですね。",
            {"ja", "en"},
        ),
        (
            "Привет, мир! Сегодня хорошая погода.",
            {"ru"},
        ),
        (
            "مرحباً بالعالم، كيف حالك اليوم؟",
            {"ar"},
        ),
        (
            "日本語字幕検定試験合格発表",
            {"zh"},
        ),
        ("hi", set()),
        ("", set()),
        ("，。！？ 12345 ...", set()),
    ],
)
def test_detect_text_languages(text: str, expected: set[str]):
    assert detect_text_languages(text) == expected


def test_detect_subtitle_content_languages_formats_and_determinism(
    tmp_path: Path,
):
    srt = write_srt(
        tmp_path / "chinese.srt",
        "等雨停了我们就出发，窗外又下雨了，风把夏天吹回来了。",
    )
    ass = write_ass(
        tmp_path / "japanese.ass",
        r"{\an8}{\i1}おはようございます、今日はいい天気ですね。{\i0}",
    )
    lrc = write_lrc(
        tmp_path / "english.lrc",
        "The quick brown fox jumps over the lazy dog.",
    )
    assert detect_subtitle_content_languages(srt) == {"zh"}
    assert detect_subtitle_content_languages(ass) == {"ja"}
    assert detect_subtitle_content_languages(lrc) == {"en"}
    assert detect_subtitle_content_languages(srt) == detect_subtitle_content_languages(
        srt
    )

    empty = tmp_path / "empty.srt"
    empty.write_text("", encoding="utf-8")
    assert detect_subtitle_content_languages(empty) == set()

    # Encoding is irrelevant: GBK/Big5 text both decode to generic Chinese.
    gbk = tmp_path / "gbk.srt"
    gbk.write_bytes(
        "1\n00:00:00,200 --> 00:00:00,700\n等雨停了我们就出发，窗外又下雨了。\n".encode(
            "gbk"
        )
    )
    big5 = tmp_path / "big5.srt"
    big5.write_bytes(
        "1\n00:00:00,200 --> 00:00:00,700\n繁體中文字幕測試內容，請確保正常解析。\n".encode(
            "big5"
        )
    )
    assert detect_subtitle_content_languages(gbk) == {"zh"}
    assert detect_subtitle_content_languages(big5) == {"zh"}
