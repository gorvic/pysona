import asyncio
import json
from pathlib import Path

import httpx
import pytest

from pysona import _Event, _JobRunner, _Scheduler, _SpeechRequest, _Transport, _Work


def batch(path: Path, count: int, billing: str = "credits") -> list[_Work]:
    return [
        _Work(
            _SpeechRequest(
                text=str(i),
                voice="v",
                client_request_id=str(i),
                billing_source="payg" if billing == "payg" else "credits",
            ),
            path / f"{i}.mp3",
        )
        for i in range(count)
    ]


@pytest.mark.parametrize(("billing", "limit", "expected"), [("credits", 2, 2), ("payg", 1, 3)])
def test_parallel_order(tmp_path: Path, billing: str, limit: int, expected: int) -> None:
    async def run() -> None:
        active: set[str] = set()
        peak = 0
        events: list[_Event] = []

        async def handle(request: httpx.Request) -> httpx.Response:
            nonlocal peak
            path = request.url.path
            if path == "/v1/me":
                return httpx.Response(200, json={"jobs_limit": limit, "credits_remaining": 100})
            if path == "/v1/activity":
                return httpx.Response(
                    200, json={"jobs": [{"id": i, "kind": "voice", "status": "processing"} for i in active]}
                )
            if request.method == "POST":
                job = json.loads(request.content)["client_request_id"]
                active.add(job)
                peak = max(peak, len(active))
                return httpx.Response(202, json={"job_id": job})
            job = path.split("/")[3]
            if path.endswith("/audio"):
                return httpx.Response(200, content=job.encode())
            await asyncio.sleep(0.015 if job == "0" else 0.003)
            active.remove(job)
            return httpx.Response(200, json={"status": "done"})

        async with _Transport("key", transport=httpx.MockTransport(handle)) as transport:
            scheduler = _Scheduler(transport, _JobRunner(transport), max_concurrent_jobs=3, refresh_interval=0.002)
            assert not await scheduler.run(batch(tmp_path, 5, billing), events.append)
        assert peak == expected
        assert [e.request_id for e in events if e.status == "done"][0] == "1"
        assert len(events) == 10
        assert all((tmp_path / f"{i}.mp3").read_text() == str(i) for i in range(5))

    asyncio.run(run())


def test_external_slot_refresh(tmp_path: Path) -> None:
    async def run() -> None:
        refreshes = 0

        def handle(request: httpx.Request) -> httpx.Response:
            nonlocal refreshes
            path = request.url.path
            if path == "/v1/me":
                return httpx.Response(200, json={"jobs_limit": 1, "credits_remaining": 100})
            if path == "/v1/activity":
                refreshes += 1
                jobs = [{"id": "external", "kind": "voice", "status": "processing"}] if refreshes == 1 else []
                return httpx.Response(200, json={"jobs": jobs})
            if request.method == "POST":
                assert refreshes >= 2
                return httpx.Response(202, json={"job_id": json.loads(request.content)["client_request_id"]})
            if path.endswith("/audio"):
                return httpx.Response(200, content=b"mp3")
            return httpx.Response(200, json={"status": "done"})

        async with _Transport("key", transport=httpx.MockTransport(handle)) as transport:
            scheduler = _Scheduler(transport, _JobRunner(transport), max_concurrent_jobs=2, refresh_interval=0.001)
            assert not await scheduler.run(batch(tmp_path, 2), lambda _: None)

    asyncio.run(run())


def test_failure_drains_accepted_jobs(tmp_path: Path) -> None:
    async def run() -> None:
        submitted: list[str] = []
        events: list[_Event] = []

        async def handle(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path == "/v1/me":
                return httpx.Response(200, json={"jobs_limit": 2, "credits_remaining": 100})
            if path == "/v1/activity":
                return httpx.Response(200, json={"jobs": []})
            if request.method == "POST":
                job = json.loads(request.content)["client_request_id"]
                submitted.append(job)
                return httpx.Response(202, json={"job_id": job})
            if path.endswith("/audio"):
                return httpx.Response(200, content=b"mp3")
            await asyncio.sleep(0.005 if path.endswith("/1") else 0)
            return httpx.Response(200, json={"status": "error" if path.endswith("/0") else "done"})

        async with _Transport("key", transport=httpx.MockTransport(handle)) as transport:
            errors = await _Scheduler(transport, _JobRunner(transport), max_concurrent_jobs=2).run(
                batch(tmp_path, 4), events.append
            )
        assert submitted == ["0", "1", "2", "3"]
        assert len(errors) == 1
        assert (tmp_path / "1.mp3").exists()
        assert {e.request_id for e in events if e.status == "failed"} == {"0"}

    asyncio.run(run())


def test_zero_slot_deadline(tmp_path: Path) -> None:
    async def run() -> None:
        def handle(request: httpx.Request) -> httpx.Response:
            assert request.method == "GET"
            return httpx.Response(
                200, json={"jobs_limit": 0, "credits_remaining": 0} if request.url.path == "/v1/me" else {"jobs": []}
            )

        async with _Transport("key", transport=httpx.MockTransport(handle)) as transport:
            errors = await _Scheduler(
                transport, _JobRunner(transport), max_concurrent_jobs=2, refresh_interval=0.002, admission_timeout=0.01
            ).run(batch(tmp_path, 2), lambda _: None)
        assert "deadline" in str(errors[0])

    asyncio.run(run())


def test_duplicate_preflight(tmp_path: Path) -> None:
    async def run() -> None:
        def handle(_: httpx.Request) -> httpx.Response:
            pytest.fail("No HTTP allowed before successful validation")

        async with _Transport("key", transport=httpx.MockTransport(handle)) as transport:
            item = batch(tmp_path, 1)[0]
            with pytest.raises(ValueError, match="Duplicate"):
                await _Scheduler(transport, _JobRunner(transport)).run([item, item], lambda _: None)

    asyncio.run(run())


def test_local_limit_independent_of_external_slots(tmp_path: Path) -> None:
    async def run() -> None:
        def handle(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path == "/v1/me":
                return httpx.Response(200, json={"jobs_limit": 10, "credits_remaining": 100})
            if path == "/v1/activity":
                return httpx.Response(200, json={"jobs": [{"id": "external", "kind": "voice", "status": "processing"}]})
            if request.method == "POST":
                return httpx.Response(202, json={"job_id": "one"})
            if path.endswith("/audio"):
                return httpx.Response(200, content=b"mp3")
            return httpx.Response(200, json={"status": "done"})

        async with _Transport("key", transport=httpx.MockTransport(handle)) as transport:
            scheduler = _Scheduler(transport, _JobRunner(transport), max_concurrent_jobs=1, admission_timeout=0.1)
            assert not await scheduler.run(batch(tmp_path, 1), lambda _: None)

    asyncio.run(run())


def test_rate_limit_preserves_request(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        bodies: list[bytes] = []
        events: list[_Event] = []

        def handle(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/v1/me":
                return httpx.Response(200, json={"jobs_limit": 1, "credits_remaining": 100})
            if request.url.path == "/v1/activity":
                return httpx.Response(200, json={"jobs": []})
            if request.method == "POST":
                bodies.append(request.content)
                return (
                    httpx.Response(429, headers={"Retry-After": "0"})
                    if len(bodies) == 1
                    else httpx.Response(202, json={"job_id": "one"})
                )
            if request.url.path.endswith("/audio"):
                return httpx.Response(200, content=b"mp3")
            return httpx.Response(200, json={"status": "done"})

        async with _Transport("key", transport=httpx.MockTransport(handle)) as transport:
            # Keep real monotonic time; avoid waiting for the real backoff in this test.
            original = asyncio.sleep

            async def pause(_: float) -> None:
                transport._resume_at = 0
                await original(0)

            monkeypatch.setattr(asyncio, "sleep", pause)
            assert not await _Scheduler(transport, _JobRunner(transport)).run(batch(tmp_path, 1), events.append)
        assert len(bodies) == 2 and bodies[0] == bodies[1]
        assert [event.status for event in events] == ["sent", "done"]

    asyncio.run(run())
