import asyncio
import json
from pathlib import Path

import httpx
import pytest

from pysona import AsyncSona, Sona


def mock_api(calls: list[httpx.Request], *, fail: bool = False) -> httpx.MockTransport:
    async def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        path = request.url.path
        if path == "/v1/me":
            return httpx.Response(200, json={"jobs_limit": 3, "credits_remaining": 100})
        if path == "/v1/activity":
            return httpx.Response(200, json={"jobs": []})
        if request.method == "POST":
            data = json.loads(request.content)
            if fail and data["text"] == "bad":
                return httpx.Response(422, text="bad text")
            return httpx.Response(202, json={"job_id": data["client_request_id"]})
        if path.endswith("/audio"):
            return httpx.Response(200, content=b"audio")
        if path.endswith("/subtitles"):
            return httpx.Response(200, content=b"subtitles")
        await asyncio.sleep(0.001)
        return httpx.Response(200, json={"status": "done"})

    return httpx.MockTransport(handle)


def test_sync_events_and_defaults(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []
    with Sona.connect("key", voice="default", language="uk", transport=mock_api(calls)) as sona:
        job = sona.enqueue("first", tmp_path / "1.mp3", subtitles=tmp_path / "1.vtt")
        sona.enqueue("second", tmp_path / "2.mp3", voice="other", language="en")
        assert not calls and not sona.finished
        events = list(sona.events())
        assert sona.finished
        assert any(e.job_id == job and e.request_id == job for e in events)
        assert len(events) == 4
        assert {e.status for e in events} == {"sent", "done"}
        assert (tmp_path / "1.vtt").read_bytes() == b"subtitles"
        payloads = [json.loads(r.content) for r in calls if r.method == "POST"]
        assert [(p["voice"], p["language"]) for p in payloads] == [("default", "uk"), ("other", "en")]
        sona.enqueue("third", tmp_path / "3.mp3")
        sona.wait()
        assert sona.finished
        assert sona.account().jobs_limit == 3
    assert (tmp_path / "3.mp3").read_bytes() == b"audio"


def test_validate_whole_batch_before_submit(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []
    with Sona.connect("key", voice="v", transport=mock_api(calls)) as sona:
        sona.enqueue("one", tmp_path / "1.mp3")
        with pytest.raises(ValueError, match="Duplicate"):
            sona.enqueue("two", tmp_path / "1.mp3")
        assert not calls
        sona.enqueue("two", tmp_path / "2.mp3")
        sona.wait()
    assert (tmp_path / "2.mp3").exists()


def test_failure_events_without_exception(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []
    with Sona.connect("key", voice="v", transport=mock_api(calls, fail=True)) as sona:
        sona.enqueue("good", tmp_path / "good.mp3")
        bad = sona.enqueue("bad", tmp_path / "bad.mp3")
        events = list(sona.events())
        assert sona.finished
        assert any(e.error and e.error.request_id == bad for e in events)
        assert any(e.status == "failed" for e in events)
        assert (tmp_path / "good.mp3").exists()
        assert not (tmp_path / "bad.mp3").exists()


def test_async_and_resume(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []

    async def run() -> None:
        async with AsyncSona.connect("key", voice="v", transport=mock_api(calls)) as sona:
            sona.enqueue("one", tmp_path / "1.mp3")
            assert [e.status async for e in sona.events()] == ["sent", "done"]
            await sona.resume("existing", tmp_path / "2.mp3")
            assert len([r for r in calls if r.method == "POST"]) == 1

    asyncio.run(run())


def test_context_exit_does_not_submit_pending(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []
    with Sona.connect("key", voice="v", transport=mock_api(calls)) as sona:
        sona.enqueue("one", tmp_path / "1.mp3")
    assert not calls
    with pytest.raises(RuntimeError):
        sona.enqueue("outside", tmp_path / "outside.mp3")


def test_close_events_early(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []
    with Sona.connect("key", voice="v", transport=mock_api(calls)) as sona:
        sona.enqueue("one", tmp_path / "1.mp3")
        stream = sona.events()
        assert next(stream).status == "sent"
        stream.close()
        assert sona.finished
        sona.enqueue("two", tmp_path / "2.mp3")
        sona.wait()
    assert (tmp_path / "2.mp3").exists()


def test_single_does_not_drain_queue(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []
    with Sona.connect(
        "key", voice="v", save_path=tmp_path, transport=mock_api(calls), speed=0.95, volume=1.2, language="en"
    ) as sona:
        queued = sona.enqueue("queued", "queue.mp3")
        result = sona.synthesize("single", "single.mp3", subtitles="single.srt", speed=1.05, volume=None)
        assert result.path == tmp_path / "single.mp3"
        assert result.subtitles_path == tmp_path / "single.srt"
        assert result.job_id == result.request_id
        assert result.path.read_bytes() == b"audio"
        assert result.subtitles_path.read_bytes() == b"subtitles"
        assert not (tmp_path / "queue.mp3").exists()
        assert not sona.finished
        payloads = [json.loads(r.content) for r in calls if r.method == "POST"]
        assert len(payloads) == 1
        assert payloads[0]["speed"] == 1.05 and "volume" not in payloads[0]
        assert payloads[0]["subtitles"] is True
        assert "path" not in payloads[0] and "save_path" not in payloads[0]
        assert "subtitles_format" not in payloads[0]
        sona.wait()
        assert sona.finished
        payload = [json.loads(r.content) for r in calls if r.method == "POST"][-1]
        assert payload["client_request_id"] == queued
        assert payload["speed"] == 0.95 and payload["volume"] == 1.2
        assert "subtitles" not in payload


def test_absolute_paths_and_resume(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []
    base = tmp_path / "base"
    base.mkdir()
    with Sona.connect("key", save_path=base, transport=mock_api(calls)) as sona:
        result = sona.synthesize("single", tmp_path / "absolute.mp3", voice="v", subtitles="relative.vtt")
        assert result.path == tmp_path / "absolute.mp3"
        assert result.subtitles_path == base / "relative.vtt"
        assert next(r for r in calls if r.url.path.endswith("/subtitles")).url.params["format"] == "vtt"
        resumed = sona.resume(result.job_id, "resumed.mp3", subtitles="resumed.txt", subtitles_format="srt")
        assert resumed.request_id is None and resumed.job_id == result.job_id
        assert resumed.path == base / "resumed.mp3"
        assert len([r for r in calls if r.method == "POST"]) == 1


def test_single_failure_preserves_queue(tmp_path: Path) -> None:
    from pysona import SonaApiError

    calls: list[httpx.Request] = []
    with Sona.connect("key", voice="v", save_path=tmp_path, transport=mock_api(calls, fail=True)) as sona:
        sona.enqueue("good", "good.mp3")
        result = sona.synthesize("bad", "bad.mp3", client_request_id="bad-id")
        assert isinstance(result.error, SonaApiError)
        assert result.error.request_id == "bad-id"
        assert not sona.finished
        sona.wait()
        assert (tmp_path / "good.mp3").exists()


def test_async_single_and_local_queue(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []

    async def run() -> None:
        async with AsyncSona.connect("key", voice="v", save_path=tmp_path, transport=mock_api(calls)) as sona:
            ident = sona.enqueue("queued", "q.mp3")
            result = await sona.synthesize("single", "s.mp3")
            assert result.path.exists()
            assert not (tmp_path / "q.mp3").exists()
            events = [e async for e in sona.events()]
            assert all(e.request_id == ident for e in events)

    asyncio.run(run())


@pytest.mark.parametrize(
    "options", [{"subtitles": "same.mp3"}, {"subtitles": "invalid.xyz"}, {"subtitles_format": "bad"}, {"voice": None}]
)
def test_invalid_job_no_http(tmp_path: Path, options: dict[str, object]) -> None:
    calls: list[httpx.Request] = []
    with Sona.connect("key", voice="v", save_path=tmp_path, transport=mock_api(calls)) as sona:
        with pytest.raises(ValueError):
            sona.enqueue("text", "same.mp3", **options)
        assert not calls and sona.finished


@pytest.mark.parametrize("format_name", ["srt", "vtt", "ass", "json", "zip"])
def test_format_only(tmp_path: Path, format_name: str) -> None:
    calls: list[httpx.Request] = []
    with Sona.connect("key", voice="v", save_path=tmp_path, transport=mock_api(calls)) as sona:
        result = sona.synthesize("text", "speech.mp3", subtitles_format=format_name)
        assert result.subtitles_path == tmp_path / f"speech.{format_name}"
        assert result.subtitles_path.read_bytes() == b"subtitles"
    payload = next(json.loads(r.content) for r in calls if r.method == "POST")
    assert payload["subtitles"] is True and "subtitles_format" not in payload
    assert next(r for r in calls if r.url.path.endswith("/subtitles")).url.params["format"] == format_name


def test_subtitle_defaults_and_overrides(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []
    with Sona.connect("key", voice="v", save_path=tmp_path, subtitles_format="srt", transport=mock_api(calls)) as sona:
        sona.enqueue("default", "1.mp3")
        sona.enqueue("override", "2.mp3", subtitles_format="vtt")
        sona.enqueue("disabled", "3.mp3", subtitles_format=None)
        sona.enqueue("custom", "4.mp3", subtitles="custom.ass")
        sona.enqueue("explicit", "5.mp3", subtitles="custom2.json", subtitles_format=None)
        assert not calls
        sona.wait()
        assert sona.synthesize("single", "6.mp3").subtitles_path == tmp_path / "6.srt"
    assert {p.name for p in tmp_path.iterdir()} == {
        "1.mp3",
        "1.srt",
        "2.mp3",
        "2.vtt",
        "3.mp3",
        "4.mp3",
        "custom.ass",
        "5.mp3",
        "custom2.json",
        "6.mp3",
        "6.srt",
    }
    payloads = {p["text"]: p for p in (json.loads(r.content) for r in calls if r.method == "POST")}
    assert "subtitles" not in payloads["disabled"]
    assert all(p["subtitles"] is True for name, p in payloads.items() if name != "disabled")


@pytest.mark.parametrize(
    "options",
    [
        {"subtitles": "other.srt", "subtitles_format": "vtt"},
        {"subtitles_format": ""},
        {"subtitles_format": "pdf"},
    ],
)
def test_subtitle_conflicts_before_http(tmp_path: Path, options: dict[str, str]) -> None:
    calls: list[httpx.Request] = []
    with Sona.connect("key", voice="v", save_path=tmp_path, transport=mock_api(calls)) as sona:
        with pytest.raises(ValueError):
            sona.synthesize("text", "speech.mp3", **options)
        with pytest.raises(ValueError):
            sona.enqueue("text", "speech.mp3", **options)
        assert not calls and sona.finished


def test_auto_subtitle_path_collision(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []
    with Sona.connect("key", voice="v", save_path=tmp_path, subtitles_format="srt", transport=mock_api(calls)) as sona:
        sona.enqueue("first", "speech.mp3")
        with pytest.raises(ValueError, match="Duplicate"):
            sona.enqueue("second", "speech.srt", subtitles_format=None)
        with pytest.raises(ValueError, match="Duplicate"):
            sona.synthesize("second", "other.srt")
        assert not calls


def test_async_subtitle_defaults_and_resume(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []

    async def run() -> None:
        async with AsyncSona.connect(
            "key", voice="v", save_path=tmp_path, subtitles_format="vtt", transport=mock_api(calls)
        ) as sona:
            result = await sona.synthesize("one", "first.mp3")
            assert result.subtitles_path == tmp_path / "first.vtt"
            sona.enqueue("two", "second.mp3", subtitles_format="ass")
            await sona.wait()
            assert (tmp_path / "second.ass").exists()
            resumed = await sona.resume(result.job_id, "resumed.mp3")
            assert resumed.subtitles_path == tmp_path / "resumed.vtt"
            resumed = await sona.resume(result.job_id, "audio.mp3", subtitles_format=None)
            assert resumed.subtitles_path is None
            assert len([r for r in calls if r.method == "POST"]) == 2

    asyncio.run(run())


def test_auto_subtitle_absolute_path(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []
    base = tmp_path / "base"
    base.mkdir()
    with Sona.connect("key", voice="v", save_path=base, subtitles_format="srt", transport=mock_api(calls)) as sona:
        result = sona.synthesize("text", tmp_path / "speech.mp3")
        assert result.subtitles_path == tmp_path / "speech.srt"
        assert result.subtitles_path.exists()
        resumed = sona.resume(result.job_id, "other.mp3", subtitles_format="json")
        assert resumed.subtitles_path == base / "other.json"


def test_invalid_connection_subtitle_format() -> None:
    calls: list[httpx.Request] = []
    with pytest.raises(ValueError, match="Unsupported subtitle format"):
        Sona.connect("key", subtitles_format="pdf", transport=mock_api(calls))
    assert not calls


def test_file_synthesis(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []
    source = tmp_path / "scripts" / "story.txt"
    source.parent.mkdir()
    source.write_bytes("  Привіт\r\nWorld\n".encode())
    with Sona.connect("key", voice="v", save_path=tmp_path, subtitles_format="srt", transport=mock_api(calls)) as sona:
        result = sona.synthesize(file=source)
        assert result.path == tmp_path / "story.mp3"
        assert result.subtitles_path == tmp_path / "story.srt"
        assert result.path.exists()
        assert result.subtitles_path.exists()
    payload = next(json.loads(r.content) for r in calls if r.method == "POST")
    assert payload["text"] == "  Привіт\r\nWorld\n"
    assert "file" not in payload and "encoding" not in payload


def test_file_queue_snapshot(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []
    source = tmp_path / "story.txt"
    source.write_bytes("café".encode("cp1252"))
    with Sona.connect("key", voice="v", save_path=tmp_path, transport=mock_api(calls)) as sona:
        sona.enqueue(file=str(source), path="custom.mp3", encoding="cp1252")
        source.unlink()
        assert not calls
        sona.wait()
    assert (tmp_path / "custom.mp3").exists()
    assert next(json.loads(r.content) for r in calls if r.method == "POST")["text"] == "café"


def test_async_file(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []
    source = tmp_path / "story.txt"
    source.write_text("Hello", encoding="utf-8")

    async def run() -> None:
        async with AsyncSona.connect("key", voice="v", save_path=tmp_path, transport=mock_api(calls)) as sona:
            result = await sona.synthesize(file=source, subtitles_format="vtt")
            assert result.subtitles_path == tmp_path / "story.vtt"
            sona.enqueue(file=source, path="next.mp3")
            await sona.wait()

    asyncio.run(run())
    assert (tmp_path / "next.mp3").exists()


@pytest.mark.parametrize("method", ["synthesize", "enqueue"])
def test_invalid_file_inputs(tmp_path: Path, method: str) -> None:
    calls: list[httpx.Request] = []
    source = tmp_path / "story.txt"
    source.write_text("Hello", encoding="utf-8")
    with Sona.connect("key", voice="v", save_path=tmp_path, transport=mock_api(calls)) as sona:
        submit = getattr(sona, method)
        with pytest.raises(ValueError):
            submit()
        with pytest.raises(ValueError):
            submit(text="Hello", file=source)
        with pytest.raises(ValueError):
            submit(text="Hello")
        with pytest.raises(FileNotFoundError):
            submit(file=tmp_path / "missing.txt")
        with pytest.raises(ValueError, match="overwrite"):
            submit(file=source, path=source)
        with pytest.raises(ValueError, match="overwrite"):
            submit(file=source, subtitles=source, subtitles_format="srt")
        source.write_bytes(b"\xff")
        with pytest.raises(UnicodeDecodeError):
            submit(file=source)
        assert not calls and sona.finished


def test_file_duplicate_derived_name(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []
    first = tmp_path / "first" / "story.txt"
    second = tmp_path / "second" / "story.txt"
    for source in (first, second):
        source.parent.mkdir()
        source.write_text("Hello", encoding="utf-8")
    with Sona.connect("key", voice="v", save_path=tmp_path, transport=mock_api(calls)) as sona:
        sona.enqueue(file=first)
        with pytest.raises(ValueError, match="Duplicate"):
            sona.enqueue(file=second)
        assert not calls
