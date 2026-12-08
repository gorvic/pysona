"""Unofficial Python SDK for SONA TTS."""

import asyncio
import json
import math
import os
import tempfile
from collections import deque
from collections.abc import AsyncGenerator, Callable, Generator, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from types import TracebackType
from typing import Literal, Self, TypedDict, Unpack
from urllib.parse import quote
from uuid import uuid4

import httpx

__version__ = "1.0.2"
__all__ = [
    "Sona",
    "AsyncSona",
    "SonaResult",
    "SonaEvent",
    "Account",
    "SonaBatchError",
    "SonaBatchResult",
    "SonaApiError",
    "SonaConnectionError",
    "SonaError",
    "SonaRateLimitError",
    "SonaResponseError",
    "SonaJobError",
]


class SonaError(Exception):
    """Base operational error with optional request and server job identifiers."""

    def __init__(self, message: str, *, request_id: str | None = None, job_id: str | None = None) -> None:
        """Store a diagnostic message and optional recovery identifiers."""
        super().__init__(message)
        self.request_id = request_id
        self.job_id = job_id


class SonaApiError(SonaError):
    """HTTP failure with status code, server detail and redacted response body."""

    def __init__(self, status_code: int, detail: str, *, request_id: str | None = None) -> None:
        """Store an HTTP status and unabridged diagnostic detail."""
        super().__init__(f"HTTP {status_code}: {detail}", request_id=request_id)
        self.status_code = status_code
        self.detail = detail
        self.response_body = detail


class SonaRateLimitError(SonaApiError):
    """HTTP 429 failure with the optional Retry-After delay in seconds."""

    def __init__(self, detail: str, retry_after: float | None, *, request_id: str | None = None) -> None:
        """Store a rate-limit failure and optional retry delay."""
        super().__init__(429, detail, request_id=request_id)
        self.retry_after = retry_after


class SonaConnectionError(SonaError):
    """Transport failed; a submitted request may have been accepted."""


class SonaResponseError(SonaError):
    """The service returned an invalid or unsafe response."""


@dataclass(frozen=True, slots=True, kw_only=True)
class _SpeechRequest:
    """REST request fields. SONA validates synthesis values; None fields are omitted."""

    text: str
    voice: str
    client_request_id: str
    language: str | None = None
    model: str | None = None
    normalization: str | None = None
    format: Literal["mp3"] | None = None
    bitrate: int | None = None
    sample_rate: int | None = None
    speed: float | None = None
    volume: float | None = None
    emotion: str | None = None
    billing_source: Literal["credits", "payg"] | None = None
    auto_stress: bool | None = None
    subtitles: bool | None = None
    name: str | None = None
    max_credits: int | None = None
    max_microusd: int | None = None

    def payload(self) -> dict[str, object]:
        """Serialize request fields without validating server-side synthesis constraints."""
        return {key: value for key, value in asdict(self).items() if value is not None}


def _object(value: object) -> dict[str, object]:
    """Validate a JSON object with string keys."""
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise ValueError("Expected a JSON object")
    return {key: item for key, item in value.items() if isinstance(key, str)}


def _string(value: object) -> str:
    """Validate a required nonblank server string."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Expected a nonblank string")
    return value


def _optional_string(value: object) -> str | None:
    """Validate an optional server string without changing its content."""
    if value is not None and not isinstance(value, str):
        raise ValueError("Expected a string or null")
    return value


def _integer(value: object) -> int:
    """Validate a nonnegative integer in a server response."""
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValueError("Expected a nonnegative integer")
    return value


def _boolean(value: object) -> bool:
    """Validate a JSON boolean."""
    if not isinstance(value, bool):
        raise ValueError("Expected a boolean")
    return value


class _Response:
    """Base protocol for parsing untrusted JSON responses."""

    @classmethod
    def parse(cls, value: object) -> Self:
        """Validate and construct the model from an untrusted JSON response."""
        raise NotImplementedError


@dataclass(frozen=True, slots=True)
class _Created(_Response):
    """Server acceptance and idempotency replay metadata."""

    job_id: str
    replayed: bool = False

    @classmethod
    def parse(cls, value: object) -> Self:
        """Validate and construct the model from an untrusted JSON response."""
        data = _object(value)
        job_id = _string(data.get("job_id"))
        _job_path(job_id)
        return cls(job_id, _boolean(data.get("replayed", False)))


@dataclass(frozen=True, slots=True)
class _JobStatus(_Response):
    """Remote job state and optional failure details."""

    status: str
    detail: str | None = None
    error: str | None = None
    has_subtitles: bool | None = None

    @classmethod
    def parse(cls, value: object) -> Self:
        """Validate and construct the model from an untrusted JSON response."""
        data = _object(value)
        status = _string(data.get("status"))
        if status not in {"queued", "processing", "done", "error", "canceled", "cancelled", "failed"}:
            raise ValueError("Unknown job status")
        subtitles = data.get("has_subtitles")
        return cls(
            status,
            _optional_string(data.get("detail")),
            _optional_string(data.get("error")),
            None if subtitles is None else _boolean(subtitles),
        )


@dataclass(frozen=True, slots=True)
class Account(_Response):
    """Account information returned by SONA without inferred values."""

    jobs_limit: int
    credits_remaining: int
    credits_total: int | None = None
    credits_used: int | None = None
    credits_expiring: int | None = None
    credits_expires_at: str | None = None
    tariff: str | None = None
    tariff_expires_at: str | None = None
    unlimited: bool = False

    def __str__(self) -> str:
        """Return a readable representation without performing any I/O."""
        return "\n".join(
            f"{key.replace('_', ' ').capitalize()}: {value}" for key, value in asdict(self).items() if value is not None
        )

    @classmethod
    def parse(cls, value: object) -> Self:
        """Validate and construct the model from an untrusted JSON response."""
        data = _object(value)

        def optional_int(key: str) -> int | None:
            """Read an optional nonnegative integer from the account response."""
            item = data.get(key)
            return None if item is None else _integer(item)

        return cls(
            _integer(data.get("jobs_limit")),
            _integer(data.get("credits_remaining")),
            optional_int("credits_total"),
            optional_int("credits_used"),
            optional_int("credits_expiring"),
            _optional_string(data.get("credits_expires_at")),
            _optional_string(data.get("tariff")),
            _optional_string(data.get("tariff_expires_at")),
            _boolean(data.get("unlimited", False)),
        )


@dataclass(frozen=True, slots=True)
class _ActivityJob:
    """One voice job in the account activity response."""

    id: str
    status: str

    @classmethod
    def parse(cls, value: object) -> Self:
        """Validate and construct the model from an untrusted JSON response."""
        data = _object(value)
        status = _string(data.get("status"))
        if data.get("kind") != "voice" or status not in {"queued", "processing", "done", "error", "canceled"}:
            raise ValueError("Invalid activity item")
        return cls(_string(data.get("id")), status)


@dataclass(frozen=True, slots=True)
class _Activity(_Response):
    """Account activity snapshot used to estimate available slots."""

    jobs: tuple[_ActivityJob, ...]

    @classmethod
    def parse(cls, value: object) -> Self:
        """Validate and construct the model from an untrusted JSON response."""
        jobs = _object(value).get("jobs")
        if not isinstance(jobs, list):
            raise ValueError("Expected activity list")
        return cls(tuple(_ActivityJob.parse(job) for job in jobs))

    def active_ids(self) -> set[str]:
        """Return IDs of queued or processing voice jobs."""
        return {job.id for job in self.jobs if job.status in {"queued", "processing"}}


def _parse_retry_after(value: str | None) -> float | None:
    """Convert a Retry-After delay or HTTP date to seconds, or return None."""
    result: float | None = None
    if value is not None:
        try:
            if value.strip().isascii() and value.strip().isdecimal():
                result = float(int(value))
            else:
                date = parsedate_to_datetime(value)
                if date.tzinfo is None:
                    date = date.replace(tzinfo=UTC)
                result = max(0.0, (date - datetime.now(UTC)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            result = None
    return result


class _Transport:
    """HTTPS transport with credential-safe redirects and bounded retries."""

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = "https://api.sonapro.ai",
        timeout: float = 120,
        retry_timeout: float = 600,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Validate local transport settings and construct the asynchronous HTTP client."""
        base = httpx.URL(base_url)
        if base.scheme != "https" or not base.host or base.userinfo or base.query or base.fragment:
            raise ValueError("Expected a secure HTTPS base URL without credentials, query or fragment")
        if not api_key.strip():
            raise ValueError("API key is required")
        if (
            not math.isfinite(timeout)
            or timeout <= 0
            or not math.isfinite(retry_timeout)
            or not 0 <= retry_timeout <= 3600
        ):
            raise ValueError("Invalid timeout or retry window (maximum 3600 seconds)")
        self._base = str(base).rstrip("/")
        self._key = api_key
        self._retry_timeout = retry_timeout
        self._resume_at = 0.0
        self._client = httpx.AsyncClient(
            timeout=timeout,
            transport=transport,
            follow_redirects=False,
            headers={"User-Agent": f"pysona/{__version__}"},
            trust_env=False,
        )

    async def __aenter__(self) -> Self:
        """Open local client resources and return the active client."""
        await self._client.__aenter__()
        return self

    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None
    ) -> None:
        """Close local resources; cancel local waiting, not accepted remote jobs."""
        await self._client.__aexit__(exc_type, exc, traceback)

    def _redact(self, value: str) -> str:
        """Remove API credentials from diagnostic strings."""
        for form in (self._key, quote(self._key, safe=""), repr(self._key)[1:-1]):
            value = value.replace(form, "[API KEY]")
        return value

    async def _request(self, method: str, path: str, body: _SpeechRequest | None) -> httpx.Response:
        """Send one request, following only safe redirects and stripping cross-origin credentials."""
        url = httpx.URL(self._base + path)
        headers = {"X-API-Key": self._key}
        # Serialize the immutable request consistently for every retry.
        payload = (
            json.dumps(body.payload(), ensure_ascii=False, allow_nan=False).encode("utf-8")
            if body is not None
            else None
        )
        if payload is not None:
            headers["Content-Type"] = "application/json"
        for _ in range(11):
            request = self._client.build_request(method, url, content=payload, headers=headers)
            response = await self._client.send(request, stream=True)
            if not response.is_redirect or "location" not in response.headers:
                return response
            try:
                next_request = response.next_request
                if next_request is None:
                    raise SonaResponseError("Invalid redirect")
                target = next_request.url
                if target.scheme != "https" or target.userinfo:
                    raise SonaResponseError("Unsafe redirect")
                origin = (url.scheme, url.host, url.port or 443)
                next_origin = (target.scheme, target.host, target.port or 443)
                # A signed download URL may use another host; never forward the key there.
                if origin != next_origin:
                    if method != "GET" or next_request.method != "GET":
                        raise SonaResponseError("Cross-origin submission redirect refused")
                    headers.pop("X-API-Key", None)
                if method != next_request.method:
                    raise SonaResponseError("Redirect changes HTTP method")
                url = target
            finally:
                await response.aclose()
        raise SonaResponseError("Too many redirects")

    async def open(
        self, method: str, path: str, body: _SpeechRequest | None = None, *, buffered: bool = False
    ) -> httpx.Response:
        """Return an HTTP response, retrying transient failures with the same request body and ID."""
        if not path.startswith("/v1/") or method not in {"GET", "POST"} or (method == "POST") != (body is not None):
            raise ValueError("Invalid API request")
        request_id = body.client_request_id if body is not None else None
        submitting = body is not None
        clock = asyncio.get_running_loop().time
        deadline = clock() + self._retry_timeout
        attempt = 0
        while True:
            if submitting:
                while self._resume_at > clock():
                    if self._resume_at >= deadline:
                        raise SonaRateLimitError(
                            "Submission cooldown exceeds retry window", self._resume_at - clock(), request_id=request_id
                        )
                    await asyncio.sleep(max(0.0, self._resume_at - clock()))
            try:
                response = await self._request(method, path, body)
                if response.is_success:
                    if buffered:
                        try:
                            await response.aread()
                        except BaseException:
                            await response.aclose()
                            raise
                    return response
                try:
                    code = response.status_code
                    retry_after = _parse_retry_after(response.headers.get("Retry-After"))
                    raw = self._redact((await response.aread()).decode("utf-8", "replace"))
                    detail = raw
                    try:
                        decoded = json.loads(raw)
                        if isinstance(decoded, dict) and isinstance(decoded.get("detail"), str):
                            detail = self._redact(decoded["detail"])
                    except ValueError:
                        pass
                finally:
                    await response.aclose()
                error: SonaApiError | SonaConnectionError
                if code == 429:
                    error = SonaRateLimitError(detail, retry_after, request_id=request_id)
                else:
                    error = SonaApiError(code, detail, request_id=request_id)
                error.response_body = raw
                if code not in {429, 500, 502, 503, 504}:
                    raise error
            except (httpx.RequestError, OSError) as exc:
                retry_after = None
                error = SonaConnectionError(f"SONA transport failed: {type(exc).__name__}", request_id=request_id)
            except SonaResponseError as exc:
                exc.request_id = request_id
                raise
            attempt += 1
            delay = max(min(2 ** min(attempt, 6), 60), retry_after or 0.0)
            if submitting and isinstance(error, SonaRateLimitError):
                self._resume_at = max(self._resume_at, clock() + delay)
            if attempt >= 8 or clock() + delay >= deadline:
                raise error from None
            await asyncio.sleep(delay)

    async def json[Model: _Response](
        self, method: str, path: str, model: type[Model], body: _SpeechRequest | None = None
    ) -> Model:
        """Read and validate a JSON response, translating protocol failures into SDK errors."""
        response = await self.open(method, path, body, buffered=True)
        request_id = body.client_request_id if body is not None else None
        try:
            return model.parse(json.loads(await response.aread()))
        except (ValueError, TypeError):
            raise SonaResponseError(f"Invalid {model.__name__} response", request_id=request_id) from None
        except (httpx.RequestError, OSError) as exc:
            raise SonaConnectionError(f"Response interrupted: {type(exc).__name__}", request_id=request_id) from None
        finally:
            await response.aclose()

    async def account(self) -> Account:
        """Fetch fresh account data; public clients return a typed operational error on failure."""
        return await self.json("GET", "/v1/me", Account)

    async def activity(self) -> _Activity:
        """Fetch the current voice job activity snapshot."""
        return await self.json("GET", "/v1/activity?kind=voice&status=queued,processing&limit=100", _Activity)


class SonaJobError(SonaError):
    """A server job failed or local result retrieval did not finish."""


def _job_path(job_id: str) -> str:
    """Build a safe job endpoint; reject identifiers that could change the URL path."""
    if not isinstance(job_id, str) or not job_id.strip() or job_id in {".", ".."} or any(c in job_id for c in "/\\%"):
        raise ValueError("Invalid job ID")
    return "/v1/tts/" + quote(job_id, safe="")


class _JobRunner:
    """Submit, poll and download a remote job without creating replacement jobs."""

    def __init__(
        self,
        transport: _Transport,
        *,
        poll_interval: float = 2,
        poll_timeout: float = 14400,
        download_timeout: float = 600,
    ) -> None:
        """Configure polling and download deadlines in seconds."""
        for value in (poll_interval, poll_timeout, download_timeout):
            if not math.isfinite(value) or value <= 0:
                raise ValueError("Expected positive finite timeouts")
        self._transport = transport
        self._poll_interval = poll_interval
        self._poll_timeout = poll_timeout
        self._download_timeout = download_timeout

    async def submit(self, request: _SpeechRequest) -> _Created:
        """Create or replay one remote synthesis request."""
        return await self._transport.json("POST", "/v1/tts", _Created, request)

    async def wait(self, job_id: str) -> _JobStatus:
        """Poll until the job completes or raise a typed error at failure or timeout."""
        path = _job_path(job_id)
        try:
            async with asyncio.timeout(self._poll_timeout):
                while True:
                    status = await self._transport.json("GET", path, _JobStatus)
                    if status.status == "done":
                        return status
                    if status.status not in {"queued", "processing"}:
                        detail = self._transport._redact(status.detail or status.error or status.status)
                        raise SonaJobError(f"SONA job failed: {detail}", job_id=job_id)
                    await asyncio.sleep(self._poll_interval)
        except TimeoutError:
            raise SonaJobError("Polling deadline exceeded", job_id=job_id) from None
        except SonaError as exc:
            exc.job_id = job_id
            raise

    async def download_audio(self, job_id: str, path: str | Path) -> None:
        """Download the completed job audio into the given local path."""
        await self._download(job_id, _job_path(job_id) + "/audio", Path(path))

    async def download_subtitles(self, job_id: str, path: str | Path, format: str = "srt") -> None:
        """Download subtitles using the requested format into the given local path."""
        if format not in {"srt", "vtt", "ass", "json", "zip"}:
            raise ValueError(f"Unsupported subtitle format: {format!r}; expected srt, vtt, ass, json or zip")
        await self._download(job_id, _job_path(job_id) + "/subtitles?format=" + format, Path(path))

    async def _download(self, job_id: str, endpoint: str, path: Path) -> None:
        """Retry interrupted downloads within the deadline without repeating synthesis."""
        try:
            async with asyncio.timeout(self._download_timeout):
                for attempt in range(4):
                    try:
                        await self._download_once(endpoint, path)
                        break
                    except (httpx.RequestError, _IncompleteDownload):
                        if attempt == 3:
                            raise SonaConnectionError("Download interrupted", job_id=job_id) from None
                        await asyncio.sleep(2**attempt)
        except TimeoutError:
            raise SonaConnectionError("Download deadline exceeded", job_id=job_id) from None
        except SonaError as exc:
            exc.job_id = job_id
            raise
        except OSError:
            raise SonaJobError(f"Unable to save output file: {path}", job_id=job_id) from None

    async def _download_once(self, endpoint: str, path: Path) -> None:
        """Stream to a temporary file and replace the target only after successful validation."""
        response = await self._transport.open("GET", endpoint)
        temporary: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                dir=path.parent, prefix=".pysona-", suffix=".part", delete=False
            ) as output:
                temporary = Path(output.name)
                size = 0
                async for chunk in response.aiter_bytes():
                    output.write(chunk)
                    size += len(chunk)
                length = response.headers.get("Content-Length")
                if size == 0 or (
                    length is not None
                    and length.isdecimal()
                    and response.headers.get("Content-Encoding", "identity") == "identity"
                    and size != int(length)
                ):
                    raise _IncompleteDownload
            # Preserve the existing file until the replacement has been downloaded.
            os.replace(temporary, path)
        finally:
            try:
                await response.aclose()
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)


class _IncompleteDownload(Exception):
    """The response did not contain a complete nonempty file."""


@dataclass(frozen=True, slots=True)
class _Work:
    """Local queue item with its immutable request and output policy."""

    request: _SpeechRequest
    path: Path
    subtitles_path: Path | None = None
    subtitles_format: str = "srt"
    overwrite: bool = False


@dataclass(frozen=True, slots=True)
class SonaEvent:
    """Immutable progress event; sent is intermediate, done/failed/skipped are terminal."""

    status: Literal["sent", "done", "failed", "skipped"]
    path: Path
    request_id: str
    job_id: str | None = None
    error: SonaError | None = None

    def __str__(self) -> str:
        """Return a readable representation without performing any I/O."""
        return f"{self.status}: {self.path}" + (f" — {self.error}" if self.error is not None else "")


def _existing(audio: Path, subtitle: Path | None, overwrite: bool) -> bool:
    """Skip complete outputs, reject partial sets, or permit replacement."""
    if type(overwrite) is not bool:
        raise TypeError(f"Argument 'overwrite' must be bool, got {overwrite!r}")
    paths = (audio,) if subtitle is None else (audio, subtitle)
    present = [path.exists() for path in paths]
    if not overwrite and any(present) and not all(present):
        raise SonaJobError(f"Incomplete existing output set: {audio}, {subtitle}; use overwrite=True or resume")
    return not overwrite and all(present)


_Event = SonaEvent


class _Scheduler:
    """Run a finite batch, retaining accepted work on ordinary failures."""

    def __init__(
        self,
        transport: _Transport,
        runner: _JobRunner,
        *,
        max_concurrent_jobs: int = 1,
        refresh_interval: float = 2,
        admission_timeout: float = 600,
    ) -> None:
        """Configure local concurrency, slot refresh interval and admission deadline."""
        if type(max_concurrent_jobs) is not int or max_concurrent_jobs < 1:
            max_concurrent_jobs = 1
        for value in (refresh_interval, admission_timeout):
            if not math.isfinite(value) or value <= 0:
                raise ValueError("Expected positive finite scheduling timeouts")
        self._transport = transport
        self._runner = runner
        self._limit = max_concurrent_jobs
        self._refresh = refresh_interval
        self._admission = admission_timeout
        self._running = False

    @staticmethod
    def _validate(work: Sequence[_Work]) -> None:
        """Reject duplicate IDs, conflicting destinations and invalid local output paths before HTTP."""
        paths: set[Path] = set()
        ids: set[str] = set()
        for item in work:
            if item.request.client_request_id in ids:
                raise ValueError(f"Duplicate request ID in batch: {item.request.client_request_id!r}")
            ids.add(item.request.client_request_id)
            if item.subtitles_path is not None:
                if item.request.subtitles is not True:
                    raise ValueError("Subtitles must be requested before download")
                if item.subtitles_format not in {"srt", "vtt", "ass", "json", "zip"}:
                    raise ValueError(
                        f"Unsupported subtitle format: {item.subtitles_format!r}; expected srt, vtt, ass, json or zip"
                    )
            for path in (item.path, item.subtitles_path):
                if path is not None:
                    resolved = path.resolve()
                    if resolved in paths:
                        raise ValueError(f"Duplicate output path in batch: {path}")
                    if not path.parent.is_dir() or path.is_dir():
                        raise ValueError(
                            f"Invalid output path: {path}; parent must exist and path must not be a directory"
                        )
                    paths.add(resolved)

    async def run(self, work: Sequence[_Work], emit: Callable[[_Event], None]) -> list[SonaError]:
        """Execute a finite batch and return operational errors; prevent simultaneous scheduler runs."""
        if self._running:
            raise RuntimeError("Scheduler already running")
        self._validate(work)
        self._running = True
        try:
            return await self._run(work, emit)
        finally:
            self._running = False

    async def _run(self, work: Sequence[_Work], emit: Callable[[_Event], None]) -> list[SonaError]:
        """Admit work against estimated server slots and emit one terminal event per job."""
        pending: deque[_Work] = deque()
        active: set[asyncio.Task[None]] = set()
        own: set[str] = set()
        errors: list[SonaError] = []
        clock = asyncio.get_running_loop().time
        blocked: SonaError | None = None
        blocked_sources: dict[str, SonaError] = {}

        def report(
            item: _Work,
            status: Literal["sent", "done", "failed", "skipped"],
            job_id: str | None = None,
            error: SonaError | None = None,
        ) -> None:
            """Publish a progress event with identifiers and an optional operational error."""
            emit(_Event(status, item.path, item.request.client_request_id, job_id, error))

        for item in work:
            try:
                if _existing(item.path, item.subtitles_path, item.overwrite):
                    report(item, "skipped")
                else:
                    pending.append(item)
            except SonaError as exc:
                exc.request_id = item.request.client_request_id
                errors.append(exc)
                report(item, "failed", error=exc)

        # Skipped files do not consume slots or influence billing capacity.
        sources = {item.request.billing_source or "credits" for item in pending}

        async def consume(item: _Work) -> None:
            """Execute one admitted job and report its terminal outcome independently."""
            nonlocal blocked
            job_id: str | None = None
            try:
                if _existing(item.path, item.subtitles_path, item.overwrite):
                    report(item, "skipped")
                    return
                created = await self._runner.submit(item.request)
                job_id = created.job_id
                own.add(job_id)
                report(item, "sent", job_id)
                await self._runner.wait(job_id)
                await self._runner.download_audio(job_id, item.path)
                if item.subtitles_path is not None:
                    await self._runner.download_subtitles(job_id, item.subtitles_path, item.subtitles_format)
            except SonaError as exc:
                exc.request_id = item.request.client_request_id
                exc.job_id = job_id or exc.job_id
                errors.append(exc)
                # Only submission failures can stop admission; accepted jobs still drain.
                if job_id is None:
                    if isinstance(exc, SonaApiError) and exc.status_code == 402:
                        blocked_sources[item.request.billing_source or "credits"] = exc
                    elif isinstance(exc, SonaConnectionError) or (
                        isinstance(exc, SonaApiError) and (exc.status_code == 401 or exc.status_code >= 500)
                    ):
                        blocked = exc
                report(item, "failed", exc.job_id, exc)
            else:
                report(item, "done", job_id)
            finally:
                if job_id is not None:
                    own.discard(job_id)

        async def capacity() -> tuple[int, set[str]]:
            """Fetch account limits and external active IDs, excluding known local jobs."""
            account = await self._transport.account()
            limit = 10 if sources == {"payg"} else account.jobs_limit
            if "payg" in sources:
                limit = min(limit, 10)
            observed = (await self._transport.activity()).active_ids()
            return limit, observed - own

        # Discover server capacity only for a batch that can actually run concurrently.
        parallel = self._limit > 1 and len(pending) > 1
        deadline = clock() + self._admission
        next_refresh = 0.0
        limit = 0 if parallel else 1
        external: set[str] = set()
        try:
            while active or (pending and blocked is None):
                if parallel and pending and blocked is None and not active and clock() >= deadline:
                    blocked = SonaJobError("Waiting for a free slot exceeded deadline")
                if parallel and pending and blocked is None and clock() >= next_refresh:
                    try:
                        async with asyncio.timeout(max(0.001, deadline - clock()) if not active else self._admission):
                            limit, external = await capacity()
                    except (SonaError, TimeoutError) as exc:
                        blocked = (
                            exc if isinstance(exc, SonaError) else SonaJobError("Slot discovery deadline exceeded")
                        )
                    next_refresh = clock() + self._refresh
                available = max(0, min(self._limit, limit - len(external)))
                while pending and blocked is None and len(active) < available:
                    item = pending.popleft()
                    source_error = blocked_sources.get(item.request.billing_source or "credits")
                    if source_error is not None:
                        error = SonaJobError(
                            f"Not submitted: {source_error}", request_id=item.request.client_request_id
                        )
                        errors.append(error)
                        report(item, "failed", error=error)
                    else:
                        active.add(asyncio.create_task(consume(item)))
                if active:
                    timeout = max(0.0, next_refresh - clock()) if parallel and pending and blocked is None else None
                    done, active = await asyncio.wait(active, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
                    # Retrieve every completed task, including unexpected exceptions.
                    completed = await asyncio.gather(*done, return_exceptions=True)
                    for outcome in completed:
                        if isinstance(outcome, BaseException):
                            raise outcome
                    if done:
                        deadline = clock() + self._admission
                elif pending and blocked is None:
                    if clock() >= deadline:
                        blocked = SonaJobError("Waiting for a free slot exceeded deadline")
                    else:
                        await asyncio.sleep(max(0.0, min(next_refresh, deadline) - clock()))
            while pending:
                item = pending.popleft()
                error = SonaJobError(f"Not submitted: {blocked}", request_id=item.request.client_request_id)
                errors.append(error)
                report(item, "failed", error=error)
        finally:
            for task in active:
                task.cancel()
            if active:
                await asyncio.gather(*active, return_exceptions=True)
        return errors


class SonaBatchError(SonaError):
    """Legacy batch error type, retained for import compatibility."""

    def __init__(self, errors: Sequence[SonaError]) -> None:
        """Store legacy batch error details for compatibility."""
        super().__init__(f"Batch failed ({len(errors)} errors)")
        self.errors = tuple(errors)


@dataclass(frozen=True, slots=True)
class SonaResult:
    """Outcome of one operation, including recovery IDs, skips and errors."""

    job_id: str | None
    path: Path
    request_id: str | None = None
    subtitles_path: Path | None = None
    error: SonaError | None = None
    skipped: bool = False

    def __bool__(self) -> bool:
        """Return True when the operation has no operational errors."""
        return self.error is None

    def __str__(self) -> str:
        """Return a readable representation without performing any I/O."""
        status = "failed" if self.error is not None else "skipped" if self.skipped else "done"
        return f"{status}: {self.path}" + (f" — {self.error}" if self.error is not None else "")


@dataclass(frozen=True, slots=True)
class SonaBatchResult:
    """Terminal events collected by wait(), including skipped and failed jobs."""

    events: tuple[SonaEvent, ...]

    @property
    def errors(self) -> tuple[SonaError, ...]:
        """Return the operational errors from terminal events."""
        return tuple(event.error for event in self.events if event.error is not None)

    def __bool__(self) -> bool:
        """Return True when the operation has no operational errors."""
        return not self.errors


class _Options(TypedDict, total=False):
    """Shared synthesis parameters forwarded unchanged to SONA."""

    voice: str | None
    language: str | None
    model: str | None
    normalization: str | None
    bitrate: int | None
    sample_rate: int | None
    speed: float | None
    volume: float | None
    emotion: str | None
    billing_source: Literal["credits", "payg"] | None
    auto_stress: bool | None
    max_credits: int | None
    max_microusd: int | None


_SUBTITLE_FORMATS = frozenset({"srt", "vtt", "ass", "json", "zip"})


class _SubtitleOptions(TypedDict, total=False):
    """Local output settings shared by synthesis and recovery."""

    subtitles: str | Path | None
    subtitles_format: str | None
    overwrite: bool


class _JobOptions(_Options, _SubtitleOptions, total=False):
    """Per-job overrides and request identifiers."""

    name: str | None
    client_request_id: str | None


class _ConnectOptions(_Options, total=False):
    """Connection settings and defaults inherited by jobs."""

    subtitles_format: str | None
    overwrite: bool
    save_path: str | Path | None
    base_url: str
    timeout: float
    retry_timeout: float
    poll_interval: float
    poll_timeout: float
    download_timeout: float
    refresh_interval: float
    admission_timeout: float
    transport: httpx.AsyncBaseTransport | None


class AsyncSona:
    """Async context-managed client with explicit batch execution."""

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = "https://api.sonapro.ai",
        timeout: float = 120,
        retry_timeout: float = 600,
        max_concurrent_jobs: int = 1,
        poll_interval: float = 2,
        poll_timeout: float = 14400,
        download_timeout: float = 600,
        refresh_interval: float = 2,
        admission_timeout: float = 600,
        transport: httpx.AsyncBaseTransport | None = None,
        save_path: str | Path | None = None,
        subtitles_format: str | None = None,
        overwrite: bool = False,
        **defaults: Unpack[_Options],
    ) -> None:
        """Configure shared defaults, local paths, overwrite policy and transport without network I/O."""
        if subtitles_format is not None and subtitles_format not in _SUBTITLE_FORMATS:
            raise ValueError(f"Unsupported subtitle format: {subtitles_format!r}; expected srt, vtt, ass, json or zip")
        self._subtitles_format = subtitles_format
        if type(overwrite) is not bool:
            raise TypeError(f"Argument 'overwrite' must be bool, got {overwrite!r}")
        self._overwrite = overwrite
        self._transport = _Transport(
            api_key, base_url=base_url, timeout=timeout, retry_timeout=retry_timeout, transport=transport
        )
        self._runner = _JobRunner(
            self._transport, poll_interval=poll_interval, poll_timeout=poll_timeout, download_timeout=download_timeout
        )
        self._scheduler = _Scheduler(
            self._transport,
            self._runner,
            max_concurrent_jobs=max_concurrent_jobs,
            refresh_interval=refresh_interval,
            admission_timeout=admission_timeout,
        )
        self._defaults = defaults
        self._save_path = Path(save_path or ".").absolute()
        self._pending: list[_Work] = []
        self._open = False
        self._closed = False
        self._active: asyncio.Task[list[SonaError]] | asyncio.Task[Account] | None = None

    @classmethod
    def connect(cls, api_key: str, *, max_concurrent_jobs: int = 1, **kwargs: Unpack[_ConnectOptions]) -> Self:
        """Construct a client without HTTP; concurrency defaults to one job."""
        return cls(api_key, max_concurrent_jobs=max_concurrent_jobs, **kwargs)

    async def __aenter__(self) -> Self:
        """Open local client resources and return the active client."""
        if self._open or self._closed:
            raise RuntimeError("Client contexts cannot be reused")
        await self._transport.__aenter__()
        self._open = True
        return self

    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None
    ) -> None:
        """Close local resources; cancel local waiting, not accepted remote jobs."""
        self._open = False
        self._closed = True
        self._pending.clear()
        try:
            task = self._active
            if task is not None:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        finally:
            self._active = None
            await self._transport.__aexit__(exc_type, exc, traceback)

    def _check(self) -> None:
        """Reject operations outside an open context or during another active operation."""
        if not self._open:
            raise RuntimeError("Use the client inside its context")
        if self._active is not None:
            raise RuntimeError("A batch is already running")

    @property
    def finished(self) -> bool:
        """Report whether no local work is pending or active."""
        return not self._pending and self._active is None

    def _output_path(self, path: str | Path) -> Path:
        """Resolve a relative destination against the connection output directory."""
        if isinstance(path, str) and not path.strip():
            raise ValueError("Output path is required")
        return self._save_path / Path(path)

    def _outputs(self, path: str | Path, **options: Unpack[_SubtitleOptions]) -> tuple[Path, Path | None, str]:
        """Determine audio and subtitle destinations and effective subtitle format."""
        audio = self._output_path(path)
        subtitle_path = options.get("subtitles")
        subtitle = self._output_path(subtitle_path) if subtitle_path is not None else None
        # An explicit filename takes precedence over the connection format.
        format_name = options.get("subtitles_format", self._subtitles_format if subtitle is None else None)
        if format_name is not None and format_name not in _SUBTITLE_FORMATS:
            raise ValueError(f"Unsupported subtitle format: {format_name!r}; expected srt, vtt, ass, json or zip")
        if subtitle is not None:
            suffix = subtitle.suffix.lstrip(".").lower()
            if format_name is not None and suffix in _SUBTITLE_FORMATS and suffix != format_name:
                raise ValueError("Subtitle format conflicts with output extension")
            if format_name is None:
                format_name = suffix or "srt"
        elif format_name is not None:
            subtitle = audio.with_suffix(f".{format_name}")
        if format_name is not None and format_name not in _SUBTITLE_FORMATS:
            raise ValueError(f"Unsupported subtitle format: {format_name!r}; expected srt, vtt, ass, json or zip")
        return audio, subtitle, format_name or "srt"

    def _work(
        self,
        text: str | None,
        path: str | Path | None,
        *,
        file: str | Path | None = None,
        encoding: str = "utf-8",
        **options: Unpack[_JobOptions],
    ) -> _Work:
        """Read source text and combine job defaults with local output settings and REST fields."""
        source = file
        if (text is None) == (source is None):
            raise ValueError("Provide exactly one of text or file")
        if source is not None:
            source_path = Path(source)
            with source_path.open(encoding=encoding, newline="") as input_file:
                text = input_file.read()
            if path is None:
                path = source_path.with_suffix(".mp3").name
        if text is None or path is None:
            raise ValueError("Text and output path are required")
        merged: _JobOptions = {**self._defaults, **options}
        voice = merged.pop("voice", None)
        if voice is None:
            raise ValueError("Argument 'voice' is required")
        request_id = merged.pop("client_request_id", None)
        subtitle_options: _SubtitleOptions = {}
        if "subtitles" in merged:
            subtitle_options["subtitles"] = merged.pop("subtitles")
        if "subtitles_format" in merged:
            subtitle_options["subtitles_format"] = merged.pop("subtitles_format")
        audio, subtitle, format_name = self._outputs(path, **subtitle_options)
        # Separate local file settings from the REST payload.
        unknown = merged.keys() - _JobOptions.__annotations__.keys()
        if unknown:
            raise TypeError(f"Unexpected synthesis options: {', '.join(sorted(unknown))}")
        request = _SpeechRequest(
            text=text,
            voice=voice,
            client_request_id=uuid4().hex if request_id is None else request_id,
            subtitles=True if subtitle is not None else None,
            language=merged.get("language"),
            model=merged.get("model"),
            normalization=merged.get("normalization"),
            bitrate=merged.get("bitrate"),
            sample_rate=merged.get("sample_rate"),
            speed=merged.get("speed"),
            volume=merged.get("volume"),
            emotion=merged.get("emotion"),
            billing_source=merged.get("billing_source"),
            auto_stress=merged.get("auto_stress"),
            name=merged.get("name"),
            max_credits=merged.get("max_credits"),
            max_microusd=merged.get("max_microusd"),
        )
        if source is not None:
            source_resolved = Path(source).resolve()
            if any(p is not None and p.resolve() == source_resolved for p in (audio, subtitle)):
                raise ValueError("Output path must not overwrite the source file")
        overwrite = merged.get("overwrite", self._overwrite)
        if type(overwrite) is not bool:
            raise TypeError(f"Argument 'overwrite' must be bool, got {overwrite!r}")
        return _Work(request, audio, subtitle, format_name, overwrite)

    def enqueue(
        self,
        text: str | None = None,
        path: str | Path | None = None,
        *,
        file: str | Path | None = None,
        encoding: str = "utf-8",
        **options: Unpack[_JobOptions],
    ) -> str:
        """Register a job locally; no network operations occur here."""
        self._check()
        work = self._work(text, path, file=file, encoding=encoding, **options)
        self._scheduler._validate([*self._pending, work])
        self._pending.append(work)
        return work.request.client_request_id

    async def synthesize(
        self,
        text: str | None = None,
        path: str | Path | None = None,
        *,
        file: str | Path | None = None,
        encoding: str = "utf-8",
        **options: Unpack[_JobOptions],
    ) -> SonaResult:
        """Synthesize and save one job without consuming the pending queue."""
        self._check()
        work = self._work(text, path, file=file, encoding=encoding, **options)
        self._scheduler._validate([*self._pending, work])
        result: SonaEvent | None = None

        def emit(event: SonaEvent) -> None:
            """Deliver an event to the current operation consumer."""
            nonlocal result
            result = event

        task = asyncio.create_task(self._scheduler.run([work], emit))
        self._active = task
        try:
            await task
            if result is None:
                raise RuntimeError("Missing terminal event")
            return SonaResult(
                result.job_id,
                work.path,
                work.request.client_request_id,
                work.subtitles_path,
                result.error,
                result.status == "skipped",
            )
        finally:
            self._active = None

    async def account(self) -> Account | SonaError:
        """Fetch fresh account data; public clients return a typed operational error on failure."""
        self._check()
        task = asyncio.create_task(self._transport.account())
        self._active = task
        try:
            return await task
        except SonaError as error:
            return error
        finally:
            self._active = None

    async def resume(self, job_id: str, path: str | Path, **options: Unpack[_SubtitleOptions]) -> SonaResult:
        """Retrieve an existing remote job or skip complete local outputs; never submit a new job."""
        self._check()
        audio, subtitle, format_name = self._outputs(path, **options)
        paths = [audio] if subtitle is None else [audio, subtitle]
        if len({p.resolve() for p in paths}) != len(paths):
            raise ValueError("Duplicate output path")
        reserved = {p.resolve() for work in self._pending for p in (work.path, work.subtitles_path) if p is not None}
        if any(p.resolve() in reserved or not p.parent.is_dir() or p.is_dir() for p in paths):
            raise ValueError("Invalid or reserved output path")

        _job_path(job_id)
        try:
            if _existing(audio, subtitle, options.get("overwrite", self._overwrite)):
                return SonaResult(job_id, audio, subtitles_path=subtitle, skipped=True)
        except SonaError as error:
            return SonaResult(job_id, audio, subtitles_path=subtitle, error=error)

        async def retrieve() -> list[SonaError]:
            """Poll and download the existing remote job without another submission."""
            await self._runner.wait(job_id)
            await self._runner.download_audio(job_id, audio)
            if subtitle is not None:
                await self._runner.download_subtitles(job_id, subtitle, format_name)
            return []

        task = asyncio.create_task(retrieve())
        self._active = task
        try:
            await task
            return SonaResult(job_id, audio, subtitles_path=subtitle)
        except SonaError as error:
            return SonaResult(job_id, audio, subtitles_path=subtitle, error=error)
        finally:
            self._active = None

    async def events(self) -> AsyncGenerator[SonaEvent, None]:
        """Execute queued work and yield progress events without repeating operational errors."""
        self._check()
        work = self._pending.copy()
        self._scheduler._validate(work)
        queue: asyncio.Queue[_Event | None] = asyncio.Queue()
        self._pending.clear()

        def emit(event: _Event) -> None:
            """Deliver an event to the current operation consumer."""
            queue.put_nowait(event)

        task = asyncio.create_task(self._scheduler.run(work, emit))
        # The callback also runs if the task is cancelled before its first step.
        task.add_done_callback(lambda _: queue.put_nowait(None))
        self._active = task
        try:
            while True:
                event = await queue.get()
                if event is None:
                    break
                yield event
            await task
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            self._active = None

    async def wait(self) -> SonaBatchResult:
        """Execute the queue and return its terminal outcomes, without yielding progress events."""
        return SonaBatchResult(tuple([event async for event in self.events() if event.status != "sent"]))


class Sona:
    """Synchronous facade; all network work shares one context-owned event loop."""

    def __init__(self, api_key: str, *, max_concurrent_jobs: int = 1, **kwargs: Unpack[_ConnectOptions]) -> None:
        """Create the asynchronous delegate; the event loop opens on context entry."""
        self._client = AsyncSona.connect(api_key, max_concurrent_jobs=max_concurrent_jobs, **kwargs)
        self._loop: asyncio.Runner | None = None

    @classmethod
    def connect(cls, api_key: str, *, max_concurrent_jobs: int = 1, **kwargs: Unpack[_ConnectOptions]) -> Self:
        """Construct a client without HTTP; concurrency defaults to one job."""
        return cls(api_key, max_concurrent_jobs=max_concurrent_jobs, **kwargs)

    def __enter__(self) -> Self:
        """Open the synchronous client and its private event loop."""
        if self._loop is not None:
            raise RuntimeError("Client already open")
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            raise RuntimeError("Use AsyncSona inside an async application")
        loop = asyncio.Runner()
        try:
            loop.run(self._client.__aenter__())
        except BaseException:
            loop.close()
            raise
        self._loop = loop
        return self

    def _runner(self) -> asyncio.Runner:
        """Return the context-owned synchronous event loop runner."""
        if self._loop is None:
            raise RuntimeError("Use the client inside its context")
        return self._loop

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None
    ) -> None:
        """Close the client and release its event loop even after an exception."""
        loop = self._runner()
        try:
            loop.run(self._client.__aexit__(exc_type, exc, traceback))
        finally:
            self._loop = None
            loop.close()

    @property
    def finished(self) -> bool:
        """Report whether no local work is pending or active."""
        return self._client.finished

    def synthesize(
        self,
        text: str | None = None,
        path: str | Path | None = None,
        *,
        file: str | Path | None = None,
        encoding: str = "utf-8",
        **options: Unpack[_JobOptions],
    ) -> SonaResult:
        """Execute one job, leaving queued jobs untouched; return its outcome."""
        return self._runner().run(self._client.synthesize(text, path, file=file, encoding=encoding, **options))

    def enqueue(
        self,
        text: str | None = None,
        path: str | Path | None = None,
        *,
        file: str | Path | None = None,
        encoding: str = "utf-8",
        **options: Unpack[_JobOptions],
    ) -> str:
        """Register a local job and return its request ID without HTTP."""
        return self._client.enqueue(text, path, file=file, encoding=encoding, **options)

    def account(self) -> Account | SonaError:
        """Fetch fresh account data; public clients return a typed operational error on failure."""
        return self._runner().run(self._client.account())

    def resume(self, job_id: str, path: str | Path, **options: Unpack[_SubtitleOptions]) -> SonaResult:
        """Retrieve an existing remote job or skip complete local outputs; never submit a new job."""
        return self._runner().run(self._client.resume(job_id, path, **options))

    def events(self) -> Generator[SonaEvent, None, None]:
        """Execute queued work and yield progress events without repeating operational errors."""
        loop = self._runner()
        stream = self._client.events()
        try:
            while True:
                try:
                    event = loop.run(anext(stream))
                except StopAsyncIteration:
                    break
                yield event
        finally:
            if self._loop is loop:
                loop.run(stream.aclose())

    def wait(self) -> SonaBatchResult:
        """Execute the queue and return its terminal outcomes, without yielding progress events."""
        return self._runner().run(self._client.wait())
