from pathlib import Path

import pytest

from subquote_bot.bot import Catalog
from subquote_bot.cli import main
from subquote_bot.config import Quote, load_catalog
from subquote_bot.subtitles import Cue, StyleSummary, inspect_ass_styles, read_cues

SRT = """1
00:00:00,200 --> 00:00:00,700
<i>Café</i> &amp;
Straße

2
00:00:01,100 --> 00:00:01,900
ようこそ 🌍
"""

ASS = r"""[Script Info]
ScriptType: v4.00+
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Comment: 0,0:00:00.00,0:00:01.00,Default,,0,0,0,,ignore
Dialogue: 0,0:00:00.00,0:00:01.00,Default,,0,0,0,,{\p1}m 0 0 l 20 20
Dialogue: 0,0:00:00.00,0:00:01.00,Default,,0,0,0,,{\i1}{\i0}
Dialogue: 0,0:00:00.20,0:00:00.70,Default,,0,0,0,,{\an8}Привет,\Nмир!
Dialogue: 0,0:00:01.10,0:00:01.90,Default,,0,0,0,,ようこそ 🌍
"""

LRC = """[ti:Test Song]
[ar:Singer]
[00:00.20][00:01.40]Chorus line
[00:00.70]<00:00.70>日本語の<00:00.90>歌詞
[00:00.70]中文翻译
[00:01.20]
"""


def test_multiple_subtitles_and_unicode_search(tmp_path: Path, monkeypatch, capsys):
    srt = tmp_path / "one.SRT"
    ass = tmp_path / "two.ass"
    lrc = tmp_path / "three.lrc"
    srt.write_text(SRT, encoding="utf-8-sig")
    ass.write_text(ASS, encoding="utf-8")
    lrc.write_text(LRC, encoding="utf-8")
    assert read_cues(ass) == [
        Cue("Привет, мир!", 200, 700),
        Cue("ようこそ 🌍", 1100, 1900),
    ]
    assert read_cues(lrc) == [
        Cue("Chorus line", 200, 700),
        Cue("日本語の歌詞 中文翻译", 700, 1200),
        Cue("Chorus line", 1400, None),
    ]
    config_file = tmp_path / "config.toml"
    config_file.write_text(
        'subtitles = ["one.SRT", "two.ass", "three.lrc"]\n', encoding="utf-8"
    )
    config = load_catalog(config_path=config_file)
    assert config.quotes == (
        Quote("Café & Straße"),
        Quote("ようこそ 🌍"),
        Quote("Привет, мир!"),
        Quote("Chorus line"),
        Quote("日本語の歌詞 中文翻译"),
    )
    catalog = Catalog(config, {})
    for query, expected in [
        ("CAFE\u0301 STRASSE", "Café &amp; Straße"),
        ("ПРИВЕТ", "Привет, мир!"),
        ("🌍", "ようこそ 🌍"),
        ("中文翻译", "日本語の歌詞 中文翻译"),
    ]:
        results, _ = catalog.search(query)
        assert len(results) == 1
        assert results[0].to_dict()["input_message_content"]["message_text"] == expected

    service_file = tmp_path / "bots.toml"
    service_file.write_text(
        '[bots.test]\ncatalog = "config.toml"\ntoken_env = "MISSING_TOKEN"\n',
        encoding="utf-8",
    )
    main(["--config", str(service_file), "--check"])
    assert "test: Quotes: 5, audio: 0" in capsys.readouterr().out


def test_lrc_offset_and_fractional_formats(tmp_path: Path):
    lrc = tmp_path / "offset.lrc"
    lrc.write_text(
        "[offset:+200]\n"
        "[00:00.10]Too early clamps to zero\n"
        "[00:01]Whole seconds\n"
        "[00:02.345]Milliseconds\n",
        encoding="utf-8",
    )
    assert read_cues(lrc) == [
        Cue("Too early clamps to zero", 0, 800),
        Cue("Whole seconds", 800, 2145),
        Cue("Milliseconds", 2145, None),
    ]


@pytest.mark.parametrize(
    ("encoding", "sample"),
    [
        (
            "gb18030",
            "等雨停了我们就出发，窗外又下雨了，风把夏天吹回来了。",
        ),
        (
            "big5",
            "繁體中文字幕測試內容，請確保自動偵測編碼可以正常解析。",
        ),
        (
            "shift_jis",
            "おはようございます、今日はいい天気ですね、散歩しましょう。",
        ),
        (
            "utf-16",
            "UTF-16 字幕 with BOM",
        ),
    ],
)
def test_auto_detect_encoding(tmp_path: Path, encoding: str, sample: str):
    subtitle = tmp_path / "episode.srt"
    subtitle.write_text(
        f"1\n00:00:00,200 --> 00:00:01,500\n{sample}\n",
        encoding=encoding,
    )
    assert read_cues(subtitle) == [Cue(sample, 200, 1500)]


def test_explicit_encoding_strips_utf8_bom(tmp_path: Path):
    srt = tmp_path / "episode.srt"
    srt.write_text("1\n00:00:00,200 --> 00:00:00,700\nHello\n", encoding="utf-8-sig")
    lrc = tmp_path / "song.lrc"
    lrc.write_text("[00:00.20]First\n[00:01.00]Second\n", encoding="utf-8-sig")

    assert read_cues(srt, encoding="utf-8") == [Cue("Hello", 200, 700)]
    assert read_cues(lrc, encoding="utf-8") == [
        Cue("First", 200, 1000),
        Cue("Second", 1000, None),
    ]


def test_relative_paths_and_explicit_encoding(tmp_path: Path):
    subtitle = tmp_path / "episode.srt"
    subtitle.write_text(
        "1\n00:00:02,000 --> 00:00:01,500\nこんにちは", encoding="shift_jis"
    )
    path = tmp_path / "config.toml"
    path.write_text(
        'subtitles = ["episode.srt"]\nsubtitle_encoding = "shift_jis"\nquotes = ["مرحبا"]',
        encoding="utf-8",
    )
    assert load_catalog(config_path=path).quotes == (
        Quote("こんにちは"),
        Quote("مرحبا"),
    )
    with pytest.raises(ValueError, match="episode.srt"):
        read_cues(subtitle, encoding="utf-8-sig")


@pytest.mark.parametrize(
    ("name", "reason"),
    [
        ("bad.srt", "no subtitle dialogue"),
        ("bad.lrc", "no subtitle dialogue"),
        ("bad.txt", "expected an .srt, .ass or .lrc"),
    ],
)
def test_invalid_subtitles(tmp_path: Path, name: str, reason: str):
    path = tmp_path / name
    path.write_text("not a subtitle")
    with pytest.raises(ValueError, match=reason):
        read_cues(path)


def test_ass_style_filters(tmp_path: Path, monkeypatch, capsys):
    ass = tmp_path / "episode.ass"
    ass.write_text(
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:00.10,0:00:01.00,OPJP,,0,0,0,,Opening lyric\n"
        "Dialogue: 0,0:00:01.10,0:00:02.00,Default,,0,0,0,,Main dialogue\n"
        "Dialogue: 0,0:00:02.10,0:00:03.00,Dialogue-Alt,,0,0,0,,Side dialogue\n"
        "Dialogue: 0,0:00:03.10,0:00:04.00,Screen,,0,0,0,,Sign text\n"
        "Dialogue: 0,0:00:04.10,0:00:05.00,ED_CN,,0,0,0,,Ending lyric\n",
        encoding="utf-8",
    )
    srt = tmp_path / "extra.srt"
    srt.write_text("1\n00:00:00,200 --> 00:00:00,700\nPlain SRT\n", encoding="utf-8")

    assert [
        c.text for c in read_cues(ass, exclude_styles=["op*", "ed*", "screen"])
    ] == [
        "Main dialogue",
        "Side dialogue",
    ]
    assert [
        c.text
        for c in read_cues(
            ass, include_styles=["default", "dialogue*"], exclude_styles=["*-alt"]
        )
    ] == ["Main dialogue"]

    # Non-ASS formats pass through unaffected when mixed with ASS style filters.
    assert [c.text for c in read_cues(srt, include_styles=["Default"])] == ["Plain SRT"]

    # Missing match reports available styles to help users refine patterns.
    with pytest.raises(ValueError, match="available styles:.*OPJP.*Default.*ED_CN"):
        read_cues(ass, include_styles=["NonExistent"])

    # Catalog file settings.
    config_file = tmp_path / "config.toml"
    config_file.write_text(
        'subtitles = ["episode.ass"]\nexclude_styles = ["op*", "ed*", "screen"]\n',
        encoding="utf-8",
    )
    assert load_catalog(config_path=config_file).quotes == (
        Quote("Main dialogue"),
        Quote("Side dialogue"),
    )

    service_file = tmp_path / "bots.toml"
    service_file.write_text(
        '[bots.test]\ncatalog = "config.toml"\ntoken_env = "MISSING_TOKEN"\n',
        encoding="utf-8",
    )
    main(["--config", str(service_file), "--check"])
    assert "test: Quotes: 2, audio: 0" in capsys.readouterr().out


def test_inspect_ass_styles_aggregates_across_files(tmp_path: Path):
    ep1 = tmp_path / "ep01.ass"
    ep1.write_text(
        "[Script Info]\nScriptType: v4.00+\n[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:00.10,0:00:01.00,OPCN,,0,0,0,,OP line 1\n"
        "Dialogue: 0,0:00:01.10,0:00:02.00,OPCN,,0,0,0,,OP line 2\n"
        "Dialogue: 0,0:00:02.10,0:00:03.00,Text - CN,,0,0,0,,Dialogue 1\n",
        encoding="utf-8",
    )
    ep2 = tmp_path / "ep02.ass"
    ep2.write_text(
        "[Script Info]\nScriptType: v4.00+\n[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:00.10,0:00:01.00,Text - CN,,0,0,0,,Dialogue 2\n"
        "Dialogue: 0,0:00:01.10,0:00:02.00,Note,,0,0,0,,Footnote\n",
        encoding="utf-8",
    )

    assert inspect_ass_styles([ep1, ep2]) == [
        StyleSummary(style="OPCN", cue_count=2, file_count=1, sample="OP line 1"),
        StyleSummary(style="Text - CN", cue_count=2, file_count=2, sample="Dialogue 1"),
        StyleSummary(style="Note", cue_count=1, file_count=1, sample="Footnote"),
    ]


def test_runtime_subtitles_directory_recursive(tmp_path: Path):
    subs = tmp_path / "subs"
    (subs / "second").mkdir(parents=True)
    (subs / "b.srt").write_text(
        "1\n00:00:00,200 --> 00:00:00,700\nSecond file\n", encoding="utf-8"
    )
    (subs / "second" / "a.lrc").write_text("[00:00.20]First nested\n", encoding="utf-8")
    config_file = tmp_path / "config.toml"
    config_file.write_text('subtitles = "subs"\n', encoding="utf-8")
    assert load_catalog(config_path=config_file).quotes == (
        Quote("Second file"),
        Quote("First nested"),
    )
