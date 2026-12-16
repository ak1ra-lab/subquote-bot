import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from subquote_bot.cli import main
from subquote_bot.config import Quote, format_quote_text, load_catalog, search_key
from subquote_bot.store import (
    CATALOG_DB_FILENAME,
    QuoteInput,
    export_catalog_sources,
    init_catalog_db,
    inspect_catalog_db,
    list_referenced_audio_paths,
    list_source_summaries,
    list_work_stats,
    open_quote_store,
    optimize_catalog_db,
    prune_sources,
    remove_sources,
    replace_source_quotes,
    verify_catalog,
)


def _quote_input(
    cue_index: int,
    text: str,
    *,
    work: str | None = None,
    episode: str | None = None,
    timestamp: str | None = None,
    start_ms: int | None = None,
    end_ms: int | None = None,
    audio_path: str | None = None,
    audio_digest: str | None = None,
    audio_mode: str | None = None,
) -> QuoteInput:
    display = format_quote_text(text, work=work, episode=episode, timestamp=timestamp)
    return QuoteInput(
        cue_index=cue_index,
        text=text,
        work=work,
        episode=episode,
        timestamp=timestamp,
        start_ms=start_ms,
        end_ms=end_ms,
        audio_path=audio_path,
        audio_digest=audio_digest,
        audio_mode=audio_mode,  # type: ignore[arg-type]
        search_text=search_key(display),
    )


def _seed_sample_db(db_path: Path) -> None:
    with closing(init_catalog_db(db_path)) as conn:
        replace_source_quotes(
            conn,
            subtitle_name="葬送的芙莉莲_ep01.ass",
            subtitle_sha256="sub1",
            media_name="ep01.mkv",
            media_fingerprint="fp1",
            audio_track=0,
            audio_mode="voice",
            params_hash="p1",
            work="葬送的芙莉莲",
            episode="S01E01",
            quotes=[
                _quote_input(
                    1,
                    "收集魔法很有趣",
                    work="葬送的芙莉莲",
                    episode="S01E01",
                    timestamp="00:01:00",
                    start_ms=60000,
                    end_ms=62000,
                    audio_path="clips/aa/aaa.ogg",
                    audio_digest="aaa",
                    audio_mode="voice",
                ),
                _quote_input(
                    2,
                    "如果是勇者辛美尔的话，他一定会这么做的",
                    work="葬送的芙莉莲",
                    episode="S01E01",
                    timestamp="00:05:10",
                    start_ms=310000,
                    end_ms=313000,
                    audio_path="clips/bb/bbb.ogg",
                    audio_digest="bbb",
                    audio_mode="voice",
                ),
                _quote_input(
                    3,
                    'Say "hello-world" AND NOT *star*',
                    work="葬送的芙莉莲",
                    episode="S01E01",
                    timestamp="00:08:00",
                ),
            ],
        )
        replace_source_quotes(
            conn,
            subtitle_name="Bocchi_ep01.ass",
            subtitle_sha256="sub2",
            media_name=None,
            media_fingerprint=None,
            audio_track=None,
            audio_mode=None,
            params_hash="p2",
            work="Bocchi",
            episode="E01",
            quotes=[
                _quote_input(
                    1,
                    "魔法般的吉他独奏",
                    work="Bocchi",
                    episode="E01",
                    timestamp="00:12:00",
                ),
                _quote_input(
                    2,
                    "草，太社恐了",
                    work="Bocchi",
                    episode="E01",
                    timestamp="00:13:00",
                ),
            ],
        )


def test_sqlite_store_cjk_trigram_short_terms_and_fts_escaping(tmp_path: Path):
    db_path = tmp_path / CATALOG_DB_FILENAME
    _seed_sample_db(db_path)

    config_path = tmp_path / "config.json"
    config_path.write_text(
        json.dumps({"quotes_db": CATALOG_DB_FILENAME, "page_size": 2}),
        encoding="utf-8",
    )
    catalog = load_catalog(config_path=config_path)
    assert catalog.quotes == ()
    assert catalog.quotes_db == db_path.resolve()

    with closing(open_quote_store(catalog)) as store:
        assert store.count() == 5
        assert store.audio_count() == 2
        assert store.has_local_audio() is True

        # >= 3 char CJK trigram search
        items, offset = store.search("辛美尔", "", 10)
        assert [i.quote.text for i in items] == [
            "如果是勇者辛美尔的话，他一定会这么做的"
        ]
        assert items[0].quote.audio == (tmp_path / "clips/bb/bbb.ogg").resolve()
        assert items[0].quote.audio_digest == "bbb"
        assert offset == ""

        # Mixed >=3 char + 2 char terms
        items, offset = store.search("芙莉莲 魔法", "", 10)
        assert [i.quote.text for i in items] == ["收集魔法很有趣"]
        assert offset == ""

        # Pure 2-char CJK term (cannot use trigram MATCH directly; uses instr fallback)
        items, offset = store.search("魔法", "", 1)
        assert [i.quote.text for i in items] == ["收集魔法很有趣"]
        assert offset != ""
        page2, offset2 = store.search("魔法", offset, 1)
        assert [i.quote.text for i in page2] == ["魔法般的吉他独奏"]
        assert offset2 == ""

        # Pure 1-char CJK term
        items, _ = store.search("草", "", 10)
        assert [i.quote.text for i in items] == ["草，太社恐了"]

        # FTS5 special syntax characters must be treated literally without error
        items, _ = store.search('"hello-world" *star*', "", 10)
        assert len(items) == 1
        assert "hello-world" in items[0].quote.text
        items, _ = store.search("AND NOT", "", 10)
        assert len(items) == 1

        # Random sampling via empty query
        sample, sample_offset = store.search("   ", "", 3)
        assert len(sample) == 3
        assert len({item.id for item in sample}) == 3
        assert sample_offset == ""


def test_sqlite_store_live_updates_and_sparse_random_sampling(tmp_path: Path):
    db_path = tmp_path / CATALOG_DB_FILENAME
    with closing(init_catalog_db(db_path)) as conn:
        for idx in range(25):
            replace_source_quotes(
                conn,
                subtitle_name=f"show_ep{idx:02d}.ass",
                subtitle_sha256=f"h{idx}",
                media_name=None,
                media_fingerprint=None,
                audio_track=None,
                audio_mode=None,
                params_hash="p",
                work="Show",
                episode=f"E{idx:02d}",
                quotes=[
                    _quote_input(1, f"Line {idx}", work="Show", episode=f"E{idx:02d}")
                ],
            )
        # Create sparse ID gaps by removing most sources
        for idx in range(2, 22):
            remove_sources(conn, subtitle_name=f"show_ep{idx:02d}.ass")

    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({"quotes_db": CATALOG_DB_FILENAME}))
    catalog = load_catalog(config_path=config_path)

    with closing(open_quote_store(catalog)) as store:
        assert store.count() == 5
        sampled = store.random_sample(4)
        assert len(sampled) == 4
        assert len({item.id for item in sampled}) == 4

        # Live WAL update from a separate connection becomes visible immediately
        with closing(init_catalog_db(db_path)) as writer:
            replace_source_quotes(
                writer,
                subtitle_name="show_ep99.ass",
                subtitle_sha256="h99",
                media_name=None,
                media_fingerprint=None,
                audio_track=None,
                audio_mode=None,
                params_hash="p",
                work="Show",
                episode="E99",
                quotes=[
                    _quote_input(1, "全新的热更新台词", work="Show", episode="E99")
                ],
            )

        assert store.count() == 6
        found, _ = store.search("热更新台词", "", 5)
        assert [item.quote.text for item in found] == ["全新的热更新台词"]

        # Replacing an existing source removes stale FTS entries
        with closing(init_catalog_db(db_path)) as writer:
            replace_source_quotes(
                writer,
                subtitle_name="show_ep99.ass",
                subtitle_sha256="h99-v2",
                media_name=None,
                media_fingerprint=None,
                audio_track=None,
                audio_mode=None,
                params_hash="p",
                work="Show",
                episode="E99",
                quotes=[_quote_input(1, "替换后的新台词", work="Show", episode="E99")],
            )

        assert store.search("热更新台词", "", 5) == ([], "")
        found, _ = store.search("替换后的新台词", "", 5)
        assert len(found) == 1


def test_sqlite_store_url_prefix_and_composite_store(tmp_path: Path, capsys):
    db_path = tmp_path / CATALOG_DB_FILENAME
    _seed_sample_db(db_path)

    config_path = tmp_path / "config.json"
    config_path.write_text(
        json.dumps(
            {
                "quotes_db": CATALOG_DB_FILENAME,
                "url_prefix": "https://cdn.example.org/anime/",
                "quotes": ["手写魔法台词"],
            }
        ),
        encoding="utf-8",
    )
    catalog = load_catalog(config_path=config_path)
    assert catalog.quotes == (Quote("手写魔法台词"),)

    with closing(open_quote_store(catalog)) as store:
        assert store.count() == 6
        assert store.audio_count() == 2
        assert store.has_local_audio() is False

        # Paginate across memory store -> sqlite store seamlessly
        page1, offset1 = store.search("魔法", "", 2)
        assert [i.quote.text for i in page1] == ["手写魔法台词", "收集魔法很有趣"]
        assert page1[1].quote.audio == "https://cdn.example.org/anime/clips/aa/aaa.ogg"
        assert page1[1].quote.audio_digest is None
        assert offset1.startswith("d:")

        page2, offset2 = store.search("魔法", offset1, 2)
        assert [i.quote.text for i in page2] == ["魔法般的吉他独奏"]
        assert offset2 == ""

        # Exact-boundary pagination (memory fills page 1 completely, DB has more)
        b1, b_off = store.search("魔法", "", 1)
        assert [i.quote.text for i in b1] == ["手写魔法台词"]
        assert b_off == "d:0"
        b2, b_off2 = store.search("魔法", b_off, 1)
        assert [i.quote.text for i in b2] == ["收集魔法很有趣"]
        assert b_off2.startswith("d:")

        sample = store.random_sample(4)
        assert len(sample) == 4
        assert len({item.id for item in sample}) == 4

    main(["--config", str(config_path), "--check"])
    assert "Quotes: 6, audio: 2" in capsys.readouterr().out


def test_catalog_db_validation_and_management_helpers(tmp_path: Path):
    # Non-catalog sqlite DB is rejected clearly
    upload_cache = tmp_path / "subquote-bot.sqlite3"
    with closing(sqlite3.connect(upload_cache)) as conn:
        conn.execute("CREATE TABLE voice (bot INTEGER, digest TEXT, file_id TEXT)")
        conn.commit()
    with pytest.raises(ValueError, match="not a subquote-bot catalog database"):
        init_catalog_db(upload_cache)
    with pytest.raises(ValueError, match="Unsupported or uninitialized"):
        inspect_catalog_db(upload_cache)

    db_path = tmp_path / CATALOG_DB_FILENAME
    _seed_sample_db(db_path)
    assert inspect_catalog_db(db_path) == (5, 2)

    with closing(init_catalog_db(db_path)) as conn:
        stats = list_work_stats(conn)
        assert [
            (s.work, s.source_count, s.quote_count, s.audio_count) for s in stats
        ] == [
            ("Bocchi", 1, 2, 0),
            ("葬送的芙莉莲", 1, 3, 2),
        ]
        assert list_referenced_audio_paths(conn) == {
            "clips/aa/aaa.ogg",
            "clips/bb/bbb.ogg",
        }

        summaries = list_source_summaries(conn)
        assert [
            (
                s.subtitle_name,
                s.work,
                s.episode,
                s.media_name,
                s.audio_mode,
                s.quote_count,
                s.audio_count,
            )
            for s in summaries
        ] == [
            ("Bocchi_ep01.ass", "Bocchi", "E01", None, None, 2, 0),
            (
                "葬送的芙莉莲_ep01.ass",
                "葬送的芙莉莲",
                "S01E01",
                "ep01.mkv",
                "voice",
                3,
                2,
            ),
        ]
        assert [
            s.subtitle_name for s in list_source_summaries(conn, work="Bocchi")
        ] == ["Bocchi_ep01.ass"]
        assert list_source_summaries(conn, work="Missing") == []

        exported = export_catalog_sources(conn)
        assert [source.work for source in exported] == ["Bocchi", "葬送的芙莉莲"]
        bocchi, frieren = exported
        assert bocchi.subtitle_name == "Bocchi_ep01.ass"
        assert bocchi.quote_count == 2
        assert [quote.text for quote in bocchi.quotes] == [
            "魔法般的吉他独奏",
            "草，太社恐了",
        ]
        assert frieren.media_name == "ep01.mkv"
        assert frieren.audio_track == 0
        assert frieren.audio_mode == "voice"
        assert [quote.text for quote in frieren.quotes] == [
            "收集魔法很有趣",
            "如果是勇者辛美尔的话，他一定会这么做的",
            'Say "hello-world" AND NOT *star*',
        ]
        assert frieren.quotes[0].audio_path == "clips/aa/aaa.ogg"
        assert frieren.quotes[0].audio_digest == "aaa"
        assert frieren.quotes[0].audio_mode == "voice"
        assert frieren.quotes[2].audio_path is None
        assert [s.work for s in export_catalog_sources(conn, work="Bocchi")] == [
            "Bocchi"
        ]
        assert [
            s.subtitle_name
            for s in export_catalog_sources(conn, subtitle_name="葬送的芙莉莲_ep01.ass")
        ] == ["葬送的芙莉莲_ep01.ass"]
        assert export_catalog_sources(conn, work="Missing") == []
        with pytest.raises(ValueError, match="at most one"):
            export_catalog_sources(conn, work="Bocchi", subtitle_name="Bocchi_ep01.ass")

        sources_deleted, quotes_deleted = remove_sources(conn, work="葬送的芙莉莲")
        assert (sources_deleted, quotes_deleted) == (1, 3)
        assert list_referenced_audio_paths(conn) == set()
        optimize_catalog_db(conn)

    assert inspect_catalog_db(db_path) == (2, 0)


def test_store_work_stats_and_random_match_for_all_backends(tmp_path: Path):
    db_path = tmp_path / CATALOG_DB_FILENAME
    _seed_sample_db(db_path)
    config_path = tmp_path / "config.json"
    config_path.write_text(
        json.dumps(
            {
                "quotes_db": CATALOG_DB_FILENAME,
                "quotes": [{"text": "手写魔法台词", "work": "Bocchi"}],
            }
        ),
        encoding="utf-8",
    )
    catalog = load_catalog(config_path=config_path)
    with closing(open_quote_store(catalog)) as store:
        stats = store.work_stats()
        assert [
            (s.work, s.source_count, s.quote_count, s.audio_count) for s in stats
        ] == [
            ("Bocchi", 1, 3, 0),
            ("葬送的芙莉莲", 1, 3, 2),
        ]
        matched = store.random_match("辛美尔")
        assert matched is not None
        assert matched.quote.text == "如果是勇者辛美尔的话，他一定会这么做的"
        matched_memory = store.random_match("手写魔法")
        assert matched_memory is not None
        assert matched_memory.quote.text == "手写魔法台词"
        assert store.random_match("不存在的关键词") is None
        assert store.random_match("  ") is not None

    memory_path = tmp_path / "memory.json"
    memory_path.write_text(
        json.dumps(
            {
                "quotes": [
                    {"text": "第一句", "work": "Alpha"},
                    {"text": "第二句"},
                ]
            }
        ),
        encoding="utf-8",
    )
    with closing(open_quote_store(load_catalog(config_path=memory_path))) as store:
        stats = store.work_stats()
        assert [
            (s.work, s.source_count, s.quote_count, s.audio_count) for s in stats
        ] == [
            ("Alpha", 0, 1, 0),
            (None, 0, 1, 0),
        ]
        matched = store.random_match("第一句")
        assert matched is not None
        assert matched.quote.text == "第一句"
        assert store.random_match("第一句 第二句") is None
        assert store.random_match("") is not None


def test_verify_catalog_checks_clips_counts_orphans_and_fts(tmp_path: Path):
    clip = tmp_path / "clips" / "aa" / "keep.ogg"
    clip.parent.mkdir(parents=True)
    clip.write_bytes(b"clip-data")
    digest = hashlib.sha256(b"clip-data").hexdigest()
    db_path = tmp_path / CATALOG_DB_FILENAME
    with closing(init_catalog_db(db_path)) as conn:
        replace_source_quotes(
            conn,
            subtitle_name="alpha.ass",
            subtitle_sha256="sub",
            media_name="episode.mkv",
            media_fingerprint="fp",
            audio_track=0,
            audio_mode="voice",
            params_hash="params",
            work="Alpha",
            episode="E01",
            quotes=[
                _quote_input(
                    1,
                    "Local clip",
                    work="Alpha",
                    audio_path="clips/aa/keep.ogg",
                    audio_digest=digest,
                    audio_mode="voice",
                ),
                _quote_input(
                    2,
                    "Remote clip",
                    work="Alpha",
                    audio_path="https://cdn.example.org/remote.ogg",
                    audio_digest="remote",
                    audio_mode="voice",
                ),
                _quote_input(3, "Plain text", work="Alpha"),
            ],
        )
        result = verify_catalog(conn, base_dir=tmp_path)
        assert result.ok is True
        assert result.source_count == 1
        assert result.quote_count == 3
        assert result.audio_count == 2
        assert result.checked_clips == 1
        assert result.issues == ()

        conn.execute("UPDATE sources SET quote_count = 99")
        conn.execute("UPDATE quotes SET audio_digest = 'deadbeef' WHERE cue_index = 1")
        conn.execute(
            "UPDATE quotes SET audio_path = 'clips/bb/missing.ogg', audio_digest = NULL "
            "WHERE cue_index = 2"
        )
        conn.commit()
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute(
            "INSERT INTO quotes (source_id, cue_index, text, search_text) "
            "VALUES (999, 1, 'orphan', 'orphan')"
        )
        conn.execute("UPDATE quotes_fts_idx SET term = X'ff'")
        conn.commit()

        broken = verify_catalog(conn, base_dir=tmp_path)
        assert broken.ok is False
        assert broken.checked_clips == 2
        joined = "\n".join(broken.issues)
        assert "FTS5 integrity check failed" in joined
        assert "quote_count mismatch for alpha.ass: recorded 99, actual 3" in joined
        assert "1 quote(s) reference missing sources" in joined
        assert "missing clip clips/bb/missing.ogg" in joined
        assert "audio digest mismatch for clips/aa/keep.ogg" in joined
        assert f"recorded deadbeef, actual {digest}" in joined


def test_prune_sources_keeps_only_listed_names(tmp_path: Path):
    db_path = tmp_path / CATALOG_DB_FILENAME
    _seed_sample_db(db_path)
    with closing(init_catalog_db(db_path)) as conn:
        pruned_sources, pruned_quotes = prune_sources(
            conn, keep_subtitle_names={"Bocchi_ep01.ass"}
        )
        assert (pruned_sources, pruned_quotes) == (1, 3)
        assert prune_sources(conn, keep_subtitle_names={"Bocchi_ep01.ass"}) == (0, 0)
    assert inspect_catalog_db(db_path) == (2, 0)
