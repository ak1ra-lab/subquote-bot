import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from subquote_bot.audio import AudioUploader
from subquote_bot.config import CatalogConfig, Quote


class _BlockingBot:
    id = 123

    def __init__(self, started: asyncio.Event, release: asyncio.Event) -> None:
        self._started = started
        self._release = release

    async def send_voice(self, **kwargs: object) -> object:
        self._started.set()
        await self._release.wait()
        return SimpleNamespace(voice=SimpleNamespace(file_id="file-id"))


def test_cancelled_upload_unblocks_single_flight_waiters(tmp_path: Path) -> None:
    clip = tmp_path / "clip.ogg"
    clip.write_bytes(b"voice-data")
    config = CatalogConfig(
        quotes=(),
        page_size=10,
        upload_chat_id=42,
        cache_path=tmp_path / "cache.sqlite3",
    )
    quote = Quote("hello", clip, "voice", audio_digest="digest")

    async def scenario() -> None:
        started = asyncio.Event()
        release = asyncio.Event()
        uploader = AudioUploader(_BlockingBot(started, release), config)
        try:
            owner = asyncio.create_task(
                uploader.resolve_many([quote], budget_seconds=5)
            )
            await started.wait()
            waiter = asyncio.create_task(
                uploader.resolve_many([quote], budget_seconds=5)
            )
            await asyncio.sleep(0.02)

            owner.cancel()
            with pytest.raises(asyncio.CancelledError):
                await owner
            result = await asyncio.wait_for(waiter, timeout=1)
            assert result == {}
        finally:
            uploader.close()

    asyncio.run(scenario())
