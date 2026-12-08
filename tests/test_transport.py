import asyncio
from collections.abc import AsyncIterator

import httpx
import pytest

from pysona import (
    SonaApiError,
    SonaConnectionError,
    SonaRateLimitError,
    SonaResponseError,
    _Created,
    _parse_retry_after,
    _SpeechRequest,
    _Transport,
)


def test_request_preserves_text_and_defaults() -> None:
    body = _SpeechRequest(text="  Hello\n", voice="future-voice", language="new-language", client_request_id="abc")
    assert body.payload() == {
        "text": "  Hello\n",
        "voice": "future-voice",
        "language": "new-language",
        "client_request_id": "abc",
    }


@pytest.mark.parametrize("options", [{"speed": 2}, {"voice": " "}, {"client_request_id": "bad id"}, {"bitrate": 1}])
def test_server_validates_request(options: dict[str, object]) -> None:
    request = _SpeechRequest(**{"text": "Hello", "voice": "v", "client_request_id": "abc", **options})
    assert all(request.payload()[key] == value for key, value in options.items())


def test_account_activity() -> None:
    async def run() -> None:
        def handle(request: httpx.Request) -> httpx.Response:
            assert request.headers["X-API-Key"] == "secret"
            if request.url.path == "/v1/me":
                return httpx.Response(200, json={"jobs_limit": 4, "credits_remaining": 10, "new_field": True})
            return httpx.Response(200, json={"jobs": [{"id": "one", "kind": "voice", "status": "processing"}]})

        async with _Transport("secret", transport=httpx.MockTransport(handle)) as client:
            assert (await client.account()).jobs_limit == 4
            assert (await client.activity()).active_ids() == {"one"}

    asyncio.run(run())


@pytest.mark.parametrize("status", [401, 402, 403, 409, 422, 429, 503])
def test_terminal_and_exhausted_errors(status: int) -> None:
    async def run() -> None:
        calls = 0

        def handle(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(status, text="secret", headers={"Retry-After": "10"})

        async with _Transport("secret", retry_timeout=0, transport=httpx.MockTransport(handle)) as client:
            with pytest.raises(SonaApiError) as caught:
                await client.open("POST", "/v1/tts", _SpeechRequest(text="x", voice="v", client_request_id="abc"))
            assert caught.value.status_code == status
            assert caught.value.request_id == "abc"
            assert "secret" not in str(caught.value)
            assert calls == 1
            if isinstance(caught.value, SonaRateLimitError):
                assert caught.value.retry_after == 10

    asyncio.run(run())


def test_redirect_strips_key() -> None:
    async def run() -> None:
        def handle(request: httpx.Request) -> httpx.Response:
            if request.url.host == "api.sonapro.ai":
                assert request.headers["X-API-Key"] == "secret"
                return httpx.Response(302, headers={"Location": "https://cdn.example/audio"})
            assert "X-API-Key" not in request.headers
            return httpx.Response(200, content=b"audio")

        async with _Transport("secret", transport=httpx.MockTransport(handle)) as client:
            response = await client.open("GET", "/v1/tts/job/audio")
            try:
                assert await response.aread() == b"audio"
            finally:
                await response.aclose()

    asyncio.run(run())


@pytest.mark.parametrize("target", ["http://api.sonapro.ai/v1/tts", "https://other.example/v1/tts"])
def test_unsafe_post_redirect(target: str) -> None:
    async def run() -> None:
        async with _Transport(
            "secret", transport=httpx.MockTransport(lambda _: httpx.Response(307, headers={"Location": target}))
        ) as client:
            with pytest.raises(SonaResponseError) as caught:
                await client.open("POST", "/v1/tts", _SpeechRequest(text="x", voice="v", client_request_id="abc"))
            assert caught.value.request_id == "abc"

    asyncio.run(run())


def test_retry_same_body(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        bodies: list[bytes] = []

        async def pause(_: float) -> None:
            return None

        monkeypatch.setattr(asyncio, "sleep", pause)

        def handle(request: httpx.Request) -> httpx.Response:
            bodies.append(request.content)
            if len(bodies) == 1:
                raise httpx.ReadTimeout("lost", request=request)
            return httpx.Response(200, json={"job_id": "one", "replayed": True})

        async with _Transport("secret", transport=httpx.MockTransport(handle)) as client:
            result = await client.json(
                "POST", "/v1/tts", _Created, _SpeechRequest(text="x", voice="v", client_request_id="abc")
            )
            assert result.replayed
            assert bodies[0] == bodies[1]

    asyncio.run(run())


def test_invalid_response() -> None:
    async def run() -> None:
        async with _Transport(
            "secret", transport=httpx.MockTransport(lambda _: httpx.Response(200, json={}))
        ) as client:
            with pytest.raises(SonaResponseError):
                await client.account()

    asyncio.run(run())


def test_connection_error() -> None:
    async def run() -> None:
        def handle(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("secret", request=request)

        async with _Transport("secret", retry_timeout=0, transport=httpx.MockTransport(handle)) as client:
            with pytest.raises(SonaConnectionError, match="ConnectError"):
                await client.account()

    asyncio.run(run())


def test_retry_after() -> None:
    assert _parse_retry_after("12") == 12
    assert _parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT") == 0
    assert _parse_retry_after("invalid") is None


def test_retry_interrupted_json_body(monkeypatch: pytest.MonkeyPatch) -> None:
    class BrokenBody(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield b'{"job_id":'
            raise httpx.ReadError("interrupted")

    async def run() -> None:
        bodies: list[bytes] = []

        async def pause(_: float) -> None:
            return None

        monkeypatch.setattr(asyncio, "sleep", pause)

        def handle(request: httpx.Request) -> httpx.Response:
            bodies.append(request.content)
            if len(bodies) == 1:
                return httpx.Response(200, stream=BrokenBody())
            return httpx.Response(200, json={"job_id": "one", "replayed": True})

        async with _Transport("secret", transport=httpx.MockTransport(handle)) as client:
            result = await client.json(
                "POST", "/v1/tts", _Created, _SpeechRequest(text="x", voice="v", client_request_id="abc")
            )
            assert result.replayed
            assert len(bodies) == 2 and bodies[0] == bodies[1]

    asyncio.run(run())
