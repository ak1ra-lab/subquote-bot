"""Quote catalog storage backends, including SQLite + FTS5 trigram search."""

from __future__ import annotations

import hashlib
import random
import sqlite3
import threading
from collections.abc import Collection, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

from pydantic import HttpUrl

from subquote_bot.config import (
    AudioMode,
    CatalogConfig,
    Quote,
    infer_audio_mode,
    search_key,
)

CATALOG_DB_FILENAME = "catalog.sqlite3"
CATALOG_SCHEMA_VERSION = 1

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS sources (
    id                INTEGER PRIMARY KEY,
    subtitle_name     TEXT    NOT NULL UNIQUE,
    subtitle_sha256   TEXT    NOT NULL,
    media_name        TEXT,
    media_fingerprint TEXT,
    audio_track       INTEGER,
    audio_mode        TEXT,
    params_hash       TEXT    NOT NULL,
    work              TEXT,
    episode           TEXT,
    quote_count       INTEGER NOT NULL DEFAULT 0,
    updated_at        TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sources_work ON sources(work);

CREATE TABLE IF NOT EXISTS quotes (
    id           INTEGER PRIMARY KEY,
    source_id    INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    cue_index    INTEGER NOT NULL,
    text         TEXT    NOT NULL,
    work         TEXT,
    episode      TEXT,
    timestamp    TEXT,
    start_ms     INTEGER,
    end_ms       INTEGER,
    audio_path   TEXT,
    audio_digest TEXT,
    audio_mode   TEXT,
    search_text  TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_quotes_source_id ON quotes(source_id, cue_index);
CREATE INDEX IF NOT EXISTS idx_quotes_audio_digest
    ON quotes(audio_digest) WHERE audio_digest IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_quotes_work ON quotes(work);

CREATE VIRTUAL TABLE IF NOT EXISTS quotes_fts USING fts5(
    search_text,
    content='quotes',
    content_rowid='id',
    tokenize='trigram'
);

CREATE TRIGGER IF NOT EXISTS quotes_ai AFTER INSERT ON quotes BEGIN
    INSERT INTO quotes_fts(rowid, search_text) VALUES (new.id, new.search_text);
END;

CREATE TRIGGER IF NOT EXISTS quotes_ad AFTER DELETE ON quotes BEGIN
    INSERT INTO quotes_fts(quotes_fts, rowid, search_text)
    VALUES ('delete', old.id, old.search_text);
END;

CREATE TRIGGER IF NOT EXISTS quotes_au AFTER UPDATE ON quotes BEGIN
    INSERT INTO quotes_fts(quotes_fts, rowid, search_text)
    VALUES ('delete', old.id, old.search_text);
    INSERT INTO quotes_fts(rowid, search_text) VALUES (new.id, new.search_text);
END;
"""


@dataclass(frozen=True)
class IndexedQuote:
    id: str
    quote: Quote


@dataclass(frozen=True)
class SourceRecord:
    id: int
    subtitle_name: str
    subtitle_sha256: str
    media_name: str | None
    media_fingerprint: str | None
    audio_track: int | None
    audio_mode: AudioMode | None
    params_hash: str
    work: str | None
    episode: str | None
    quote_count: int
    updated_at: str


@dataclass(frozen=True)
class QuoteInput:
    cue_index: int
    text: str
    work: str | None
    episode: str | None
    timestamp: str | None
    start_ms: int | None
    end_ms: int | None
    audio_path: str | None
    audio_digest: str | None
    audio_mode: AudioMode | None
    search_text: str


@dataclass(frozen=True)
class WorkStats:
    work: str | None
    source_count: int
    quote_count: int
    audio_count: int


@dataclass(frozen=True)
class SourceSummary:
    subtitle_name: str
    work: str | None
    episode: str | None
    media_name: str | None
    audio_mode: str | None
    quote_count: int
    audio_count: int
    updated_at: str


@dataclass(frozen=True)
class ExportQuote:
    cue_index: int
    text: str
    work: str | None
    episode: str | None
    timestamp: str | None
    start_ms: int | None
    end_ms: int | None
    audio_path: str | None
    audio_digest: str | None
    audio_mode: str | None
    search_text: str


@dataclass(frozen=True)
class ExportSource:
    subtitle_name: str
    subtitle_sha256: str
    media_name: str | None
    media_fingerprint: str | None
    audio_track: int | None
    audio_mode: str | None
    params_hash: str
    work: str | None
    episode: str | None
    quote_count: int
    updated_at: str
    quotes: tuple[ExportQuote, ...]


@dataclass(frozen=True)
class CatalogGCResult:
    orphan_files: int
    orphan_bytes: int
    deleted: bool


@dataclass(frozen=True)
class CatalogVerifyResult:
    source_count: int
    quote_count: int
    audio_count: int
    checked_clips: int
    issues: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.issues


class QuoteStore(Protocol):
    def count(self) -> int: ...

    def audio_count(self) -> int: ...

    def has_local_audio(self) -> bool: ...

    def random_sample(self, limit: int) -> list[IndexedQuote]: ...

    def random_match(self, query: str) -> IndexedQuote | None: ...

    def work_stats(self) -> list[WorkStats]: ...

    def search(
        self, query: str, offset: str, limit: int
    ) -> tuple[list[IndexedQuote], str]: ...

    def close(self) -> None: ...


def _work_sort_key(work: str | None) -> tuple[int, str]:
    return (1, "") if work is None else (0, work.casefold())


def _configure_connection(conn: sqlite3.Connection, *, read_only: bool) -> None:
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA temp_store = MEMORY")
    if read_only:
        conn.execute("PRAGMA query_only = ON")
    else:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA foreign_keys = ON")


def connect_catalog_db(path: Path, *, read_only: bool = False) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False)
    try:
        _configure_connection(conn, read_only=read_only)
    except Exception:
        conn.close()
        raise
    return conn


def init_catalog_db(path: Path) -> sqlite3.Connection:
    """Create or open a writable catalog database and ensure the schema is current."""
    conn = connect_catalog_db(path, read_only=False)
    try:
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if version == 0:
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            if tables and "quotes" not in tables:
                raise ValueError(
                    f"{path} is not a subquote-bot catalog database "
                    f"(found tables: {', '.join(sorted(tables))})"
                )
            conn.executescript(_SCHEMA_SQL)
            conn.execute(f"PRAGMA user_version = {CATALOG_SCHEMA_VERSION}")
            conn.commit()
        elif version != CATALOG_SCHEMA_VERSION:
            raise ValueError(
                f"Unsupported catalog database schema version {version} in {path} "
                f"(expected {CATALOG_SCHEMA_VERSION})"
            )
    except Exception:
        conn.close()
        raise
    return conn


def inspect_catalog_db(path: Path) -> tuple[int, int]:
    """Validate an existing catalog DB and return (quote_count, audio_count)."""
    if not path.is_file():
        raise ValueError(f"Catalog database not found: {path}")
    with closing(connect_catalog_db(path, read_only=True)) as conn:
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if version != CATALOG_SCHEMA_VERSION:
            raise ValueError(
                f"Unsupported or uninitialized catalog database {path} "
                f"(schema version {version})"
            )
        row = conn.execute(
            "SELECT COUNT(*), SUM(CASE WHEN audio_path IS NOT NULL THEN 1 ELSE 0 END) "
            "FROM quotes"
        ).fetchone()
    total = int(row[0] or 0)
    audio = int(row[1] or 0)
    return total, audio


def get_source(conn: sqlite3.Connection, subtitle_name: str) -> SourceRecord | None:
    row = conn.execute(
        """
        SELECT id, subtitle_name, subtitle_sha256, media_name,
               media_fingerprint, audio_track, audio_mode, params_hash,
               work, episode, quote_count, updated_at
        FROM sources
        WHERE subtitle_name = ?
        """,
        (subtitle_name,),
    ).fetchone()
    if row is None:
        return None
    return SourceRecord(*row)


def existing_source_clips(
    conn: sqlite3.Connection, source_id: int
) -> dict[tuple[int | None, int | None], tuple[str, str]]:
    """Return {(start_ms, end_ms): (audio_path, audio_digest)} for clip reuse."""
    rows = conn.execute(
        """
        SELECT start_ms, end_ms, audio_path, audio_digest
        FROM quotes
        WHERE source_id = ?
          AND audio_path IS NOT NULL
          AND audio_digest IS NOT NULL
        """,
        (source_id,),
    ).fetchall()
    return {
        (start_ms, end_ms): (audio_path, audio_digest)
        for start_ms, end_ms, audio_path, audio_digest in rows
    }


def replace_source_quotes(
    conn: sqlite3.Connection,
    *,
    subtitle_name: str,
    subtitle_sha256: str,
    media_name: str | None,
    media_fingerprint: str | None,
    audio_track: int | None,
    audio_mode: AudioMode | None,
    params_hash: str,
    work: str | None,
    episode: str | None,
    quotes: Sequence[QuoteInput],
) -> int:
    """Atomically insert or replace one source and all of its quotes."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        existing = conn.execute(
            "SELECT id FROM sources WHERE subtitle_name = ?", (subtitle_name,)
        ).fetchone()
        if existing is not None:
            source_id = int(existing[0])
            conn.execute("DELETE FROM quotes WHERE source_id = ?", (source_id,))
            conn.execute(
                """
                UPDATE sources
                SET subtitle_sha256 = ?,
                    media_name = ?,
                    media_fingerprint = ?,
                    audio_track = ?,
                    audio_mode = ?,
                    params_hash = ?,
                    work = ?,
                    episode = ?,
                    quote_count = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    subtitle_sha256,
                    media_name,
                    media_fingerprint,
                    audio_track,
                    audio_mode,
                    params_hash,
                    work,
                    episode,
                    len(quotes),
                    now,
                    source_id,
                ),
            )
        else:
            cursor = conn.execute(
                """
                INSERT INTO sources (
                    subtitle_name, subtitle_sha256, media_name,
                    media_fingerprint, audio_track, audio_mode, params_hash,
                    work, episode, quote_count, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    subtitle_name,
                    subtitle_sha256,
                    media_name,
                    media_fingerprint,
                    audio_track,
                    audio_mode,
                    params_hash,
                    work,
                    episode,
                    len(quotes),
                    now,
                ),
            )
            assert cursor.lastrowid is not None
            source_id = int(cursor.lastrowid)

        conn.executemany(
            """
            INSERT INTO quotes (
                source_id, cue_index, text, work, episode, timestamp,
                start_ms, end_ms, audio_path, audio_digest, audio_mode, search_text
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    source_id,
                    item.cue_index,
                    item.text,
                    item.work,
                    item.episode,
                    item.timestamp,
                    item.start_ms,
                    item.end_ms,
                    item.audio_path,
                    item.audio_digest,
                    item.audio_mode,
                    item.search_text,
                )
                for item in quotes
            ],
        )
    return source_id


def list_work_stats(conn: sqlite3.Connection) -> list[WorkStats]:
    rows = conn.execute(
        """
        SELECT s.work,
               COUNT(DISTINCT s.id) AS source_count,
               COUNT(q.id) AS quote_count,
               SUM(CASE WHEN q.audio_path IS NOT NULL THEN 1 ELSE 0 END) AS audio_count
        FROM sources s
        LEFT JOIN quotes q ON q.source_id = s.id
        GROUP BY s.work
        ORDER BY CASE WHEN s.work IS NULL THEN 1 ELSE 0 END, s.work COLLATE NOCASE
        """
    ).fetchall()
    return [
        WorkStats(
            work=work,
            source_count=int(source_count or 0),
            quote_count=int(quote_count or 0),
            audio_count=int(audio_count or 0),
        )
        for work, source_count, quote_count, audio_count in rows
    ]


def list_source_summaries(
    conn: sqlite3.Connection, *, work: str | None = None
) -> list[SourceSummary]:
    where = ""
    params: list[object] = []
    if work is not None:
        where = "WHERE s.work = ?"
        params.append(work)
    rows = conn.execute(
        f"""
        SELECT s.subtitle_name,
               s.work,
               s.episode,
               s.media_name,
               s.audio_mode,
               COUNT(q.id),
               COALESCE(
                   SUM(CASE WHEN q.audio_path IS NOT NULL THEN 1 ELSE 0 END), 0
               ),
               s.updated_at
        FROM sources s
        LEFT JOIN quotes q ON q.source_id = s.id
        {where}
        GROUP BY s.id
        ORDER BY CASE WHEN s.work IS NULL THEN 1 ELSE 0 END,
                 s.work COLLATE NOCASE,
                 s.subtitle_name COLLATE NOCASE
        """,
        params,
    ).fetchall()
    return [
        SourceSummary(
            subtitle_name=str(subtitle_name),
            work=str(work_name) if work_name is not None else None,
            episode=str(episode) if episode is not None else None,
            media_name=str(media_name) if media_name is not None else None,
            audio_mode=str(audio_mode) if audio_mode is not None else None,
            quote_count=int(quote_count or 0),
            audio_count=int(audio_count or 0),
            updated_at=str(updated_at),
        )
        for (
            subtitle_name,
            work_name,
            episode,
            media_name,
            audio_mode,
            quote_count,
            audio_count,
            updated_at,
        ) in rows
    ]


def export_catalog_sources(
    conn: sqlite3.Connection,
    *,
    work: str | None = None,
    subtitle_name: str | None = None,
) -> list[ExportSource]:
    if work is not None and subtitle_name is not None:
        raise ValueError("Provide at most one of work or subtitle_name")
    clauses: list[str] = []
    params: list[object] = []
    if work is not None:
        clauses.append("s.work = ?")
        params.append(work)
    if subtitle_name is not None:
        clauses.append("s.subtitle_name = ?")
        params.append(subtitle_name)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    ordering = (
        "CASE WHEN s.work IS NULL THEN 1 ELSE 0 END, "
        "s.work COLLATE NOCASE, s.subtitle_name COLLATE NOCASE"
    )
    source_rows = conn.execute(
        f"""
        SELECT s.id, s.subtitle_name, s.subtitle_sha256, s.media_name,
               s.media_fingerprint, s.audio_track, s.audio_mode, s.params_hash,
               s.work, s.episode, s.quote_count, s.updated_at
        FROM sources s
        {where}
        ORDER BY {ordering}
        """,
        params,
    ).fetchall()
    if not source_rows:
        return []

    quote_rows = conn.execute(
        f"""
        SELECT q.source_id, q.cue_index, q.text, q.work, q.episode,
               q.timestamp, q.start_ms, q.end_ms, q.audio_path,
               q.audio_digest, q.audio_mode, q.search_text
        FROM quotes q
        JOIN sources s ON s.id = q.source_id
        {where}
        ORDER BY {ordering}, q.cue_index, q.id
        """,
        params,
    ).fetchall()
    grouped: dict[int, list[ExportQuote]] = {}
    for row in quote_rows:
        source_id = int(row[0])
        grouped.setdefault(source_id, []).append(
            ExportQuote(
                cue_index=int(row[1]),
                text=str(row[2]),
                work=str(row[3]) if row[3] is not None else None,
                episode=str(row[4]) if row[4] is not None else None,
                timestamp=str(row[5]) if row[5] is not None else None,
                start_ms=int(row[6]) if row[6] is not None else None,
                end_ms=int(row[7]) if row[7] is not None else None,
                audio_path=str(row[8]) if row[8] is not None else None,
                audio_digest=str(row[9]) if row[9] is not None else None,
                audio_mode=str(row[10]) if row[10] is not None else None,
                search_text=str(row[11]),
            )
        )

    export_sources: list[ExportSource] = []
    for row in source_rows:
        source_id = int(row[0])
        export_sources.append(
            ExportSource(
                subtitle_name=str(row[1]),
                subtitle_sha256=str(row[2]),
                media_name=str(row[3]) if row[3] is not None else None,
                media_fingerprint=str(row[4]) if row[4] is not None else None,
                audio_track=int(row[5]) if row[5] is not None else None,
                audio_mode=str(row[6]) if row[6] is not None else None,
                params_hash=str(row[7]),
                work=str(row[8]) if row[8] is not None else None,
                episode=str(row[9]) if row[9] is not None else None,
                quote_count=int(row[10]),
                updated_at=str(row[11]),
                quotes=tuple(grouped.get(source_id, ())),
            )
        )
    return export_sources


def remove_sources(
    conn: sqlite3.Connection,
    *,
    work: str | None = None,
    subtitle_name: str | None = None,
) -> tuple[int, int]:
    """Delete matching sources and their quotes. Returns (sources_deleted, quotes_deleted)."""
    if (work is None) == (subtitle_name is None):
        raise ValueError("Provide exactly one of work or subtitle_name")
    with conn:
        if work is not None:
            source_ids = [
                int(row[0])
                for row in conn.execute(
                    "SELECT id FROM sources WHERE work = ?", (work,)
                ).fetchall()
            ]
        else:
            source_ids = [
                int(row[0])
                for row in conn.execute(
                    "SELECT id FROM sources WHERE subtitle_name = ?",
                    (subtitle_name,),
                ).fetchall()
            ]
        if not source_ids:
            return 0, 0
        placeholders = ",".join("?" for _ in source_ids)
        quotes_deleted = conn.execute(
            f"DELETE FROM quotes WHERE source_id IN ({placeholders})", source_ids
        ).rowcount
        sources_deleted = conn.execute(
            f"DELETE FROM sources WHERE id IN ({placeholders})", source_ids
        ).rowcount
    return int(sources_deleted), int(quotes_deleted)


def prune_sources(
    conn: sqlite3.Connection, *, keep_subtitle_names: Collection[str]
) -> tuple[int, int]:
    """Delete sources whose subtitle_name is not in keep_subtitle_names."""
    keep = set(keep_subtitle_names)
    with conn:
        source_ids = [
            int(row[0])
            for row in conn.execute("SELECT id, subtitle_name FROM sources").fetchall()
            if str(row[1]) not in keep
        ]
        if not source_ids:
            return 0, 0
        placeholders = ",".join("?" for _ in source_ids)
        quotes_deleted = conn.execute(
            f"DELETE FROM quotes WHERE source_id IN ({placeholders})", source_ids
        ).rowcount
        sources_deleted = conn.execute(
            f"DELETE FROM sources WHERE id IN ({placeholders})", source_ids
        ).rowcount
    return int(sources_deleted), int(quotes_deleted)


def list_referenced_audio_paths(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute(
        "SELECT DISTINCT audio_path FROM quotes WHERE audio_path IS NOT NULL"
    ).fetchall()
    return {str(row[0]) for row in rows}


def optimize_catalog_db(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT INTO quotes_fts(quotes_fts) VALUES ('optimize')")
    conn.commit()
    conn.execute("VACUUM")


def resolve_catalog_db(target: Path) -> tuple[Path, Path]:
    """Resolve a catalog directory, config file, or sqlite DB to (db_path, base_dir)."""
    resolved = target.resolve()
    if resolved.is_dir():
        db_path = resolved / CATALOG_DB_FILENAME
        if not db_path.is_file():
            raise ValueError(f"Catalog database not found: {db_path}")
        return db_path, resolved
    if not resolved.exists():
        raise ValueError(f"Catalog path not found: {resolved}")
    if resolved.suffix.lower() in {".sqlite", ".sqlite3", ".db"}:
        return resolved, resolved.parent

    from subquote_bot.config import _load_catalog_settings

    settings = _load_catalog_settings(resolved)
    if settings.quotes_db is None:
        raise ValueError(f"{resolved} does not configure quotes_db")
    db_path = (resolved.parent / settings.quotes_db).resolve()
    if not db_path.is_file():
        raise ValueError(f"Catalog database not found: {db_path}")
    return db_path, resolved.parent


def gc_catalog_clips(
    conn: sqlite3.Connection,
    *,
    base_dir: Path,
    dry_run: bool = False,
) -> CatalogGCResult:
    """Find (and optionally delete) files under clips/ unreferenced by quotes."""
    clips_dir = base_dir / "clips"
    if not clips_dir.is_dir():
        return CatalogGCResult(orphan_files=0, orphan_bytes=0, deleted=not dry_run)

    referenced: set[Path] = set()
    for audio_path in list_referenced_audio_paths(conn):
        parts = urlsplit(audio_path)
        if parts.scheme in {"http", "https"}:
            continue
        path = Path(audio_path)
        resolved = path.resolve() if path.is_absolute() else (base_dir / path).resolve()
        referenced.add(resolved)

    orphan_files = 0
    orphan_bytes = 0
    for file_path in sorted(clips_dir.rglob("*")):
        if not file_path.is_file():
            continue
        if file_path.resolve() in referenced:
            continue
        orphan_files += 1
        orphan_bytes += file_path.stat().st_size
        if not dry_run:
            file_path.unlink(missing_ok=True)

    if not dry_run:
        # Remove empty subdirectories (bottom-up) and clips/ itself if empty.
        for directory in sorted(
            (p for p in clips_dir.rglob("*") if p.is_dir()),
            key=lambda p: len(p.parts),
            reverse=True,
        ):
            try:
                directory.rmdir()
            except OSError:
                pass
        try:
            clips_dir.rmdir()
        except OSError:
            pass

    return CatalogGCResult(
        orphan_files=orphan_files,
        orphan_bytes=orphan_bytes,
        deleted=not dry_run,
    )


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_catalog(conn: sqlite3.Connection, *, base_dir: Path) -> CatalogVerifyResult:
    """Check database integrity, FTS index, source counts, and local clip files."""
    issues: list[str] = []
    source_count = int(conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0])
    totals = conn.execute(
        "SELECT COUNT(*), "
        "COALESCE(SUM(CASE WHEN audio_path IS NOT NULL THEN 1 ELSE 0 END), 0) "
        "FROM quotes"
    ).fetchone()
    quote_count = int(totals[0] or 0)
    audio_count = int(totals[1] or 0)

    integrity_rows = conn.execute("PRAGMA integrity_check").fetchall()
    integrity = [str(row[0]) for row in integrity_rows]
    if integrity != ["ok"]:
        issues.append("SQLite integrity check failed: " + "; ".join(integrity))

    try:
        conn.execute("INSERT INTO quotes_fts(quotes_fts) VALUES ('integrity-check')")
    except sqlite3.DatabaseError as exc:
        issues.append(f"FTS5 integrity check failed: {exc}")
    finally:
        if conn.in_transaction:
            conn.rollback()

    mismatch_rows = conn.execute(
        """
        SELECT s.subtitle_name, s.quote_count, COUNT(q.id)
        FROM sources s
        LEFT JOIN quotes q ON q.source_id = s.id
        GROUP BY s.id
        HAVING s.quote_count != COUNT(q.id)
        ORDER BY s.subtitle_name COLLATE NOCASE
        """
    ).fetchall()
    for subtitle_name, recorded, actual in mismatch_rows:
        issues.append(
            f"quote_count mismatch for {subtitle_name}: "
            f"recorded {int(recorded)}, actual {int(actual)}"
        )

    orphan_quotes = int(
        conn.execute(
            """
            SELECT COUNT(*)
            FROM quotes q
            LEFT JOIN sources s ON s.id = q.source_id
            WHERE s.id IS NULL
            """
        ).fetchone()[0]
    )
    if orphan_quotes:
        issues.append(f"{orphan_quotes} quote(s) reference missing sources")

    clip_rows = conn.execute(
        """
        SELECT s.subtitle_name, q.cue_index, q.audio_path, q.audio_digest
        FROM quotes q
        LEFT JOIN sources s ON s.id = q.source_id
        WHERE q.audio_path IS NOT NULL
        ORDER BY q.id
        """
    ).fetchall()
    clip_paths: set[Path] = set()
    clip_digests: dict[Path, str] = {}
    reported_paths: set[Path] = set()
    reported_mismatches: set[tuple[Path, str, str]] = set()
    for subtitle_name, cue_index, audio_path_value, audio_digest_value in clip_rows:
        audio_path = str(audio_path_value)
        if urlsplit(audio_path).scheme in {"http", "https"}:
            continue
        path = Path(audio_path)
        resolved = path.resolve() if path.is_absolute() else (base_dir / path).resolve()
        clip_paths.add(resolved)
        source_label = (
            f"{subtitle_name} cue {cue_index}"
            if subtitle_name is not None
            else f"cue {cue_index}"
        )
        if resolved not in clip_digests:
            if resolved in reported_paths:
                continue
            if not resolved.is_file():
                reported_paths.add(resolved)
                issues.append(
                    f"missing clip {audio_path} (referenced by {source_label})"
                )
                continue
            try:
                clip_digests[resolved] = _file_sha256(resolved)
            except OSError as exc:
                reported_paths.add(resolved)
                issues.append(
                    f"unreadable clip {audio_path}: {exc} "
                    f"(referenced by {source_label})"
                )
                continue
        expected = str(audio_digest_value) if audio_digest_value is not None else None
        if expected is not None:
            actual_digest = clip_digests[resolved]
            if actual_digest != expected:
                mismatch_key = (resolved, expected, actual_digest)
                if mismatch_key not in reported_mismatches:
                    reported_mismatches.add(mismatch_key)
                    issues.append(
                        f"audio digest mismatch for {audio_path} "
                        f"({source_label}): recorded {expected}, "
                        f"actual {actual_digest}"
                    )

    return CatalogVerifyResult(
        source_count=source_count,
        quote_count=quote_count,
        audio_count=audio_count,
        checked_clips=len(clip_paths),
        issues=tuple(issues),
    )


def _fts_quote(term: str) -> str:
    return '"' + term.replace('"', '""') + '"'


def _parse_cursor(offset: str) -> int:
    return int(offset) if offset.isdecimal() and len(offset) <= 18 else 0


def _resolve_db_audio(
    audio_path: str | None,
    audio_digest: str | None,
    audio_mode: AudioMode | None,
    *,
    base_dir: Path,
    url_prefix: str | None,
    default_audio_mode: AudioMode | None,
) -> tuple[str | Path | None, AudioMode | None, str | None]:
    if audio_path is None:
        return None, None, None

    parts = urlsplit(audio_path)
    if parts.scheme in {"http", "https"}:
        resolved_mode = infer_audio_mode(audio_path, audio_mode or default_audio_mode)
        return audio_path, resolved_mode, None

    if url_prefix is not None:
        url = str(HttpUrl(f"{url_prefix.rstrip('/')}/{audio_path.lstrip('/')}"))
        resolved_mode = infer_audio_mode(url, audio_mode or default_audio_mode)
        return url, resolved_mode, None

    path = Path(audio_path)
    resolved_path = (
        path.resolve() if path.is_absolute() else (base_dir / path).resolve()
    )
    resolved_mode = infer_audio_mode(resolved_path, audio_mode or default_audio_mode)
    return resolved_path, resolved_mode, audio_digest


class MemoryQuoteStore:
    """In-memory quote store for small hand-written catalogs."""

    def __init__(self, quotes: Sequence[Quote], *, id_prefix: str = "") -> None:
        self._entries: list[tuple[str, IndexedQuote]] = [
            (
                search_key(quote.display_text),
                IndexedQuote(id=f"{id_prefix}{index}", quote=quote),
            )
            for index, quote in enumerate(quotes)
        ]
        self._audio_count = sum(quote.audio is not None for quote in quotes)
        self._has_local_audio = any(isinstance(quote.audio, Path) for quote in quotes)

    def count(self) -> int:
        return len(self._entries)

    def audio_count(self) -> int:
        return self._audio_count

    def has_local_audio(self) -> bool:
        return self._has_local_audio

    def random_sample(self, limit: int) -> list[IndexedQuote]:
        if limit <= 0 or not self._entries:
            return []
        sample = random.sample(self._entries, min(limit, len(self._entries)))
        return [entry for _, entry in sample]

    def random_match(self, query: str) -> IndexedQuote | None:
        terms = list(dict.fromkeys(search_key(query).split()))
        if not terms:
            sample = self.random_sample(1)
            return sample[0] if sample else None
        matches = [
            entry for key, entry in self._entries if all(term in key for term in terms)
        ]
        return random.choice(matches) if matches else None

    def work_stats(self) -> list[WorkStats]:
        grouped: dict[str | None, list[int]] = {}
        for _, entry in self._entries:
            counts = grouped.setdefault(entry.quote.work, [0, 0])
            counts[0] += 1
            if entry.quote.audio is not None:
                counts[1] += 1
        return [
            WorkStats(
                work=work,
                source_count=0,
                quote_count=counts[0],
                audio_count=counts[1],
            )
            for work, counts in sorted(
                grouped.items(), key=lambda item: _work_sort_key(item[0])
            )
        ]

    def search(
        self, query: str, offset: str, limit: int
    ) -> tuple[list[IndexedQuote], str]:
        if limit <= 0:
            return [], ""
        terms = search_key(query).split()
        if not terms:
            return self.random_sample(limit), ""

        start = int(offset) if offset.isdecimal() and len(offset) <= 16 else 0
        stop = start + limit
        page: list[IndexedQuote] = []
        matched = 0
        for text, indexed in self._entries:
            if all(term in text for term in terms):
                if matched >= start:
                    page.append(indexed)
                    if len(page) > limit:
                        break
                matched += 1
        return page[:limit], str(stop) if len(page) > limit else ""

    def close(self) -> None:
        return None


class SqliteQuoteStore:
    """SQLite + FTS5 trigram store supporting 300k+ quotes with O(1) random sampling."""

    def __init__(
        self,
        db_path: Path,
        *,
        base_dir: Path,
        url_prefix: str | None = None,
        audio_mode: AudioMode | None = None,
        id_prefix: str = "q:",
    ) -> None:
        self._db_path = db_path
        self._base_dir = base_dir
        self._url_prefix = url_prefix
        self._audio_mode = audio_mode
        self._id_prefix = id_prefix
        self._lock = threading.Lock()
        self._conn = connect_catalog_db(db_path, read_only=True)
        self._cached_version: int | None = None
        self._cached_count: int = 0
        self._cached_min_id: int | None = None
        self._cached_max_id: int | None = None

    def _row_to_indexed(self, row: tuple[object, ...]) -> IndexedQuote:
        (
            row_id,
            text,
            work,
            episode,
            timestamp,
            audio_path,
            audio_digest,
            audio_mode,
        ) = row
        parsed_mode: AudioMode | None = (
            "voice"
            if audio_mode == "voice"
            else ("audio" if audio_mode == "audio" else None)
        )
        audio, resolved_mode, digest = _resolve_db_audio(
            audio_path if isinstance(audio_path, str) else None,
            audio_digest if isinstance(audio_digest, str) else None,
            parsed_mode,
            base_dir=self._base_dir,
            url_prefix=self._url_prefix,
            default_audio_mode=self._audio_mode,
        )
        return IndexedQuote(
            id=f"{self._id_prefix}{row_id}",
            quote=Quote(
                text=str(text),
                audio=audio,
                audio_mode=resolved_mode,
                work=str(work) if work is not None else None,
                episode=str(episode) if episode is not None else None,
                timestamp=str(timestamp) if timestamp is not None else None,
                audio_digest=digest,
            ),
        )

    def _refresh_bounds_locked(self) -> tuple[int, int | None, int | None]:
        version = int(self._conn.execute("PRAGMA data_version").fetchone()[0])
        if version != self._cached_version:
            bounds = self._conn.execute(
                "SELECT MIN(id), MAX(id) FROM quotes"
            ).fetchone()
            min_id = int(bounds[0]) if bounds[0] is not None else None
            max_id = int(bounds[1]) if bounds[1] is not None else None
            if min_id is None:
                total = 0
            else:
                count_row = self._conn.execute(
                    "SELECT SUM(quote_count) FROM sources"
                ).fetchone()
                total = int(count_row[0] or 0)
                if total == 0:
                    total = int(
                        self._conn.execute("SELECT COUNT(*) FROM quotes").fetchone()[0]
                    )
            self._cached_version = version
            self._cached_count = total
            self._cached_min_id = min_id
            self._cached_max_id = max_id
        return self._cached_count, self._cached_min_id, self._cached_max_id

    def count(self) -> int:
        with self._lock:
            total, _, _ = self._refresh_bounds_locked()
            return total

    def audio_count(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) FROM quotes WHERE audio_path IS NOT NULL"
            ).fetchone()
            return int(row[0] or 0)

    def has_local_audio(self) -> bool:
        if self._url_prefix is not None:
            return False
        with self._lock:
            row = self._conn.execute(
                """
                SELECT 1
                FROM quotes
                WHERE audio_path IS NOT NULL
                  AND audio_path NOT LIKE 'http://%'
                  AND audio_path NOT LIKE 'https://%'
                LIMIT 1
                """
            ).fetchone()
            return row is not None

    def work_stats(self) -> list[WorkStats]:
        with self._lock:
            return list_work_stats(self._conn)

    def random_sample(self, limit: int) -> list[IndexedQuote]:
        if limit <= 0:
            return []
        with self._lock:
            total, min_id, max_id = self._refresh_bounds_locked()
            if total == 0 or min_id is None or max_id is None:
                return []

            target = min(limit, total)
            if total <= target:
                rows = self._conn.execute(
                    """
                    SELECT id, text, work, episode, timestamp,
                           audio_path, audio_digest, audio_mode
                    FROM quotes
                    """
                ).fetchall()
                random.shuffle(rows)
                return [self._row_to_indexed(row) for row in rows[:target]]

            span = max_id - min_id + 1
            density = total / span
            picked: dict[int, tuple[object, ...]] = {}

            if density >= 0.05:
                batch_size = min(span, max(target * 2, int(target / density * 1.5) + 4))
                batch_size = min(batch_size, 500)
                tried: set[int] = set()
                for _ in range(4):
                    remaining = target - len(picked)
                    if remaining <= 0:
                        break
                    need = min(batch_size, span - len(tried))
                    if need <= 0:
                        break
                    candidates: list[int] = []
                    attempts = 0
                    while len(candidates) < need and attempts < need * 4:
                        candidate = random.randint(min_id, max_id)
                        attempts += 1
                        if candidate not in tried:
                            tried.add(candidate)
                            candidates.append(candidate)
                    if not candidates:
                        break
                    placeholders = ",".join("?" for _ in candidates)
                    rows = self._conn.execute(
                        f"""
                        SELECT id, text, work, episode, timestamp,
                               audio_path, audio_digest, audio_mode
                        FROM quotes
                        WHERE id IN ({placeholders})
                        """,
                        candidates,
                    ).fetchall()
                    random.shuffle(rows)
                    for row in rows:
                        row_id = int(row[0])
                        if row_id not in picked:
                            picked[row_id] = row
                            if len(picked) >= target:
                                break

            if len(picked) < target:
                remaining = target - len(picked)
                if picked:
                    placeholders = ",".join("?" for _ in picked)
                    rows = self._conn.execute(
                        f"""
                        SELECT id, text, work, episode, timestamp,
                               audio_path, audio_digest, audio_mode
                        FROM quotes
                        WHERE id NOT IN ({placeholders})
                        ORDER BY RANDOM()
                        LIMIT ?
                        """,
                        [*picked.keys(), remaining],
                    ).fetchall()
                else:
                    rows = self._conn.execute(
                        """
                        SELECT id, text, work, episode, timestamp,
                               audio_path, audio_digest, audio_mode
                        FROM quotes
                        ORDER BY RANDOM()
                        LIMIT ?
                        """,
                        (remaining,),
                    ).fetchall()
                for row in rows:
                    picked[int(row[0])] = row

            selected = list(picked.values())
            random.shuffle(selected)
            return [self._row_to_indexed(row) for row in selected[:target]]

    def search(
        self, query: str, offset: str, limit: int
    ) -> tuple[list[IndexedQuote], str]:
        if limit <= 0:
            return [], ""
        terms = list(dict.fromkeys(search_key(query).split()))
        if not terms:
            return self.random_sample(limit), ""

        last_id = _parse_cursor(offset)
        long_terms = [term for term in terms if len(term) >= 3]
        instr_clauses = " AND ".join("instr(q.search_text, ?) > 0" for _ in terms)

        with self._lock:
            if long_terms:
                match_expr = " ".join(_fts_quote(term) for term in long_terms)
                sql = (
                    "SELECT q.id, q.text, q.work, q.episode, q.timestamp, "
                    "       q.audio_path, q.audio_digest, q.audio_mode "
                    "FROM quotes_fts "
                    "JOIN quotes q ON q.id = quotes_fts.rowid "
                    "WHERE quotes_fts MATCH ? "
                    "  AND quotes_fts.rowid > ? "
                    f"  AND {instr_clauses} "
                    "ORDER BY quotes_fts.rowid ASC "
                    "LIMIT ?"
                )
                params: list[object] = [match_expr, last_id, *terms, limit + 1]
            else:
                sql = (
                    "SELECT q.id, q.text, q.work, q.episode, q.timestamp, "
                    "       q.audio_path, q.audio_digest, q.audio_mode "
                    "FROM quotes q "
                    "WHERE q.id > ? "
                    f"  AND {instr_clauses} "
                    "ORDER BY q.id ASC "
                    "LIMIT ?"
                )
                params = [last_id, *terms, limit + 1]
            rows = self._conn.execute(sql, params).fetchall()

        has_more = len(rows) > limit
        page_rows = rows[:limit]
        next_offset = str(page_rows[-1][0]) if has_more and page_rows else ""
        return [self._row_to_indexed(row) for row in page_rows], next_offset

    def random_match(self, query: str) -> IndexedQuote | None:
        terms = list(dict.fromkeys(search_key(query).split()))
        if not terms:
            sample = self.random_sample(1)
            return sample[0] if sample else None

        long_terms = [term for term in terms if len(term) >= 3]
        instr_clauses = " AND ".join("instr(q.search_text, ?) > 0" for _ in terms)
        with self._lock:
            if long_terms:
                match_expr = " ".join(_fts_quote(term) for term in long_terms)
                sql = (
                    "SELECT q.id, q.text, q.work, q.episode, q.timestamp, "
                    "       q.audio_path, q.audio_digest, q.audio_mode "
                    "FROM quotes_fts "
                    "JOIN quotes q ON q.id = quotes_fts.rowid "
                    "WHERE quotes_fts MATCH ? "
                    f"  AND {instr_clauses} "
                    "ORDER BY RANDOM() LIMIT 1"
                )
                params: list[object] = [match_expr, *terms]
            else:
                sql = (
                    "SELECT q.id, q.text, q.work, q.episode, q.timestamp, "
                    "       q.audio_path, q.audio_digest, q.audio_mode "
                    "FROM quotes q "
                    f"WHERE {instr_clauses} "
                    "ORDER BY RANDOM() LIMIT 1"
                )
                params = [*terms]
            row = self._conn.execute(sql, params).fetchone()
        return self._row_to_indexed(row) if row is not None else None

    def close(self) -> None:
        with self._lock:
            self._conn.close()


class CompositeQuoteStore:
    """Combines an in-memory quote list with a SQLite catalog database."""

    def __init__(self, memory: MemoryQuoteStore, sqlite: SqliteQuoteStore) -> None:
        self._memory = memory
        self._sqlite = sqlite

    def count(self) -> int:
        return self._memory.count() + self._sqlite.count()

    def audio_count(self) -> int:
        return self._memory.audio_count() + self._sqlite.audio_count()

    def has_local_audio(self) -> bool:
        return self._memory.has_local_audio() or self._sqlite.has_local_audio()

    def work_stats(self) -> list[WorkStats]:
        merged: dict[str | None, list[int]] = {}
        for item in (*self._memory.work_stats(), *self._sqlite.work_stats()):
            counts = merged.setdefault(item.work, [0, 0, 0])
            counts[0] += item.source_count
            counts[1] += item.quote_count
            counts[2] += item.audio_count
        return [
            WorkStats(
                work=work,
                source_count=counts[0],
                quote_count=counts[1],
                audio_count=counts[2],
            )
            for work, counts in sorted(
                merged.items(), key=lambda item: _work_sort_key(item[0])
            )
        ]

    def random_match(self, query: str) -> IndexedQuote | None:
        if not search_key(query).split():
            sample = self.random_sample(1)
            return sample[0] if sample else None
        candidates = [
            item
            for item in (
                self._memory.random_match(query),
                self._sqlite.random_match(query),
            )
            if item is not None
        ]
        return random.choice(candidates) if candidates else None

    def random_sample(self, limit: int) -> list[IndexedQuote]:
        mem_count = self._memory.count()
        db_count = self._sqlite.count()
        total = mem_count + db_count
        if limit <= 0 or total == 0:
            return []

        target = min(limit, total)
        k_mem = 0
        rem_mem = mem_count
        rem_total = total
        for _ in range(target):
            if random.randrange(rem_total) < rem_mem:
                k_mem += 1
                rem_mem -= 1
            rem_total -= 1
        k_db = target - k_mem

        items = self._memory.random_sample(k_mem) + self._sqlite.random_sample(k_db)
        random.shuffle(items)
        return items

    def search(
        self, query: str, offset: str, limit: int
    ) -> tuple[list[IndexedQuote], str]:
        if limit <= 0:
            return [], ""
        if not search_key(query).split():
            return self.random_sample(limit), ""

        if offset.startswith("d:"):
            db_items, db_next = self._sqlite.search(query, offset[2:], limit)
            return db_items, f"d:{db_next}" if db_next else ""

        mem_offset = offset[2:] if offset.startswith("m:") else offset
        mem_items, mem_next = self._memory.search(query, mem_offset, limit)
        if mem_next:
            return mem_items, f"m:{mem_next}"

        remaining = limit - len(mem_items)
        if remaining == 0:
            probe, _ = self._sqlite.search(query, "", 1)
            return mem_items, "d:0" if probe else ""

        db_items, db_next = self._sqlite.search(query, "", remaining)
        combined = mem_items + db_items
        return combined, f"d:{db_next}" if db_next else ""

    def close(self) -> None:
        self._memory.close()
        self._sqlite.close()


def open_quote_store(config: CatalogConfig) -> QuoteStore:
    """Create the appropriate QuoteStore for a loaded CatalogConfig."""
    if config.quotes_db is None:
        return MemoryQuoteStore(config.quotes)

    base_dir = config.base_dir or config.quotes_db.parent
    sqlite_store = SqliteQuoteStore(
        config.quotes_db,
        base_dir=base_dir,
        url_prefix=config.url_prefix,
        audio_mode=config.audio_mode,
        id_prefix="q:",
    )
    if not config.quotes:
        return sqlite_store
    memory_store = MemoryQuoteStore(config.quotes, id_prefix="m:")
    return CompositeQuoteStore(memory_store, sqlite_store)
