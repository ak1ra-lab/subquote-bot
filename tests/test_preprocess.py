import array
import itertools
import json
import math
import shutil
import subprocess
import sys
import wave
from pathlib import Path

import pytest

from subquote_bot.bot import build_application
from subquote_bot.cli import main
from subquote_bot.config import BotConfig, Quote, load_catalog
from subquote_bot.preprocess import match_media, preprocess

DIALOGUE_SRT = """1
00:00:00,200 --> 00:00:00,700
<i>Le café est ouvert.</i>

2
00:00:01,100 --> 00:00:01,900
もうすぐ
雨が降るよ。
"""

DIALOGUE_ASS = r"""[Script Info]
ScriptType: v4.00+

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Comment: 0,0:00:00.00,0:00:00.20,Default,,0,0,0,,Opening
Dialogue: 0,0:00:00.20,0:00:00.70,Default,,0,0,0,,{\i1}Доброе утро!{\i0}
Dialogue: 0,0:00:01.10,0:00:01.90,Default,,0,0,0,,أهلاً بالعالم
"""


@pytest.fixture
def dialogue_srt(tmp_path: Path) -> Path:
    path = tmp_path / "dialogue.srt"
    path.write_text(DIALOGUE_SRT, encoding="utf-8")
    return path


@pytest.fixture
def dialogue_ass(tmp_path: Path) -> Path:
    path = tmp_path / "dialogue.ass"
    path.write_text(DIALOGUE_ASS, encoding="utf-8")
    return path


def make_tone_wav(path: Path, frequencies: tuple[int, ...] = (440, 880)) -> Path:
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        for frequency in frequencies:
            samples = array.array(
                "h",
                (
                    int(16000 * math.sin(2 * math.pi * frequency * i / 16000))
                    for i in range(16000)
                ),
            )
            wav.writeframes(samples.tobytes())
    return path


@pytest.fixture
def audio(tmp_path: Path) -> Path:
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg is needed for media integration tests")
    return make_tone_wav(tmp_path / "two tones.wav")


def check_clip(path: Path, duration: float, frequency: int) -> None:
    pcm = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(path),
            "-ar",
            "16000",
            "-ac",
            "1",
            "-f",
            "s16le",
            "-",
        ]
    )
    samples = array.array("h", pcm)
    assert len(samples) / 16000 == pytest.approx(duration, abs=0.02)
    # Count upward zero crossings to check that seeking reached the right tone.
    cycles = sum(a <= 0 < b for a, b in itertools.pairwise(samples))
    assert cycles / duration == pytest.approx(frequency, abs=10)


def test_preprocess_default_voice(
    audio: Path, dialogue_srt: Path, tmp_path: Path, monkeypatch
):
    output = tmp_path / "voice catalog"
    monkeypatch.setenv("BOT_TOKEN", "secret")
    monkeypatch.setenv("UPLOAD_CHAT_ID", "-1009999999999")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "subquote-bot",
            "preprocess",
            "--subtitles",
            str(dialogue_srt),
            "--media",
            str(audio),
            "--output",
            str(output),
        ],
    )
    main()
    path = output / "config.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["audio_mode"] == "voice"
    assert [entry["audio"] for entry in raw["quotes"]] == [
        "clips/000001.ogg",
        "clips/000002.ogg",
    ]
    assert raw["quotes"][0]["work"] == "two tones"
    assert raw["quotes"][0]["timestamp"] == "00:00:00"
    assert raw["quotes"][1]["timestamp"] == "00:00:01"
    assert "episode" not in raw["quotes"][0]
    assert "secret" not in path.read_text()
    assert "-1009999999999" not in path.read_text()
    catalog = load_catalog(config_path=path)
    with pytest.raises(ValueError, match="upload_chat_id"):
        build_application(BotConfig("test", "test-token", catalog))
    clips = sorted((output / "clips").glob("*.ogg"))
    assert catalog.quotes == (
        Quote(
            "Le café est ouvert.",
            clips[0].resolve(),
            "voice",
            work="two tones",
            timestamp="00:00:00",
        ),
        Quote(
            "もうすぐ 雨が降るよ。",
            clips[1].resolve(),
            "voice",
            work="two tones",
            timestamp="00:00:01",
        ),
    )
    check_clip(clips[0], 0.5, 440)
    check_clip(clips[1], 0.8, 880)
    with pytest.raises(ValueError, match="empty output"):
        preprocess(subtitles=dialogue_srt, media=audio, output=output)

    # Moving the generated directory keeps relative paths working.
    relocated = tmp_path / "portable bundle"
    output.rename(relocated)
    relocated_config = load_catalog(config_path=relocated / "config.json")
    assert relocated_config.quotes == (
        Quote(
            "Le café est ouvert.",
            (relocated / "clips/000001.ogg").resolve(),
            "voice",
            work="two tones",
            timestamp="00:00:00",
        ),
        Quote(
            "もうすぐ 雨が降るよ。",
            (relocated / "clips/000002.ogg").resolve(),
            "voice",
            work="two tones",
            timestamp="00:00:01",
        ),
    )


def test_preprocess_audio_mode_mp3(
    audio: Path, dialogue_srt: Path, tmp_path: Path, monkeypatch
):
    output = tmp_path / "mp3 catalog"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "subquote-bot",
            "preprocess",
            "--subtitles",
            str(dialogue_srt),
            "--media",
            str(audio),
            "--audio-mode",
            "audio",
            "--output",
            str(output),
        ],
    )
    main()
    path = output / "config.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["audio_mode"] == "audio"
    clips = sorted((output / "clips").glob("*.mp3"))
    config = load_catalog(config_path=path)
    assert config.quotes == (
        Quote(
            "Le café est ouvert.",
            clips[0],
            "audio",
            work="two tones",
            timestamp="00:00:00",
        ),
        Quote(
            "もうすぐ 雨が降るよ。",
            clips[1],
            "audio",
            work="two tones",
            timestamp="00:00:01",
        ),
    )
    check_clip(clips[0], 0.5, 440)
    check_clip(clips[1], 0.8, 880)


def test_preprocess_video_second_track_and_public_urls(
    audio: Path, dialogue_ass: Path, tmp_path: Path
):
    video = tmp_path / "episode.mkv"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=size=32x32:duration=2",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=d=2",
            "-i",
            str(audio),
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-map",
            "2:a",
            "-c:v",
            "ffv1",
            "-c:a",
            "pcm_s16le",
            str(video),
        ],
        check=True,
    )
    output = tmp_path / "web"
    path = preprocess(
        media=video,
        subtitles=dialogue_ass,
        output=output,
        audio_track=1,
    )
    assert load_catalog(config_path=path).quotes == (
        Quote(
            "Доброе утро!",
            (output / "clips/000001.ogg").resolve(),
            "voice",
            work="episode",
            timestamp="00:00:00",
        ),
        Quote(
            "أهلاً بالعالم",
            (output / "clips/000002.ogg").resolve(),
            "voice",
            work="episode",
            timestamp="00:00:01",
        ),
    )
    check_clip(output / "clips/000002.ogg", 0.8, 880)

    # Hosting the clips later only requires adding url_prefix to the catalog.
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["url_prefix"] = "https://example.org/series/"
    path.write_text(json.dumps(raw), encoding="utf-8")
    assert load_catalog(config_path=path).quotes == (
        Quote(
            "Доброе утро!",
            "https://example.org/series/clips/000001.ogg",
            "voice",
            work="episode",
            timestamp="00:00:00",
        ),
        Quote(
            "أهلاً بالعالم",
            "https://example.org/series/clips/000002.ogg",
            "voice",
            work="episode",
            timestamp="00:00:01",
        ),
    )


def test_preprocess_lrc_with_bilingual_and_open_end(audio: Path, tmp_path: Path):
    lrc = tmp_path / "song.lrc"
    lrc.write_text(
        "[ti:Demo]\n"
        "[00:00.20]First line\n"
        "[00:00.20]第一句\n"
        "[00:00.90]\n"
        "[00:01.20]Last line to EOF\n",
        encoding="utf-8",
    )
    output = tmp_path / "lrc-out"
    config_path = preprocess(subtitles=lrc, media=audio, output=output)
    config = load_catalog(config_path=config_path)
    clips = sorted((output / "clips").glob("*.ogg"))
    assert config.quotes == (
        Quote(
            "First line 第一句",
            clips[0],
            "voice",
            work="two tones",
            timestamp="00:00:00",
        ),
        Quote(
            "Last line to EOF",
            clips[1],
            "voice",
            work="two tones",
            timestamp="00:00:01",
        ),
    )
    check_clip(clips[0], 0.7, 440)
    check_clip(clips[1], 0.8, 880)


def test_preprocess_multiple_subtitles_auto_match(tmp_path: Path):
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg is needed for media integration tests")
    media_dir = tmp_path / "series"
    media_dir.mkdir()
    ep1_media = make_tone_wav(media_dir / "Show.E01.wav", (440, 440))
    ep2_media = make_tone_wav(media_dir / "Show.E02.1080p.wav", (880, 880))

    sub1 = media_dir / "Show.E01.zh-Hans.forced.srt"
    sub1.write_text("1\n00:00:00,200 --> 00:00:00,700\nEpisode one\n", encoding="utf-8")
    sub2 = media_dir / "Show.E02.chs.lrc"
    sub2.write_text("[00:00.30]Episode two\n[00:00.90]\n", encoding="utf-8")

    output = tmp_path / "combined"
    config_path = preprocess(subtitles=[sub1, sub2], output=output)
    config = load_catalog(config_path=config_path)
    clips = sorted((output / "clips").glob("*.ogg"))
    assert len(clips) == 2
    assert config.quotes == (
        Quote(
            "Episode one",
            clips[0],
            "voice",
            work="Show",
            episode="E01",
            timestamp="00:00:00",
        ),
        Quote(
            "Episode two",
            clips[1],
            "voice",
            work="Show",
            episode="E02",
            timestamp="00:00:00",
        ),
    )
    check_clip(clips[0], 0.5, 440)
    check_clip(clips[1], 0.6, 880)

    # Also verify matching when subtitles and media live in separate directories.
    sub_dir = tmp_path / "subs"
    sub_dir.mkdir()
    moved1 = sub_dir / sub1.name
    moved2 = sub_dir / sub2.name
    moved1.write_text(sub1.read_text(encoding="utf-8"), encoding="utf-8")
    moved2.write_text(sub2.read_text(encoding="utf-8"), encoding="utf-8")
    assert ep1_media.is_file() and ep2_media.is_file()

    output_dir_match = tmp_path / "separate"
    config_path_2 = preprocess(
        subtitles=[moved1, moved2], media=media_dir, output=output_dir_match
    )
    assert [
        (q.text, q.work, q.episode, q.timestamp)
        for q in load_catalog(config_path=config_path_2).quotes
    ] == [
        ("Episode one", "Show", "E01", "00:00:00"),
        ("Episode two", "Show", "E02", "00:00:00"),
    ]


def test_preprocess_extracts_work_episode_and_timestamp(tmp_path: Path):
    subtitle = tmp_path / "Show.S01E02.zh-Hans.forced.srt"
    subtitle.write_text("1\n00:01:02,900 --> 00:01:03,500\nA line\n", encoding="utf-8")
    output = tmp_path / "metadata"
    config_path = preprocess(subtitles=subtitle, output=output)
    raw = json.loads(config_path.read_text(encoding="utf-8"))
    assert raw == {
        "quotes": [
            {
                "text": "A line",
                "work": "Show",
                "episode": "S01E02",
                "timestamp": "00:01:02",
            }
        ]
    }
    quote = load_catalog(config_path=config_path).quotes[0]
    assert quote.display_text == "A line\n\nShow · S01E02 · 00:01:02"


@pytest.mark.parametrize(
    ("filename", "work", "episode"),
    [
        (
            "[LoliHouse] FX Senshi Kurumi-chan - 01 "
            "[WebRip 1080p HEVC-10bit AAC ASSx2].chi.2.ass",
            "FX Senshi Kurumi-chan",
            "E01",
        ),
        (
            "[Pussub&VCB-Studio] White Album 2 [03][Hi10p_1080p][x264_2flac].ass",
            "White Album 2",
            "E03",
        ),
    ],
)
def test_preprocess_guessit_keeps_title_numbers_out_of_episodes(
    tmp_path: Path, filename: str, work: str, episode: str
):
    subtitle = tmp_path / filename
    subtitle.write_text(DIALOGUE_ASS, encoding="utf-8")
    config_path = preprocess(subtitles=subtitle, output=tmp_path / "out")
    raw = json.loads(config_path.read_text(encoding="utf-8"))
    assert [(entry["work"], entry["episode"]) for entry in raw["quotes"]] == [
        (work, episode),
        (work, episode),
    ]


@pytest.mark.parametrize(
    "subtitle",
    [
        "Show.E03.zh-Hans.srt",
        "Show.E03.zh-Hans.forced.srt",
        "Show.E03.zh_cn.srt",
        "Show.E03.zh-Hant.srt",
        "Show.E03.en-US.srt",
        "Show.E03.chs&jpn.srt",
        "Show.E03.chs_jpn.srt",
    ],
)
def test_media_matching_strips_compound_language_tags(tmp_path: Path, subtitle: str):
    media = tmp_path / "Show.E03.1080p.BluRay.mkv"
    media.write_bytes(b"")
    assert match_media(tmp_path / subtitle, [media]) == media


def test_preprocess_rejects_invalid_audio_mode_without_clips(tmp_path: Path):
    subtitle = tmp_path / "episode.srt"
    subtitle.write_text("1\n00:00:00,000 --> 00:00:01,000\nLine\n", encoding="utf-8")
    with pytest.raises(ValueError, match="audio_mode"):
        preprocess(
            subtitles=subtitle,
            output=tmp_path / "out",
            audio_mode="flac",  # type: ignore[arg-type]
        )


def test_media_matching_rules(tmp_path: Path):
    ep1_mkv = tmp_path / "Anime - 01 [1080p].mkv"
    ep2_mka = tmp_path / "Anime - 02 [1080p].mka"
    ep3_release = tmp_path / "Show.E03.1080p.BluRay.mkv"
    for media_file in (ep1_mkv, ep2_mka, ep3_release):
        media_file.write_bytes(b"")
    candidates = [ep1_mkv, ep2_mka, ep3_release]

    # Exact stem
    assert match_media(tmp_path / "Anime - 01 [1080p].ass", candidates) == ep1_mkv
    # Dot language suffix
    assert match_media(tmp_path / "Anime - 01 [1080p].zh-CN.ass", candidates) == ep1_mkv
    # Underscore / bracket suffix (prefix match)
    assert match_media(tmp_path / "Anime - 02 [1080p]_chs.lrc", candidates) == ep2_mka
    # Reverse prefix after stripping known language tag
    assert match_media(tmp_path / "Show.E03.chs.srt", candidates) == ep3_release

    # Do NOT cross-match a missing episode to another episode with the same show prefix
    with pytest.raises(ValueError, match="No matching media"):
        match_media(tmp_path / "Show.E04.chs.srt", candidates)

    # Ambiguous match fails clearly
    ep1_mp4 = tmp_path / "Anime - 01 [1080p].mp4"
    ep1_mp4.write_bytes(b"")
    with pytest.raises(ValueError, match="Multiple media files"):
        match_media(tmp_path / "Anime - 01 [1080p].chs.ass", [*candidates, ep1_mp4])


def test_out_of_range_leaves_no_partial_files(audio: Path, tmp_path: Path):
    subtitle = tmp_path / "test.srt"
    subtitle.write_text(
        "1\n00:00:00,000 --> 00:00:00,500\nOne\n\n2\n00:00:04,000 --> 00:00:05,000\nTwo"
    )
    output = tmp_path / "output"
    with pytest.raises(ValueError, match="4000 ms"):
        preprocess(media=audio, subtitles=subtitle, output=output)
    assert not output.exists()


def test_repeated_dialogue_and_runtime_upload_chat_id(audio: Path, tmp_path: Path):
    path = tmp_path / "dialogue.srt"
    path.write_text(
        "1\n00:00:00,100 --> 00:00:00,400\nYes\n\n2\n00:00:01,100 --> 00:00:01,400\nYes"
    )
    config = preprocess(media=audio, subtitles=path, output=tmp_path / "output")
    catalog = load_catalog(config_path=config)
    assert catalog.upload_chat_id is None
    assert [q.text for q in catalog.quotes] == ["Yes", "Yes"]
    assert catalog.quotes[0].audio != catalog.quotes[1].audio
    assert (
        load_catalog(config_path=config, upload_chat_id="@newchat").upload_chat_id
        == "@newchat"
    )


def test_preprocess_skips_invalid_time_ranges_and_filters_styles(
    audio: Path, tmp_path: Path, caplog
):
    ass = tmp_path / "episode.ass"
    ass.write_text(
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:00.00,0:00:00.00,Default,,0,0,0,,Zero-duration credit\n"
        "Dialogue: 0,0:00:00.20,0:00:00.70,OP,,0,0,0,,Opening lyric\n"
        "Dialogue: 0,0:00:00.20,0:00:00.70,Default,,0,0,0,,Valid line\n"
        "Dialogue: 0,0:00:01.50,0:00:01.20,Default,,0,0,0,,Inverted range\n",
        encoding="utf-8",
    )
    output = tmp_path / "filtered"
    with caplog.at_level("WARNING"):
        config_path = preprocess(
            subtitles=ass,
            media=audio,
            output=output,
            exclude_styles=["op*"],
        )
    assert "skipping cue 1 with invalid time range" in caplog.text
    assert "skipping cue 3 with invalid time range" in caplog.text
    config = load_catalog(config_path=config_path)
    clips = sorted((output / "clips").glob("*.ogg"))
    assert len(clips) == 1
    assert config.quotes == (
        Quote(
            "Valid line",
            clips[0],
            "voice",
            work="two tones",
            timestamp="00:00:00",
        ),
    )
    check_clip(clips[0], 0.5, 440)

    # All-invalid cues fail cleanly without creating output.
    bad = tmp_path / "all-bad.srt"
    bad.write_text("1\n00:00:01,000 --> 00:00:01,000\nZero\n", encoding="utf-8")
    empty_output = tmp_path / "empty-out"
    with pytest.raises(ValueError, match="No valid subtitle cues"):
        preprocess(subtitles=bad, media=audio, output=empty_output)
    assert not empty_output.exists()


def test_preprocess_missing_media_falls_back_to_text(
    tmp_path: Path, monkeypatch, capsys, caplog
):
    ass = tmp_path / "only_subs.ass"
    ass.write_text(
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:00.00,0:00:00.00,Default,,0,0,0,,Bad timing\n"
        "Dialogue: 0,0:00:00.20,0:00:00.70,OPJP,,0,0,0,,OP line\n"
        "Dialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,Pure text quote\n",
        encoding="utf-8",
    )
    output = tmp_path / "text-only"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "subquote-bot",
            "preprocess",
            "--subtitles",
            str(ass),
            "--exclude-style",
            "op*",
            "--output",
            str(output),
        ],
    )
    with caplog.at_level("WARNING"):
        main()
    stdout = capsys.readouterr().out
    assert "Wrote " in stdout
    assert "--upload-chat-id" not in stdout
    assert "No matching media file found" in caplog.text
    assert "extracting text only" in caplog.text
    assert "skipping cue 1 with invalid time range" in caplog.text
    assert not (output / "clips").exists()
    raw = json.loads((output / "config.json").read_text(encoding="utf-8"))
    assert raw == {
        "quotes": [{"text": "Pure text quote", "work": "only", "timestamp": "00:00:01"}]
    }
    assert load_catalog(config_path=output / "config.json").quotes == (
        Quote("Pure text quote", work="only", timestamp="00:00:01"),
    )

    # Explicit --media stays strict when no matching file exists.
    media_dir = tmp_path / "media"
    media_dir.mkdir()
    (media_dir / "other_show.mkv").write_bytes(b"")
    with pytest.raises(ValueError, match="No matching media"):
        preprocess(subtitles=ass, media=media_dir, output=tmp_path / "strict")


def test_preprocess_mixed_media_and_text_only(tmp_path: Path, caplog):
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg is needed for media integration tests")
    make_tone_wav(tmp_path / "Ep01.wav", (440, 440))
    sub1 = tmp_path / "Ep01.srt"
    sub1.write_text("1\n00:00:00,200 --> 00:00:00,700\nHas audio\n", encoding="utf-8")
    sub2 = tmp_path / "Ep02.srt"
    sub2.write_text("1\n00:00:00,200 --> 00:00:00,700\nText only\n", encoding="utf-8")

    output = tmp_path / "mixed"
    with caplog.at_level("WARNING"):
        config_path = preprocess(subtitles=[sub1, sub2], output=output)
    assert "No matching media file found" in caplog.text
    clips = sorted((output / "clips").glob("*.ogg"))
    assert len(clips) == 1
    assert load_catalog(config_path=config_path).quotes == (
        Quote(
            "Has audio",
            clips[0],
            "voice",
            episode="E01",
            timestamp="00:00:00",
        ),
        Quote("Text only", episode="E02", timestamp="00:00:00"),
    )
