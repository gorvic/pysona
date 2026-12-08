"""Offline regression tests for lifecycle and recovery edge cases."""

import asyncio
from pathlib import Path

import httpx
import pytest

from pysona import AsyncSona, Sona, SonaResponseError


@pytest.mark.parametrize("job_id", ["..", "bad/path", "bad%2fpath", "bad\\path"])
def test_invalid_server_job_id_is_typed_failure(tmp_path: Path, job_id: str) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/me":
            return httpx.Response(200, json={"jobs_limit": 1, "credits_remaining": 100})
        if request.url.path == "/v1/activity":
            return httpx.Response(200, json={"jobs": []})
        assert request.method == "POST"
        return httpx.Response(202, json={"job_id": job_id})

    with Sona.connect("key", voice="v", transport=httpx.MockTransport(handle)) as sona:
        request_id = sona.enqueue("text", tmp_path / "a.mp3")
        events = list(sona.events())
        assert len(events) == 1
        assert events[0].status == "failed"
        assert isinstance(events[0].error, SonaResponseError)
        assert events[0].request_id == request_id
        assert sona.finished


def test_close_while_account_in_flight() -> None:
    async def run() -> None:
        started = asyncio.Event()
        stopped = asyncio.Event()

        async def handle(_: httpx.Request) -> httpx.Response:
            started.set()
            try:
                await asyncio.Future()
            finally:
                stopped.set()
            raise AssertionError("Unreachable")

        async with AsyncSona.connect("key", transport=httpx.MockTransport(handle)) as sona:
            task = asyncio.create_task(sona.account())
            await started.wait()
            assert not sona.finished
            with pytest.raises(RuntimeError):
                await sona.account()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert stopped.is_set() and sona.finished

    asyncio.run(run())


def test_close_before_scheduler_starts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        def handle(_: httpx.Request) -> httpx.Response:
            pytest.fail("Cancelled batch must not submit")

        original = asyncio.create_task
        async with AsyncSona.connect("key", voice="v", transport=httpx.MockTransport(handle)) as sona:
            sona.enqueue("text", tmp_path / "a.mp3")
            stream = sona.events()

            def cancel_immediately(coro):
                task = original(coro)
                task.cancel()
                return task

            with monkeypatch.context() as patch:
                patch.setattr(asyncio, "create_task", cancel_immediately)
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(anext(stream), 1)
            assert sona.finished

    asyncio.run(run())


def test_partial_outputs_resume_without_new_submission(tmp_path: Path) -> None:
    posts = 0
    subtitle_attempts = 0

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal posts, subtitle_attempts
        path = request.url.path
        if path == "/v1/me":
            return httpx.Response(200, json={"jobs_limit": 1, "credits_remaining": 100})
        if path == "/v1/activity":
            return httpx.Response(200, json={"jobs": []})
        if request.method == "POST":
            posts += 1
            return httpx.Response(202, json={"job_id": "existing"})
        if path.endswith("/audio"):
            return httpx.Response(200, content=b"audio")
        if path.endswith("/subtitles"):
            subtitle_attempts += 1
            return httpx.Response(404) if subtitle_attempts == 1 else httpx.Response(200, content=b"WEBVTT")
        return httpx.Response(200, json={"status": "done"})

    from pysona import SonaApiError

    with Sona.connect(
        "key", voice="v", save_path=tmp_path, subtitles_format="vtt", transport=httpx.MockTransport(handle)
    ) as sona:
        result = sona.synthesize("text", "a.mp3")
        assert isinstance(result.error, SonaApiError)
        assert result.error.job_id == "existing"
        assert result.error.request_id
        assert (tmp_path / "a.mp3").read_bytes() == b"audio"
        assert not (tmp_path / "a.vtt").exists()
        sona.resume("existing", "a.mp3", overwrite=True)
        assert (tmp_path / "a.vtt").read_bytes() == b"WEBVTT"
        assert posts == 1
