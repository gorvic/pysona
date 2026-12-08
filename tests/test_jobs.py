import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest

from pysona import SonaConnectionError, SonaJobError, _JobRunner, _SpeechRequest, _Transport


def test_lifecycle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        calls: list[str] = []

        async def pause(_: float) -> None:
            return None

        monkeypatch.setattr(asyncio, "sleep", pause)

        def handle(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            calls.append(path)
            if request.method == "POST":
                return httpx.Response(202, json={"job_id": "one"})
            if path.endswith("/audio"):
                return httpx.Response(200, content=b"mp3")
            if path.endswith("/subtitles"):
                assert request.url.params["format"] == "vtt"
                return httpx.Response(200, content=b"WEBVTT")
            return httpx.Response(200, json={"status": "processing" if calls.count(path) == 1 else "done"})

        async with _Transport("key", transport=httpx.MockTransport(handle)) as transport:
            runner = _JobRunner(transport)
            created = await runner.submit(_SpeechRequest(text="Hi", voice="v", client_request_id="id", subtitles=True))
            await runner.wait(created.job_id)
            await runner.download_audio(created.job_id, tmp_path / "a.mp3")
            await runner.download_subtitles(created.job_id, tmp_path / "a.vtt", "vtt")
        assert (tmp_path / "a.mp3").read_bytes() == b"mp3"
        assert (tmp_path / "a.vtt").read_bytes() == b"WEBVTT"
        assert calls.count("/v1/tts") == 1

    asyncio.run(run())


@pytest.mark.parametrize("status", ["error", "canceled", "failed"])
def test_terminal_status(status: str) -> None:
    async def run() -> None:
        async with _Transport(
            "key", transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"status": status}))
        ) as transport:
            with pytest.raises(SonaJobError) as caught:
                await _JobRunner(transport).wait("one")
            assert caught.value.job_id == "one"

    asyncio.run(run())


@pytest.mark.parametrize("recover", [True, False])
def test_interrupted_download(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, recover: bool) -> None:
    class Broken(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield b"partial"
            raise httpx.ReadError("lost")

    async def run() -> None:
        calls = 0

        async def pause(_: float) -> None:
            return None

        monkeypatch.setattr(asyncio, "sleep", pause)

        def handle(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            assert request.method == "GET"
            if recover and calls == 2:
                return httpx.Response(200, content=b"complete")
            return httpx.Response(200, stream=Broken())

        path = tmp_path / "audio.mp3"
        path.write_bytes(b"old")
        async with _Transport("key", transport=httpx.MockTransport(handle)) as transport:
            runner = _JobRunner(transport)
            if recover:
                await runner.download_audio("one", path)
                assert path.read_bytes() == b"complete"
            else:
                with pytest.raises(SonaConnectionError):
                    await runner.download_audio("one", path)
                assert path.read_bytes() == b"old"
        assert list(tmp_path.iterdir()) == [path]

    asyncio.run(run())


def test_poll_deadline() -> None:
    async def run() -> None:
        async with _Transport(
            "key", transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"status": "queued"}))
        ) as transport:
            with pytest.raises(SonaJobError, match="deadline"):
                await _JobRunner(transport, poll_timeout=0.01).wait("one")

    asyncio.run(run())
