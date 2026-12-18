import array
import hashlib
import itertools
import json
import math
import os
import shutil
import subprocess
import sys
import wave
from contextlib import closing
from pathlib import Path

import pytest
from pydantic import ValidationError

from subquote_bot import preprocess as preprocess_module
from subquote_bot.bot import build_application
from subquote_bot.cli import main
from subquote_bot.config import (
    BotConfig,
    CatalogConfig,
    Quote,
    load_bot_configs,
)
from subquote_bot.preprocess import (
    ManifestSource,
    _params_hash,
    match_media,
    preprocess,
    preprocess_manifest,
    resolve_media_pairs,
)
from subquote_bot.store import (
    CATALOG_DB_FILENAME,
    connect_catalog_db,
    export_catalog_sources,
    open_quote_store,
)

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


def write_ass_subtitle(path: Path, text: str, *, style: str = "Default") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        f"Dialogue: 0,0:00:00.10,0:00:01.00,{style},,0,0,0,,{text}\n",
        encoding="utf-8",
    )
    return path


def write_srt_subtitle(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"1\n00:00:00,200 --> 00:00:00,700\n{text}\n",
        encoding="utf-8",
    )
    return path


@pytest.fixture
def audio(tmp_path: Path) -> Path:
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg is needed for media integration tests")
    return make_tone_wav(tmp_path / "two tones.wav")


def make_db_catalog(
    config_path: Path,
    *,
    url_prefix: str | None = None,
    upload_chat_id: int | str | None = None,
    page_size: int = 10,
    admin_ids: tuple[int, ...] = (),
) -> CatalogConfig:
    resolved = config_path.expanduser().resolve()
    db_path = resolved / CATALOG_DB_FILENAME if resolved.is_dir() else resolved
    return CatalogConfig(
        quotes=(),
        page_size=page_size,
        upload_chat_id=upload_chat_id,
        cache_path=db_path.parent / "subquote-bot.sqlite3",
        catalog_db=db_path,
        base_dir=db_path.parent,
        url_prefix=url_prefix,
        admin_ids=admin_ids,
    )


def load_all_quotes(
    config_path: Path,
    *,
    query: str = ":",
    **runtime: object,
) -> list[Quote]:
    catalog = make_db_catalog(config_path, **runtime)
    with closing(open_quote_store(catalog)) as store:
        items: list[Quote] = []
        offset = ""
        while True:
            page, offset = store.search(query, offset, 100)
            items.extend(item.quote for item in page)
            if not offset:
                break
        return items


def assert_sharded_clip(clip: Path, root: Path, extension: str) -> str:
    digest = hashlib.sha256(clip.read_bytes()).hexdigest()
    expected = (root / "clips" / digest[:2] / f"{digest}{extension}").resolve()
    assert clip.resolve() == expected
    return digest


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
    path = output / CATALOG_DB_FILENAME
    assert path.is_file()
    assert not (output / "config.json").exists()

    catalog = make_db_catalog(path)
    with pytest.raises(ValueError, match="upload_chat_id"):
        build_application(BotConfig("test", "test-token", catalog))

    quotes = load_all_quotes(path)
    assert len(quotes) == 2
    assert quotes[0].text == "Le café est ouvert."
    assert quotes[0].work == "two tones"
    assert quotes[0].episode is None
    assert quotes[0].timestamp == "00:00:00"
    assert quotes[0].audio_mode == "voice"
    assert isinstance(quotes[0].audio, Path)
    digest0 = assert_sharded_clip(quotes[0].audio, output, ".ogg")
    assert quotes[0].audio_digest == digest0

    assert quotes[1].text == "もうすぐ 雨が降るよ。"
    assert quotes[1].work == "two tones"
    assert quotes[1].timestamp == "00:00:01"
    assert quotes[1].audio_mode == "voice"
    assert isinstance(quotes[1].audio, Path)
    digest1 = assert_sharded_clip(quotes[1].audio, output, ".ogg")
    assert quotes[1].audio_digest == digest1

    check_clip(quotes[0].audio, 0.5, 440)
    check_clip(quotes[1].audio, 0.8, 880)

    # Moving the generated directory keeps relative paths working.
    relocated = tmp_path / "portable bundle"
    output.rename(relocated)
    relocated_quotes = load_all_quotes(relocated / CATALOG_DB_FILENAME)
    assert relocated_quotes == [
        Quote(
            "Le café est ouvert.",
            (relocated / "clips" / digest0[:2] / f"{digest0}.ogg").resolve(),
            "voice",
            work="two tones",
            timestamp="00:00:00",
        ),
        Quote(
            "もうすぐ 雨が降るよ。",
            (relocated / "clips" / digest1[:2] / f"{digest1}.ogg").resolve(),
            "voice",
            work="two tones",
            timestamp="00:00:01",
        ),
    ]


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
    path = output / CATALOG_DB_FILENAME
    quotes = load_all_quotes(path)
    assert len(quotes) == 2
    assert isinstance(quotes[0].audio, Path)
    assert isinstance(quotes[1].audio, Path)
    assert quotes[0].audio_mode == "audio"
    assert quotes[1].audio_mode == "audio"
    assert_sharded_clip(quotes[0].audio, output, ".mp3")
    assert_sharded_clip(quotes[1].audio, output, ".mp3")
    check_clip(quotes[0].audio, 0.5, 440)
    check_clip(quotes[1].audio, 0.8, 880)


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
    quotes = load_all_quotes(path)
    assert [q.text for q in quotes] == ["Доброе утро!", "أهلاً بالعالم"]
    assert isinstance(quotes[0].audio, Path)
    assert isinstance(quotes[1].audio, Path)
    digest0 = assert_sharded_clip(quotes[0].audio, output, ".ogg")
    digest1 = assert_sharded_clip(quotes[1].audio, output, ".ogg")
    check_clip(quotes[1].audio, 0.8, 880)

    # Hosting the clips later only requires setting url_prefix in the service config.
    assert load_all_quotes(path, url_prefix="https://example.org/series/") == [
        Quote(
            "Доброе утро!",
            f"https://example.org/series/clips/{digest0[:2]}/{digest0}.ogg",
            "voice",
            work="episode",
            timestamp="00:00:00",
        ),
        Quote(
            "أهلاً بالعالم",
            f"https://example.org/series/clips/{digest1[:2]}/{digest1}.ogg",
            "voice",
            work="episode",
            timestamp="00:00:01",
        ),
    ]


def test_preprocess_deterministic_bitexact_and_incremental_updates(
    audio: Path, dialogue_srt: Path, tmp_path: Path, monkeypatch
):
    out_a = tmp_path / "out_a"
    out_b = tmp_path / "out_b"
    cfg_a = preprocess(subtitles=dialogue_srt, media=audio, output=out_a)
    cfg_b = preprocess(subtitles=dialogue_srt, media=audio, output=out_b)

    quotes_a = load_all_quotes(cfg_a)
    quotes_b = load_all_quotes(cfg_b)
    assert [q.audio_digest for q in quotes_a] == [q.audio_digest for q in quotes_b]

    # Re-running on unchanged inputs skips completely without calling FFmpeg.
    extract_calls = 0
    real_extract = preprocess_module.extract_clip

    def spy_extract(*args, **kwargs):
        nonlocal extract_calls
        extract_calls += 1
        return real_extract(*args, **kwargs)

    monkeypatch.setattr(preprocess_module, "extract_clip", spy_extract)
    preprocess(subtitles=dialogue_srt, media=audio, output=out_a)
    assert extract_calls == 0

    # Editing subtitle text while keeping timestamps reuses existing clips (0 FFmpeg calls).
    dialogue_srt.write_text(
        DIALOGUE_SRT.replace("Le café est ouvert.", "Le café est fermé."),
        encoding="utf-8",
    )
    preprocess(subtitles=dialogue_srt, media=audio, output=out_a)
    assert extract_calls == 0
    updated = load_all_quotes(cfg_a)
    assert [q.text for q in updated] == ["Le café est fermé.", "もうすぐ 雨が降るよ。"]
    assert updated[0].audio_digest == quotes_a[0].audio_digest

    # Overriding --work updates metadata while still reusing clips.
    preprocess(subtitles=dialogue_srt, media=audio, output=out_a, work="咖啡馆")
    assert extract_calls == 0
    reworked = load_all_quotes(cfg_a)
    assert [q.work for q in reworked] == ["咖啡馆", "咖啡馆"]

    # --force re-extracts clips even when inputs are unchanged, and --workers works.
    preprocess(
        subtitles=dialogue_srt,
        media=audio,
        output=out_a,
        work="咖啡馆",
        force=True,
        workers=2,
    )
    assert extract_calls == 2

    # Appending another subtitle file adds to the same catalog without creating config.json.
    extra = tmp_path / "extra.srt"
    extra.write_text("1\n00:00:00,200 --> 00:00:00,500\nExtra line\n", encoding="utf-8")
    preprocess(subtitles=extra, output=out_a, work="番剧B")
    final_quotes = load_all_quotes(cfg_a)
    assert len(final_quotes) == 3
    assert final_quotes[-1].work == "番剧B"
    assert final_quotes[-1].audio is None
    assert not (out_a / "config.json").exists()


def test_preprocess_rejects_legacy_non_db_output_dir(
    dialogue_srt: Path, tmp_path: Path
):
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    (legacy / "config.json").write_text('{"quotes": ["old"]}', encoding="utf-8")
    with pytest.raises(ValueError, match=CATALOG_DB_FILENAME):
        preprocess(subtitles=dialogue_srt, output=legacy)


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
    quotes = load_all_quotes(config_path)
    assert [q.text for q in quotes] == ["First line 第一句", "Last line to EOF"]
    assert isinstance(quotes[0].audio, Path)
    assert isinstance(quotes[1].audio, Path)
    check_clip(quotes[0].audio, 0.7, 440)
    check_clip(quotes[1].audio, 0.8, 880)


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
    quotes = load_all_quotes(config_path)
    assert len(quotes) == 2
    assert [(q.text, q.work, q.episode, q.timestamp) for q in quotes] == [
        ("Episode one", "Show", "E01", "00:00:00"),
        ("Episode two", "Show", "E02", "00:00:00"),
    ]
    assert isinstance(quotes[0].audio, Path)
    assert isinstance(quotes[1].audio, Path)
    check_clip(quotes[0].audio, 0.5, 440)
    check_clip(quotes[1].audio, 0.6, 880)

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
        (q.text, q.work, q.episode, q.timestamp) for q in load_all_quotes(config_path_2)
    ] == [
        ("Episode one", "Show", "E01", "00:00:00"),
        ("Episode two", "Show", "E02", "00:00:00"),
    ]


def test_preprocess_extracts_work_episode_and_timestamp(tmp_path: Path):
    subtitle = tmp_path / "Show.S01E02.zh-Hans.forced.srt"
    subtitle.write_text("1\n00:01:02,900 --> 00:01:03,500\nA line\n", encoding="utf-8")
    output = tmp_path / "metadata"
    db_path = preprocess(subtitles=subtitle, output=output)
    assert db_path == (output / CATALOG_DB_FILENAME).resolve()
    assert not (output / "config.json").exists()
    (quote,) = load_all_quotes(db_path)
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
    quotes = load_all_quotes(config_path)
    assert [(q.work, q.episode) for q in quotes] == [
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
    catalog = make_db_catalog(config)
    quotes = load_all_quotes(config)
    assert catalog.upload_chat_id is None
    assert [q.text for q in quotes] == ["Yes", "Yes"]
    assert quotes[0].audio != quotes[1].audio
    service = tmp_path / "bots.json"
    service.write_text(
        json.dumps(
            {
                "bots": {
                    "test": {
                        "catalog": str(config),
                        "token": "x",
                        "upload_chat_id": "@newchat",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    bot = load_bot_configs(config_path=service)[0]
    assert bot.catalog.upload_chat_id == "@newchat"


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
    quotes = load_all_quotes(config_path)
    assert len(quotes) == 1
    assert isinstance(quotes[0].audio, Path)
    assert quotes[0].text == "Valid line"
    assert quotes[0].work == "two tones"
    assert quotes[0].timestamp == "00:00:00"
    assert_sharded_clip(quotes[0].audio, output, ".ogg")
    check_clip(quotes[0].audio, 0.5, 440)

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
    assert not (output / "config.json").exists()
    assert load_all_quotes(output / CATALOG_DB_FILENAME) == [
        Quote("Pure text quote", work="only", timestamp="00:00:01"),
    ]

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
    quotes = load_all_quotes(config_path)
    assert len(quotes) == 2
    assert isinstance(quotes[0].audio, Path)
    assert_sharded_clip(quotes[0].audio, output, ".ogg")
    assert quotes == [
        Quote(
            "Has audio",
            quotes[0].audio,
            "voice",
            episode="E01",
            timestamp="00:00:00",
        ),
        Quote("Text only", episode="E02", timestamp="00:00:00"),
    ]


def test_preprocess_subtitle_name_identity_and_directory_rglob(tmp_path: Path):
    dir_a = tmp_path / "old_folder"
    nested = dir_a / "season1"
    nested.mkdir(parents=True)
    sub1 = nested / "Show.E01.srt"
    sub1.write_text("1\n00:00:00,200 --> 00:00:00,700\nLine one\n", encoding="utf-8")
    (dir_a / "notes.txt").write_text("ignore me", encoding="utf-8")

    output = tmp_path / "catalog"
    db_path = preprocess(subtitles=dir_a, output=output)

    with closing(connect_catalog_db(db_path, read_only=True)) as conn:
        names = [
            row[0]
            for row in conn.execute("SELECT subtitle_name FROM sources").fetchall()
        ]
    assert names == ["Show.E01.srt"]

    # Relocating the subtitle into a differently named parent directory keeps
    # the same subtitle_name and updates in place without duplicating entries.
    dir_b = tmp_path / "renamed_folder"
    dir_b.mkdir()
    moved = dir_b / "Show.E01.srt"
    moved.write_text(sub1.read_text(encoding="utf-8"), encoding="utf-8")
    preprocess(subtitles=dir_b, output=output)

    assert len(load_all_quotes(db_path)) == 1
    with closing(connect_catalog_db(db_path, read_only=True)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 1

    # Empty directories fail cleanly.
    empty = tmp_path / "empty_subs"
    empty.mkdir()
    with pytest.raises(ValueError, match="No subtitle files found"):
        preprocess(subtitles=empty, output=output)


def test_preprocess_manifest_per_source_styles_and_prune(tmp_path: Path):
    subs_root = tmp_path / "subs"
    series_a = subs_root / "series_a"
    series_b = subs_root / "series_b"
    series_a.mkdir(parents=True)
    series_b.mkdir(parents=True)

    (series_a / "Alpha.E01.ass").write_text(
        "[Script Info]\nScriptType: v4.00+\n[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:00.10,0:00:01.00,OPCN,,0,0,0,,OP lyric\n"
        "Dialogue: 0,0:00:01.10,0:00:02.00,Text - CN,,0,0,0,,Alpha main line\n",
        encoding="utf-8",
    )
    (series_b / "Beta.E01.ass").write_text(
        "[Script Info]\nScriptType: v4.00+\n[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:00.10,0:00:01.00,Default,,0,0,0,,Beta default line\n"
        "Dialogue: 0,0:00:01.10,0:00:02.00,Comment,,0,0,0,,Beta note\n",
        encoding="utf-8",
    )

    manifest = tmp_path / "manifest.toml"
    manifest.write_text(
        'output = "out"\n'
        'include_styles = ["Default"]\n\n'
        "[[sources]]\n"
        'subtitles = "subs/series_a"\n'
        'include_styles = ["Text - CN"]\n'
        'work = "Series Alpha"\n\n'
        "[[sources]]\n"
        'subtitles = ["subs/series_b"]\n',
        encoding="utf-8",
    )

    db_path = preprocess_manifest(manifest=manifest)
    assert db_path == (tmp_path / "out" / CATALOG_DB_FILENAME).resolve()
    quotes = load_all_quotes(db_path)
    assert [(q.text, q.work, q.episode) for q in quotes] == [
        ("Alpha main line", "Series Alpha", "E01"),
        ("Beta default line", "Beta", "E01"),
    ]

    # Explicit include_styles = [] overrides top-level default; --prune removes dropped sources.
    manifest.write_text(
        'output = "out"\n'
        'include_styles = ["Default"]\n\n'
        "[[sources]]\n"
        'subtitles = "subs/series_b"\n'
        "include_styles = []\n",
        encoding="utf-8",
    )
    preprocess_manifest(manifest=manifest, prune=True)
    pruned_quotes = load_all_quotes(db_path)
    assert [q.text for q in pruned_quotes] == ["Beta default line", "Beta note"]

    # Missing output both in manifest and CLI raises clearly.
    no_out_manifest = tmp_path / "no_out.yaml"
    no_out_manifest.write_text(
        "sources:\n  - subtitles: subs/series_b\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="--output"):
        preprocess_manifest(manifest=no_out_manifest)

    # CLI output override works with YAML manifests too.
    override_out = tmp_path / "yaml_out"
    db_path_yaml = preprocess_manifest(manifest=no_out_manifest, output=override_out)
    assert db_path_yaml == (override_out / CATALOG_DB_FILENAME).resolve()
    assert len(load_all_quotes(db_path_yaml)) == 2


def test_preprocess_manifest_language_filter_mixed_directory(tmp_path: Path):
    subs = tmp_path / "subs"
    write_ass_subtitle(subs / "Show.E01.chs.ass", "简体台词")
    write_ass_subtitle(subs / "Show.E02.cht.ass", "繁體台詞")
    write_ass_subtitle(subs / "season3" / "Show.E03.jpn.ass", "日本語の台詞です")
    write_ass_subtitle(subs / "Show.E04.eng.ass", "English dialogue line")
    write_ass_subtitle(subs / "Show.E05.ass", "Unlabeled english dialogue")

    manifest = tmp_path / "manifest.toml"

    # Top-level include_languages filters a mixed directory recursively.
    manifest.write_text(
        'output = "out_chs"\n'
        'include_languages = ["chs"]\n\n'
        "[[sources]]\n"
        'subtitles = "subs"\n'
        'work = "Mixed"\n',
        encoding="utf-8",
    )
    db_chs = preprocess_manifest(manifest=manifest)
    assert db_chs == (tmp_path / "out_chs" / CATALOG_DB_FILENAME).resolve()
    assert [q.text for q in load_all_quotes(db_chs)] == ["简体台词"]

    # Source-level include_languages overrides the top-level list.
    manifest.write_text(
        'output = "out_cht"\n'
        'include_languages = ["chs"]\n\n'
        "[[sources]]\n"
        'subtitles = "subs"\n'
        'include_languages = ["cht"]\n'
        'work = "Traditional"\n',
        encoding="utf-8",
    )
    db_cht = preprocess_manifest(manifest=manifest)
    assert [q.text for q in load_all_quotes(db_cht)] == ["繁體台詞"]

    # Source-level [] clears the top-level include filter.
    manifest.write_text(
        'output = "out_clear"\n'
        'include_languages = ["chs"]\n\n'
        "[[sources]]\n"
        'subtitles = "subs"\n'
        "include_languages = []\n"
        'work = "All"\n',
        encoding="utf-8",
    )
    db_clear = preprocess_manifest(manifest=manifest)
    assert [q.text for q in load_all_quotes(db_clear)] == [
        "简体台词",
        "繁體台詞",
        "English dialogue line",
        "Unlabeled english dialogue",
        "日本語の台詞です",
    ]

    # Alias normalization, exclude priority, and source-level exclude override.
    manifest.write_text(
        'output = "out_mixed"\n'
        'include_languages = ["zh-Hans", "ja"]\n'
        'exclude_languages = ["jpn"]\n\n'
        "[[sources]]\n"
        'subtitles = "subs"\n'
        "exclude_languages = []\n"
        'work = "Aliases"\n',
        encoding="utf-8",
    )
    db_mixed = preprocess_manifest(manifest=manifest)
    assert [q.text for q in load_all_quotes(db_mixed)] == [
        "简体台词",
        "日本語の台詞です",
    ]

    manifest.write_text(
        'output = "out_exclude_override"\n'
        'include_languages = ["zh-Hans", "ja"]\n\n'
        "[[sources]]\n"
        'subtitles = "subs"\n'
        'exclude_languages = ["ja"]\n'
        'work = "Excluded"\n',
        encoding="utf-8",
    )
    db_excluded = preprocess_manifest(manifest=manifest)
    assert [q.text for q in load_all_quotes(db_excluded)] == ["简体台词"]


def test_preprocess_manifest_language_detection_inheritance_and_empty_error(
    tmp_path: Path,
):
    subs = tmp_path / "unlabeled"
    write_ass_subtitle(
        subs / "Show.E01.ass",
        "等雨停了我们就出发，窗外又下雨了，风把夏天吹回来了。",
    )
    write_ass_subtitle(
        subs / "Show.E02.ass",
        "The quick brown fox jumps over the lazy dog.",
    )
    manifest = tmp_path / "manifest.toml"

    # Top-level language_detection is inherited by sources.
    manifest.write_text(
        'output = "out_content"\n'
        'include_languages = ["zh-Hans"]\n'
        'language_detection = "content"\n\n'
        "[[sources]]\n"
        'subtitles = "unlabeled"\n'
        'work = "Detected"\n',
        encoding="utf-8",
    )
    db_content = preprocess_manifest(manifest=manifest)
    assert [q.text for q in load_all_quotes(db_content)] == [
        "等雨停了我们就出发，窗外又下雨了，风把夏天吹回来了。"
    ]

    # Source-level language_detection overrides the top-level strategy.
    manifest.write_text(
        'output = "out_empty"\n'
        'include_languages = ["zh-Hans"]\n'
        'language_detection = "content"\n\n'
        "[[sources]]\n"
        'subtitles = "unlabeled"\n'
        'language_detection = "filename"\n'
        'work = "Filename Only"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError) as exc_info:
        preprocess_manifest(manifest=manifest)
    message = str(exc_info.value)
    assert "No subtitle files remain after language filtering" in message
    assert "work='Filename Only'" in message
    assert "include_languages=['zh-Hans']" in message
    assert "exclude_languages=[]" in message
    assert "language_detection='filename'" in message
    assert str(subs) in message
    assert not (tmp_path / "out_empty").exists()


def test_language_filter_before_media_matching_and_excluded_reads(
    audio: Path, tmp_path: Path
):
    media_dir = tmp_path / "media"
    media_dir.mkdir()
    shutil.copy(audio, media_dir / "Show.E01.wav")
    subs = tmp_path / "subs"
    selected = write_srt_subtitle(subs / "Show.E01.chs.srt", "Selected line")
    assert selected.is_file()
    # This file has neither a matching media file nor valid subtitle content;
    # being filtered out first must prevent both errors from surfacing.
    (subs / "Show.E02.cht.srt").write_text("not a subtitle", encoding="utf-8")

    output = tmp_path / "filtered-media"
    db_path = preprocess(
        subtitles=subs,
        media=media_dir,
        output=output,
        include_languages=["chs"],
        work="Filtered",
    )
    assert [q.text for q in load_all_quotes(db_path)] == ["Selected line"]


def test_language_filter_preserves_duplicate_check_and_parent_dir_tags(
    tmp_path: Path,
):
    root = tmp_path / "dups"
    write_ass_subtitle(root / "a" / "Show.chs.ass", "First line")
    write_ass_subtitle(root / "b" / "Show.chs.ass", "Second line")
    with pytest.raises(ValueError, match="Duplicate subtitle filename"):
        preprocess(
            subtitles=root,
            output=tmp_path / "dup-out",
            include_languages=["chs"],
        )

    parent_root = tmp_path / "parent_tags"
    write_ass_subtitle(parent_root / "BD_chs" / "Show.ass", "Simplified line")
    write_ass_subtitle(parent_root / "TV_cht" / "Show.ass", "Traditional line")
    db_path = preprocess(
        subtitles=parent_root,
        output=tmp_path / "parent-out",
        include_languages=["chs"],
    )
    assert [q.text for q in load_all_quotes(db_path)] == ["Simplified line"]


def test_preprocess_empty_after_language_filter_error(tmp_path: Path):
    subs = tmp_path / "only_cht"
    write_ass_subtitle(subs / "Show.cht.ass", "繁體台詞")
    output = tmp_path / "out"
    with pytest.raises(ValueError) as exc_info:
        preprocess(
            subtitles=subs,
            output=output,
            include_languages=["chs"],
            exclude_languages=["ja"],
            language_detection="filename",
            work="My Work",
        )
    message = str(exc_info.value)
    assert "No subtitle files remain after language filtering" in message
    assert "work='My Work'" in message
    assert "include_languages=['chs']" in message
    assert "exclude_languages=['ja']" in message
    assert "language_detection='filename'" in message
    assert str(subs) in message
    assert not output.exists()


def test_params_hash_changes_with_language_configuration():
    base = {
        "subtitle_encoding": None,
        "include_styles": None,
        "exclude_styles": None,
        "audio_track": None,
        "audio_mode": None,
        "work": None,
        "episode": None,
    }
    default = _params_hash(**base)
    hashes = {
        default,
        _params_hash(**base, include_languages=["chs"]),
        _params_hash(**base, exclude_languages=["cht"]),
        _params_hash(**base, language_detection="content"),
    }
    assert len(hashes) == 4


def test_expanduser_manifest_and_cli_paths(
    audio: Path, tmp_path: Path, monkeypatch, capsys
):
    home = tmp_path / "home"
    (home / "media").mkdir(parents=True)
    write_srt_subtitle(home / "subs" / "Show.E01.chs.srt", "Expanded path line")
    shutil.copy(audio, home / "media" / "Show.E01.wav")
    monkeypatch.setenv("HOME", str(home))

    manifest = tmp_path / "manifest.toml"
    manifest.write_text(
        'output = "~/catalog"\n\n'
        "[[sources]]\n"
        'subtitles = "~/subs"\n'
        'media = "~/media"\n'
        'work = "Home"\n',
        encoding="utf-8",
    )
    db_path = preprocess_manifest(manifest=manifest)
    assert db_path == (home / "catalog" / CATALOG_DB_FILENAME).resolve()
    assert [q.text for q in load_all_quotes(db_path)] == ["Expanded path line"]

    manifest.write_text(
        'output = "~/catalog-list"\n\n'
        "[[sources]]\n"
        'subtitles = ["~/subs"]\n'
        'media = ["~/media"]\n'
        'work = "Home List"\n',
        encoding="utf-8",
    )
    db_path_list = preprocess_manifest(manifest=manifest)
    assert db_path_list == (home / "catalog-list" / CATALOG_DB_FILENAME).resolve()
    assert [q.text for q in load_all_quotes(db_path_list)] == ["Expanded path line"]

    cli_out = home / "cli-out"
    main(
        [
            "preprocess",
            "--subtitles",
            "~/subs",
            "--media",
            "~/media",
            "--output",
            "~/cli-out",
            "--work",
            "CLI Home",
        ]
    )
    assert (cli_out / CATALOG_DB_FILENAME).is_file()
    assert "Wrote " in capsys.readouterr().out

    home_manifest = home / "manifest.toml"
    home_manifest.write_text(
        '[[sources]]\nsubtitles = "subs"\nwork = "Manifest Home"\n',
        encoding="utf-8",
    )
    main(
        [
            "preprocess",
            "--manifest",
            "~/manifest.toml",
            "--output",
            "~/cli-manifest-out",
        ]
    )
    assert (home / "cli-manifest-out" / CATALOG_DB_FILENAME).is_file()
    capsys.readouterr()

    with pytest.raises(SystemExit) as exit_info:
        main(
            [
                "preprocess",
                "--subtitles",
                "~/missing-subquote.srt",
                "--output",
                str(tmp_path / "missing-out"),
            ]
        )
    assert exit_info.value.code == 2
    err = capsys.readouterr().err
    assert str(home / "missing-subquote.srt") in err
    assert "~" not in err

    with pytest.raises(SystemExit) as exit_info:
        main(
            [
                "preprocess",
                "--subtitles",
                "~/subs",
                "--media",
                "~/missing-media.mkv",
                "--output",
                str(tmp_path / "missing-media-out"),
            ]
        )
    assert exit_info.value.code == 2
    err = capsys.readouterr().err
    assert str(home / "missing-media.mkv") in err
    assert "~" not in err


def test_expanduser_tilde_user_paths_isolated(tmp_path: Path, monkeypatch, capsys):
    real_expanduser = os.path.expanduser
    fake_home = tmp_path / "other-home"

    def fake_expanduser(path: str) -> str:
        if path == "~testuser":
            return str(fake_home)
        return real_expanduser(path)

    monkeypatch.setattr(os.path, "expanduser", fake_expanduser)

    write_srt_subtitle(fake_home / "subs" / "Show.chs.srt", "Tilde user line")
    media_dir = fake_home / "media"
    media_dir.mkdir(parents=True)
    media = media_dir / "Show.chs.mkv"
    media.write_bytes(b"")

    manifest = tmp_path / "manifest.toml"
    manifest.write_text(
        'output = "~testuser/catalog"\n\n'
        "[[sources]]\n"
        'subtitles = "~testuser/subs"\n'
        'work = "Tilde User"\n',
        encoding="utf-8",
    )
    db_path = preprocess_manifest(manifest=manifest)
    assert db_path == (fake_home / "catalog" / CATALOG_DB_FILENAME).resolve()
    assert [q.text for q in load_all_quotes(db_path)] == ["Tilde user line"]

    # Media path expansion also handles ~user directories.
    sub = fake_home / "subs" / "Show.chs.srt"
    pairs = resolve_media_pairs([sub], Path("~testuser/media"))
    assert pairs == [(sub, media.resolve())]

    main(
        [
            "preprocess",
            "--subtitles",
            "~testuser/subs",
            "--output",
            "~testuser/cli-out",
        ]
    )
    assert "Wrote " in capsys.readouterr().out
    assert (fake_home / "cli-out" / CATALOG_DB_FILENAME).is_file()


def test_preprocess_manifest_path_and_language_filters(tmp_path: Path):
    subs = tmp_path / "mixed"
    write_ass_subtitle(subs / "ep01.chs.ass", "简体正片")
    write_ass_subtitle(subs / "ep01.cht.ass", "繁體正片")
    write_ass_subtitle(subs / "Preview" / "ep02.chs.ass", "简体预告")
    write_ass_subtitle(subs / "Bonus" / "pv.chs.ass", "简体特典")
    manifest = tmp_path / "manifest.toml"

    # Top-level path excludes combine with language filtering and are inherited.
    manifest.write_text(
        'output = "out_main"\n'
        'include_languages = ["zh-Hans"]\n'
        'exclude_paths = ["Preview/*", "Bonus/*"]\n\n'
        "[[sources]]\n"
        'subtitles = "mixed"\n'
        'work = "Main"\n',
        encoding="utf-8",
    )
    db_main = preprocess_manifest(manifest=manifest)
    assert {q.text for q in load_all_quotes(db_main)} == {"简体正片"}

    # Source-level exclude_paths overrides the top-level list.
    manifest.write_text(
        'output = "out_override"\n'
        'include_languages = ["zh-Hans"]\n'
        'exclude_paths = ["Preview/*", "Bonus/*"]\n\n'
        "[[sources]]\n"
        'subtitles = "mixed"\n'
        'exclude_paths = ["Preview/*"]\n'
        'work = "Override"\n',
        encoding="utf-8",
    )
    db_override = preprocess_manifest(manifest=manifest)
    assert {q.text for q in load_all_quotes(db_override)} == {
        "简体正片",
        "简体特典",
    }

    # Source-level [] clears the top-level exclude_paths filter.
    manifest.write_text(
        'output = "out_clear_exclude"\n'
        'include_languages = ["zh-Hans"]\n'
        'exclude_paths = ["Preview/*", "Bonus/*"]\n\n'
        "[[sources]]\n"
        'subtitles = "mixed"\n'
        "exclude_paths = []\n"
        'work = "Clear Exclude"\n',
        encoding="utf-8",
    )
    db_clear_exclude = preprocess_manifest(manifest=manifest)
    assert {q.text for q in load_all_quotes(db_clear_exclude)} == {
        "简体正片",
        "简体预告",
        "简体特典",
    }

    # Source-level include_paths overrides the top-level whitelist.
    manifest.write_text(
        'output = "out_include"\n'
        "include_languages = []\n"
        'include_paths = ["Preview/*"]\n\n'
        "[[sources]]\n"
        'subtitles = "mixed"\n'
        'include_paths = ["Bonus/*"]\n'
        'work = "Whitelist"\n',
        encoding="utf-8",
    )
    db_include = preprocess_manifest(manifest=manifest)
    assert {q.text for q in load_all_quotes(db_include)} == {"简体特典"}

    # Source-level [] clears the top-level include_paths whitelist.
    manifest.write_text(
        'output = "out_clear_include"\n'
        "include_languages = []\n"
        'include_paths = ["Preview/*"]\n\n'
        "[[sources]]\n"
        'subtitles = "mixed"\n'
        "include_paths = []\n"
        'work = "Clear Include"\n',
        encoding="utf-8",
    )
    db_clear_include = preprocess_manifest(manifest=manifest)
    assert {q.text for q in load_all_quotes(db_clear_include)} == {
        "简体正片",
        "繁體正片",
        "简体预告",
        "简体特典",
    }


def test_preprocess_include_paths_whitelist_directory(tmp_path: Path):
    subs = tmp_path / "whitelist"
    write_srt_subtitle(subs / "main.srt", "Main episode line")
    write_srt_subtitle(subs / "Season1" / "ep02.srt", "Season episode line")
    write_srt_subtitle(subs / "Preview" / "pv.srt", "Preview line")

    db_path = preprocess(
        subtitles=subs,
        output=tmp_path / "out",
        include_paths=["main.*", "Season1/*"],
    )
    assert {q.text for q in load_all_quotes(db_path)} == {
        "Main episode line",
        "Season episode line",
    }


def test_path_filter_explicit_file_input_uses_basename(tmp_path: Path):
    subtitle = write_srt_subtitle(
        tmp_path / "Web Preview" / "ep01.chs.srt",
        "Explicit entry line",
    )

    # A directory-style pattern does not match an explicit file input.
    db_path = preprocess(
        subtitles=subtitle,
        output=tmp_path / "explicit-ok",
        exclude_paths=["Web Preview/*"],
    )
    assert [q.text for q in load_all_quotes(db_path)] == ["Explicit entry line"]

    db_basename = preprocess(
        subtitles=subtitle,
        output=tmp_path / "explicit-basename",
        include_paths=["ep01.*"],
    )
    assert [q.text for q in load_all_quotes(db_basename)] == ["Explicit entry line"]

    with pytest.raises(ValueError, match="No subtitle files remain"):
        preprocess(
            subtitles=subtitle,
            output=tmp_path / "explicit-excluded",
            exclude_paths=["*.srt"],
        )
    with pytest.raises(ValueError, match="No subtitle files remain"):
        preprocess(
            subtitles=subtitle,
            output=tmp_path / "explicit-not-included",
            include_paths=["Web Preview/*"],
        )


def test_path_filter_runs_before_language_content_detection(
    tmp_path: Path, monkeypatch
):
    from subquote_bot import languages as languages_module

    subs = tmp_path / "before_language"
    main = write_srt_subtitle(
        subs / "main.srt",
        "等雨停了我们就出发，窗外又下雨了，风把夏天吹回来了。",
    )
    preview = subs / "Preview" / "preview.srt"
    preview.parent.mkdir(parents=True)
    preview.write_text("not a valid subtitle", encoding="utf-8")

    calls: list[Path] = []
    real_detect = languages_module.detect_subtitle_content_languages

    def spy_detect(path: Path, encoding: str | None = None) -> set[str]:
        calls.append(path)
        return real_detect(path, encoding=encoding)

    monkeypatch.setattr(
        languages_module, "detect_subtitle_content_languages", spy_detect
    )

    db_path = preprocess(
        subtitles=subs,
        output=tmp_path / "out",
        exclude_paths=["Preview/*"],
        include_languages=["zh-Hans"],
        language_detection="auto",
    )
    assert [q.text for q in load_all_quotes(db_path)] == [
        "等雨停了我们就出发，窗外又下雨了，风把夏天吹回来了。"
    ]
    assert main in calls
    assert preview not in calls


def test_path_filter_uses_visible_relative_path_through_symlink(
    tmp_path: Path,
):
    actual = tmp_path / "actual"
    write_srt_subtitle(actual / "Preview" / "preview.srt", "Preview line")
    write_srt_subtitle(actual / "main.srt", "Main episode line")
    visible = tmp_path / "visible"
    try:
        visible.symlink_to(actual, target_is_directory=True)
    except OSError:
        pytest.skip("Symbolic links are not supported on this platform")

    db_path = preprocess(
        subtitles=visible,
        output=tmp_path / "symlink-out",
        exclude_paths=["Preview/*"],
    )
    assert [q.text for q in load_all_quotes(db_path)] == ["Main episode line"]


def test_path_filter_prevents_duplicate_conflict_for_excluded_file(
    tmp_path: Path,
):
    subs = tmp_path / "dups"
    write_srt_subtitle(subs / "main" / "Show.srt", "Main episode line")
    write_srt_subtitle(subs / "Preview" / "Show.srt", "Preview line")

    with pytest.raises(ValueError, match="Duplicate subtitle filename"):
        preprocess(subtitles=subs, output=tmp_path / "dup-out")

    db_path = preprocess(
        subtitles=subs,
        output=tmp_path / "filtered-out",
        exclude_paths=["Preview/*"],
    )
    assert [q.text for q in load_all_quotes(db_path)] == ["Main episode line"]


def test_preprocess_empty_after_path_filter_error(tmp_path: Path):
    subs = tmp_path / "filtered"
    write_srt_subtitle(subs / "Preview" / "ep01.srt", "Preview line")
    output = tmp_path / "out"
    with pytest.raises(ValueError) as exc_info:
        preprocess(
            subtitles=subs,
            output=output,
            include_paths=["Bonus/*"],
            exclude_paths=["Preview/*"],
            include_languages=["zh-Hans"],
            exclude_languages=["ja"],
            language_detection="content",
            work="Path Work",
        )
    message = str(exc_info.value)
    assert (
        "No subtitle files remain after language filtering and path filtering"
        in message
    )
    assert "work='Path Work'" in message
    assert "include_paths=['Bonus/*']" in message
    assert "exclude_paths=['Preview/*']" in message
    assert "include_languages=['zh-Hans']" in message
    assert "exclude_languages=['ja']" in message
    assert "language_detection='content'" in message
    assert str(subs) in message
    assert not output.exists()


def test_params_hash_changes_with_path_configuration():
    base = {
        "subtitle_encoding": None,
        "include_styles": None,
        "exclude_styles": None,
        "audio_track": None,
        "audio_mode": None,
        "work": None,
        "episode": None,
    }
    default = _params_hash(**base)
    hashes = {
        default,
        _params_hash(**base, include_paths=["Bonus/*"]),
        _params_hash(**base, exclude_paths=["Preview/*"]),
    }
    assert len(hashes) == 3


def test_preprocess_manifest_quote_files_rglob_incremental_and_prune(tmp_path: Path):
    quotes_dir = tmp_path / "quotes" / "show-a"
    (quotes_dir / "nested").mkdir(parents=True)
    (quotes_dir / "ep1.txt").write_text(
        "\ufeff 等雨停了，我们就出发。 \n\n窗外又下雨了。\n等雨停了，我们就出发。\n",
        encoding="utf-8",
    )
    (quotes_dir / "nested" / "ep2.txt").write_text(
        "你听，风把夏天吹回来了。\n", encoding="utf-8"
    )
    manifest = tmp_path / "manifest.toml"
    manifest.write_text(
        'output = "out"\n\n'
        "[[sources]]\n"
        'quote_files = "quotes/show-a"\n'
        'work = "纯文本"\n',
        encoding="utf-8",
    )

    db_path = preprocess_manifest(manifest=manifest)
    assert db_path == (tmp_path / "out" / CATALOG_DB_FILENAME).resolve()
    assert not (tmp_path / "out" / "clips").exists()

    with closing(connect_catalog_db(db_path, read_only=True)) as conn:
        sources = export_catalog_sources(conn)
    assert [source.subtitle_name for source in sources] == [
        "ep1.txt",
        "ep2.txt",
    ]
    assert all(source.work == "纯文本" for source in sources)
    assert all(source.media_name is None for source in sources)
    assert [q.text for q in sources[0].quotes] == [
        "等雨停了，我们就出发。",
        "窗外又下雨了。",
    ]
    assert [q.text for q in sources[1].quotes] == ["你听，风把夏天吹回来了。"]
    for source in sources:
        for quote in source.quotes:
            assert quote.timestamp is None
            assert quote.start_ms is None
            assert quote.end_ms is None
            assert quote.audio_path is None

    # Editing a text file and dropping another source with --prune updates in place.
    (quotes_dir / "ep1.txt").write_text("更新后的台词\n", encoding="utf-8")
    (quotes_dir / "nested" / "ep2.txt").unlink()
    preprocess_manifest(manifest=manifest, prune=True)
    with closing(connect_catalog_db(db_path, read_only=True)) as conn:
        updated = export_catalog_sources(conn)
    assert [source.subtitle_name for source in updated] == ["ep1.txt"]
    assert [quote.text for quote in updated[0].quotes] == ["更新后的台词"]


def test_preprocess_manifest_quote_files_mixed_with_subtitles(tmp_path: Path):
    subtitle = write_srt_subtitle(tmp_path / "subs" / "ep01.srt", "字幕台词")
    quotes_file = tmp_path / "quotes" / "plain.txt"
    quotes_file.parent.mkdir()
    quotes_file.write_text("文本台词\n", encoding="utf-8")
    manifest = tmp_path / "manifest.toml"
    manifest.write_text(
        'output = "out"\n\n'
        "[[sources]]\n"
        'subtitles = "subs"\n'
        'work = "字幕作品"\n\n'
        "[[sources]]\n"
        'quote_files = ["quotes/plain.txt"]\n'
        'work = "文本作品"\n',
        encoding="utf-8",
    )
    db_path = preprocess_manifest(manifest=manifest)
    with closing(connect_catalog_db(db_path, read_only=True)) as conn:
        sources = export_catalog_sources(conn)
    assert [source.subtitle_name for source in sources] == [
        "ep01.srt",
        "plain.txt",
    ]
    assert [quote.text for source in sources for quote in source.quotes] == [
        "字幕台词",
        "文本台词",
    ]
    assert subtitle.is_file()


def test_preprocess_manifest_quote_files_validation_and_duplicates(tmp_path: Path):
    with pytest.raises(ValidationError, match="exactly one"):
        ManifestSource.model_validate({})
    with pytest.raises(ValidationError, match="exactly one"):
        ManifestSource.model_validate(
            {"subtitles": "subs", "quote_files": "quotes.txt"}
        )
    with pytest.raises(ValidationError, match="quote_files must not be empty"):
        ManifestSource.model_validate({"quote_files": []})
    with pytest.raises(ValidationError, match="cannot be used with quote_files"):
        ManifestSource.model_validate(
            {"quote_files": "quotes.txt", "media": "video.mkv"}
        )
    with pytest.raises(ValidationError, match="cannot be used with quote_files"):
        ManifestSource.model_validate(
            {"quote_files": "quotes.txt", "include_styles": ["Default"]}
        )

    a = tmp_path / "a" / "same.txt"
    b = tmp_path / "b" / "same.txt"
    a.parent.mkdir()
    b.parent.mkdir()
    a.write_text("甲\n", encoding="utf-8")
    b.write_text("乙\n", encoding="utf-8")
    manifest = tmp_path / "manifest.toml"
    manifest.write_text(
        'output = "out"\n\n[[sources]]\nquote_files = ["a/same.txt", "b/same.txt"]\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Duplicate quote filename"):
        preprocess_manifest(manifest=manifest)
