"""Regression checks for transparent requests and independent queue results."""

import json
from pathlib import Path

import httpx

from pysona import Account, Sona, SonaApiError


def test_five_jobs_four_slots_and_server_validation(tmp_path: Path) -> None:
    posts = []
    detail = "volume outside server range " + "x" * 3000

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/me":
            return httpx.Response(200, json={"jobs_limit": 4, "credits_remaining": 100})
        if request.url.path == "/v1/activity":
            return httpx.Response(200, json={"jobs": []})
        if request.method == "POST":
            data = json.loads(request.content)
            posts.append(data)
            if data.get("volume") == 3:
                return httpx.Response(422, json={"detail": detail})
            return httpx.Response(202, json={"job_id": data["client_request_id"]})
        if request.url.path.endswith("/audio"):
            return httpx.Response(200, content=b"audio")
        return httpx.Response(200, json={"status": "done"})

    with Sona.connect(
        "key", voice="v", save_path=tmp_path, max_concurrent_jobs=4, transport=httpx.MockTransport(handle)
    ) as sona:
        for i in range(5):
            sona.enqueue("text", f"{i}.mp3", volume=3 if i == 1 else 1)
        result = sona.wait()
        assert not result and len(result.errors) == 1
        assert len(posts) == 5
        assert len(result.events) == 5
        assert sum(e.status == "done" for e in result.events) == 4
        error = result.errors[0]
        assert isinstance(error, SonaApiError) and error.detail == detail
        assert str(error) == "HTTP 422: " + detail
        assert isinstance(sona.account(), Account)


def test_existing_outputs_no_http(tmp_path: Path) -> None:
    def handle(_: httpx.Request) -> httpx.Response:
        raise AssertionError("Existing outputs must not use HTTP")

    (tmp_path / "a.mp3").write_bytes(b"old")
    (tmp_path / "a.srt").write_text("old")
    (tmp_path / "b.mp3").write_bytes(b"old")
    with Sona.connect("key", voice="v", save_path=tmp_path, transport=httpx.MockTransport(handle)) as sona:
        result = sona.synthesize("text", "a.mp3", subtitles_format="srt")
        assert result and result.skipped and result.job_id is None
        assert str(result).startswith("skipped:")
        sona.enqueue("text", "a.mp3")
        sona.enqueue("text", "b.mp3", subtitles_format="srt")
        events = list(sona.events())
        assert [e.status for e in events] == ["skipped", "failed"]
        assert sona.resume("known", "a.mp3").skipped
        assert (tmp_path / "a.mp3").read_bytes() == b"old"


def test_overwrite_and_account_error(tmp_path: Path) -> None:
    calls = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path == "/v1/me" or request.method == "POST":
            return httpx.Response(401, json={"detail": "Invalid API key"})
        raise AssertionError("Unexpected request")

    path = tmp_path / "a.mp3"
    path.write_bytes(b"old")
    with Sona.connect("key", voice="v", transport=httpx.MockTransport(handle)) as sona:
        result = sona.synthesize("text", path, overwrite=True)
        assert not result and path.read_bytes() == b"old"
        assert isinstance(sona.account(), SonaApiError)
    assert len(calls) == 2
