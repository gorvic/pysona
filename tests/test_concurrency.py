import asyncio
import inspect
import json
from pathlib import Path

import httpx
import pytest

from pysona import AsyncSona, Sona


@pytest.mark.parametrize("client", [Sona, AsyncSona])
def test_public_concurrency_signature(client: type[Sona] | type[AsyncSona]) -> None:
    parameter = inspect.signature(client.connect).parameters["max_concurrent_jobs"]
    assert parameter.kind == inspect.Parameter.KEYWORD_ONLY
    assert parameter.default == 1


@pytest.mark.parametrize("async_client", [False, True])
@pytest.mark.parametrize(
    ("local", "server", "external", "expected"),
    [(20, 12, 0, 12), (1, 4, 0, 1), (2, 4, 0, 2), (20, 4, 0, 4), (2, 4, 3, 1), (4, 4, 1, 3)],
)
def test_public_concurrency(
    tmp_path: Path, async_client: bool, local: int, server: int, external: int, expected: int
) -> None:
    active: set[str] = set()
    peak = 0
    count = 14

    async def handle(request: httpx.Request) -> httpx.Response:
        nonlocal peak
        path = request.url.path
        if path == "/v1/me":
            return httpx.Response(200, json={"jobs_limit": server, "credits_remaining": 100})
        if path == "/v1/activity":
            ids = active | {f"external-{i}" for i in range(external)}
            return httpx.Response(200, json={"jobs": [{"id": i, "kind": "voice", "status": "processing"} for i in ids]})
        if request.method == "POST":
            job = json.loads(request.content)["client_request_id"]
            active.add(job)
            peak = max(peak, len(active))
            return httpx.Response(202, json={"job_id": job})
        job = path.split("/")[3]
        if path.endswith("/audio"):
            return httpx.Response(200, content=b"mp3")
        # Yield so every admitted worker can submit before any completes.
        await asyncio.sleep(0)
        active.remove(job)
        return httpx.Response(200, json={"status": "done"})

    def queue(client: Sona | AsyncSona) -> None:
        for i in range(count):
            client.enqueue(str(i), f"{i}.mp3")

    async def run() -> None:
        async with AsyncSona.connect(
            "key", max_concurrent_jobs=local, voice="v", save_path=tmp_path, transport=httpx.MockTransport(handle)
        ) as client:
            queue(client)
            assert await client.wait()

    if async_client:
        asyncio.run(run())
    else:
        with Sona.connect(
            "key", max_concurrent_jobs=local, voice="v", save_path=tmp_path, transport=httpx.MockTransport(handle)
        ) as client:
            queue(client)
            assert client.wait()
    assert peak == expected
    assert len(list(tmp_path.glob("*.mp3"))) == count


@pytest.mark.parametrize("async_client", [False, True])
@pytest.mark.parametrize("limit", ["omitted", None, 0, -1, True, False, 1.5, "2", 1])
def test_sequential_without_discovery(tmp_path: Path, async_client: bool, limit: object) -> None:
    calls: list[str] = []
    active: set[str] = set()

    async def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        calls.append(path)
        assert path not in {"/v1/me", "/v1/activity"}
        if request.method == "POST":
            assert not active
            job = json.loads(request.content)["client_request_id"]
            active.add(job)
            return httpx.Response(202, json={"job_id": job})
        if path.endswith("/audio"):
            return httpx.Response(200, content=b"audio")
        await asyncio.sleep(0)
        active.remove(path.split("/")[3])
        return httpx.Response(200, json={"status": "done"})

    options = {} if limit == "omitted" else {"max_concurrent_jobs": limit}

    def queue(client: Sona | AsyncSona) -> None:
        for i in range(3):
            client.enqueue(str(i), f"{i}.mp3")

    async def run() -> None:
        async with AsyncSona.connect(
            "key", voice="v", save_path=tmp_path, transport=httpx.MockTransport(handle), **options
        ) as client:
            queue(client)
            assert await client.wait()

    if async_client:
        asyncio.run(run())
    else:
        with Sona.connect(
            "key", voice="v", save_path=tmp_path, transport=httpx.MockTransport(handle), **options
        ) as client:
            queue(client)
            assert client.wait()
    assert len(calls) == 9
    assert len(list(tmp_path.glob("*.mp3"))) == 3


@pytest.mark.parametrize("async_client", [False, True])
@pytest.mark.parametrize("mode", ["single", "queue", "one_missing"])
def test_single_work_item_bypasses_discovery(tmp_path: Path, async_client: bool, mode: str) -> None:
    calls: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        calls.append(path)
        assert path not in {"/v1/me", "/v1/activity"}
        if request.method == "POST":
            return httpx.Response(202, json={"job_id": "one"})
        if path.endswith("/audio"):
            return httpx.Response(200, content=b"audio")
        return httpx.Response(200, json={"status": "done"})

    def queue(client: Sona | AsyncSona) -> None:
        client.enqueue("text", "new.mp3")
        if mode == "one_missing":
            (tmp_path / "old.mp3").write_bytes(b"old")
            client.enqueue("text", "old.mp3")

    async def run() -> None:
        async with AsyncSona.connect(
            "key", max_concurrent_jobs=10, voice="v", save_path=tmp_path, transport=httpx.MockTransport(handle)
        ) as client:
            if mode == "single":
                assert await client.synthesize("text", "new.mp3")
            else:
                queue(client)
                assert await client.wait()

    if async_client:
        asyncio.run(run())
    else:
        with Sona.connect(
            "key", max_concurrent_jobs=10, voice="v", save_path=tmp_path, transport=httpx.MockTransport(handle)
        ) as client:
            if mode == "single":
                assert client.synthesize("text", "new.mp3")
            else:
                queue(client)
                assert client.wait()
    assert len(calls) == 3
    assert (tmp_path / "new.mp3").read_bytes() == b"audio"


@pytest.mark.parametrize("endpoint", ["/v1/me", "/v1/activity"])
def test_parallel_discovery_error_is_reported(tmp_path: Path, endpoint: str) -> None:
    calls: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        calls.append(path)
        if path == endpoint:
            return httpx.Response(403, json={"detail": "Discovery denied"})
        assert path == "/v1/me"
        return httpx.Response(200, json={"jobs_limit": 4, "credits_remaining": 100})

    with Sona.connect(
        "key", max_concurrent_jobs=2, voice="v", save_path=tmp_path, transport=httpx.MockTransport(handle)
    ) as client:
        client.enqueue("first", "first.mp3")
        client.enqueue("second", "second.mp3")
        result = client.wait()
        assert not result
        assert len(result.errors) == 2
        assert all("Discovery denied" in str(error) for error in result.errors)
    assert calls == (["/v1/me"] if endpoint == "/v1/me" else ["/v1/me", "/v1/activity"])
